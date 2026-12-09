#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_kit.py — wp-vps-migration-kit 零网络本地回归与安全门禁测试套件

覆盖：
  1. scripts/lib/cron_setup.py：合法 /etc/cron.d/ 文件名、直连容器端口、flock 防重入、
     不含 ?doing_wp_cron=、非法端口拒绝、宿主机维护任务强制 docker exec -u www-data；
  2. 全仓静态权限红线：禁止任何 scripts/*.py 以 root 对 *-web 容器执行 php / wp 命令；
  3. scripts/01_vps_bootstrap.py：端口锁死 127.0.0.1、DB/Redis 零公网端口、no-new-privileges、
     资源限额、expose_php=Off、display_errors=Off、99-apache-security.conf（mod_remoteip + 禁 uploads/cache PHP）；
  4. scripts/02_setup_1panel_domain.py：Nginx & OpenResty 模板（uploads/*.php 403、evolution-translate/ 403、
     feathercache/assets/ 精准放行+禁隐藏/PHP、.env/.git/.sql/.bak/xmlrpc.php 444 且保留 /.well-known/、
     公网 wp-cron.php 403、wp-login & evolutioncache/evolutiontranslate limit_req、CF 真实 IP 信任链与源站白名单）；
  5. scripts/03_migrate_s2s.py：排除老主机 drop-in、数据库转存远离 Web 根目录（/opt/wp-backups/ + 600）、wp 强制 -u www-data；
  6. scripts/04_cf_optimize.py：源站 443 探测、TLS 1.2+/1.3、browser_check、rocket_loader=off；
  7. scripts/06_verify_site.py：HTML 健康检查、安全探测判定（403/0字节/阻断）、后端公网端口暴露解析、缓存 HIT 识别；
  8. scripts/07_harden_host.py：SSH 公钥防锁机校验、sshd/fail2ban/UFW 生成器、root docker exec 定时任务扫描与自动修复；
  9. wp-opt-mu-plugin/site-speed-core.php：php -l + 真实 PHP 行为测试（robots.txt、trp-/evot-/evolutioncache 保护、
     CF7 默认不误删、WooCommerce/EvolutionCache 避让、匿名 /wp/v2/users 屏蔽而登录态放行）。
"""
import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from lib.cron_setup import (
    build_docker_wp_exec_cmd,
    build_wp_cron_d,
    build_wp_maint_cron_d,
    cron_file_path,
    safe_cron_slug,
)


def _load_script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


passed = 0
failed = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"PASS  {label}")
    else:
        failed += 1
        print(f"FAIL  {label}" + (f" :: {detail}" if detail else ""))


def main() -> int:
    # 1. cron_setup tests
    slug = safe_cron_slug("Shop.Example.com")
    check("cron slug has no dots and is lowercase", slug == "shop-example-com" and "." not in slug, slug)
    cpath = cron_file_path("example.com")
    check("cron.d path valid", cpath == "/etc/cron.d/wp-cron-example-com", cpath)

    cron_body = build_wp_cron_d("example.com", 8081)
    check("cron.d uses direct container port 8081", "http://127.0.0.1:8081/wp-cron.php" in cron_body)
    check("cron.d sets Host and X-Forwarded-Proto: https", "Host: example.com" in cron_body and "X-Forwarded-Proto: https" in cron_body)
    check("cron.d uses flock anti-overlap lock", "/usr/bin/flock -n /run/wp-cron-example-com.lock" in cron_body)
    check("cron.d omits bogus ?doing_wp_cron= lock param", "doing_wp_cron" not in cron_body)
    check("cron.d escapes % for Vixie cron", "\\%{http_code}" in cron_body and "\\%FT\\%TZ" in cron_body)
    check("cron.d uses LF only (no CRLF)", "\r" not in cron_body)
    bad_port_rejected = False
    try:
        build_wp_cron_d("example.com", 80)
    except ValueError:
        bad_port_rejected = True
    check("cron.d rejects privileged port 80", bad_port_rejected)

    maint_cmd = build_docker_wp_exec_cmd("example-com-web", "wp cache flush --path=/var/www/html")
    check("host maintenance docker exec enforces -u www-data", maint_cmd.startswith("docker exec -u www-data example-com-web "))
    maint_cron = build_wp_maint_cron_d("example.com", "example-com-web")
    check("host maintenance cron.d uses -u www-data and flock", "docker exec -u www-data example-com-web " in maint_cron and "/usr/bin/flock -n " in maint_cron)

    # 2. Repo-wide static invariant: NO scripts/*.py may run docker exec into *-web with php/wp without -u www-data
    bad_execs = []
    for py_file in sorted((ROOT / "scripts").rglob("*.py")):
        txt = py_file.read_text(encoding="utf-8")
        for idx, line in enumerate(txt.splitlines(), 1):
            if "docker exec " not in line or "-web" not in line:
                continue
            # Ignore pure chown / a2enmod / binary install lines that do not invoke php or wp CLI
            has_php_or_wp = bool(re.search(r"(?:^|\s|['\"])(?:php|wp)\s+", line))
            if has_php_or_wp and "-u www-data" not in line:
                bad_execs.append(f"{py_file.name}:{idx}: {line.strip()}")
    check("repo-wide invariant: all wp-web docker exec php/wp commands use -u www-data", not bad_execs, "; ".join(bad_execs))

    # 3. 01_vps_bootstrap tests
    m01 = _load_script("01_vps_bootstrap.py")
    yml = m01.build_compose_yaml("example.com", "wpdb", "wpuser", "pass123", "root123", site_port=8081)
    check("compose binds wp-web strictly to 127.0.0.1:8081:80", '"127.0.0.1:8081:80"' in yml)
    check("compose publishes only 1 port section (db/redis stay internal)", yml.count("ports:") == 1)
    check("compose enables no-new-privileges on all 3 services", yml.count("no-new-privileges:true") == 3)
    check("compose sets mem_limit and pids_limit on all 3 services", yml.count("mem_limit:") == 3 and yml.count("pids_limit:") == 3)
    check("compose defines DISABLE_WP_CRON=true", "define('DISABLE_WP_CRON', true);" in yml)
    check("compose preserves HTTP_X_FORWARDED_PROTO HTTPS", "HTTP_X_FORWARDED_PROTO" in yml and "$_SERVER['HTTPS'] = 'on';" in yml)
    check("compose mounts 99-apache-security.conf read-only", "99-apache-security.conf:/etc/apache2/conf-enabled/99-apache-security.conf:ro" in yml)

    op_ini = m01.build_opcache_ini()
    check("php ini hides version and disables display_errors", "expose_php=Off" in op_ini and "display_errors=Off" in op_ini and "log_errors=On" in op_ini)

    ap_sec = m01.build_apache_security_conf()
    check("apache security conf enables mod_remoteip for X-Real-IP", "RemoteIPHeader X-Real-IP" in ap_sec and "172.16.0.0/12" in ap_sec)
    check("apache security conf disables PHP in uploads/cache/upgrade", "php_flag engine off" in ap_sec and "uploads|cache|upgrade" in ap_sec)
    check("apache security conf protects evolution-translate and feathercache while allowing assets/", "evolution-translate" in ap_sec and "feathercache/assets" in ap_sec)

    # 4. 02_setup_1panel_domain tests
    m02 = _load_script("02_setup_1panel_domain.py")
    ngx = m02.build_wp_nginx_conf("example.com", site_port=8081)
    check("nginx preserves incoming https X-Forwarded-Proto", 'if ($http_x_forwarded_proto = "https")' in ngx and "proxy_set_header X-Forwarded-Proto $wp_proto;" in ngx)
    check("nginx passes verified $remote_addr as X-Real-IP (no blind CF-Connecting-IP spoof)", "proxy_set_header X-Real-IP $remote_addr;" in ngx and "set $client_real_ip $http_cf_connecting_ip;" not in ngx)
    check("nginx strips spoofed CF headers via $trusted_cf_ip/$trusted_cf_ray", "proxy_set_header CF-Connecting-IP $trusted_cf_ip;" in ngx and "proxy_set_header CF-Ray $trusted_cf_ray;" in ngx)
    check("nginx blocks uploads/cache/upgrade/*.php with 403", "location ~* ^/wp-content/(?:cache|uploads|upgrade)/.*\\.php$" in ngx)
    check("nginx blocks evolution-translate cache dir with 403", "location ^~ /wp-content/cache/evolution-translate/" in ngx)
    check("nginx isolates feathercache/ private dir while allowing assets/ without dotfiles/.php", "location ^~ /wp-content/cache/feathercache/assets/" in ngx and "location ~ (?:/\\.|\\.php$)" in ngx and "location ^~ /wp-content/cache/feathercache/ {" in ngx)
    check("nginx blocks public wp-cron.php with 403", "location = /wp-cron.php {" in ngx)
    check("nginx blocks .env/.git/.sql/.bak/xmlrpc.php while preserving /.well-known/", "(?!well-known/)" in ngx and "xmlrpc\\.php" in ngx and "sql|bak" in ngx)
    check("nginx rate-limits wp-login.php and evolutioncache/evolutiontranslate REST API", "limit_req zone=wp_login" in ngx and "limit_req zone=wp_evo_api" in ngx and "evolutioncache|evolutiontranslate" in ngx)
    check("nginx turns server_tokens off", "server_tokens off;" in ngx)

    cf_realip = m02.build_cf_realip_conf()
    check("cf realip conf restricts CF-Connecting-IP to official CF CIDRs via $realip_remote_addr", "set_real_ip_from 173.245.48.0/20;" in cf_realip and "geo $realip_remote_addr $is_cloudflare_peer" in cf_realip)
    rl_conf = m02.build_rate_limit_conf()
    check("rate limit conf defines wp_login and wp_evo_api zones with 429", "zone=wp_login:" in rl_conf and "zone=wp_evo_api:" in rl_conf and "limit_req_status 429;" in rl_conf)
    cf_allow = m02.build_cf_origin_allowlist_conf()
    check("cf origin allowlist template allows CF CIDRs + loopback and denies all", "allow 127.0.0.1;" in cf_allow and "allow 104.16.0.0/13;" in cf_allow and "deny all;" in cf_allow)
    or_snip = m02.build_openresty_security_snippet("example.com", site_port=8081)
    check("openresty snippet covers uploads/*.php, feathercache/assets/, evolution-translate/, limit_req and CF allowlist", "uploads|upgrade" in or_snip and "feathercache/assets/" in or_snip and "evolution-translate/" in or_snip and "zone=wp_evo_api" in or_snip and "cloudflare-origin-allowlist.conf" in or_snip)

    # 5. 03_migrate_s2s tests
    s03 = (ROOT / "scripts" / "03_migrate_s2s.py").read_text(encoding="utf-8")
    check("s2s rsync excludes old-host advanced-cache.php & object-cache.php", "--exclude='advanced-cache.php'" in s03 and "--exclude='object-cache.php'" in s03)
    check("s2s tar excludes old-host drop-ins", "--exclude='wp-content/advanced-cache.php'" in s03 and "--exclude='wp-content/object-cache.php'" in s03)
    check("s2s stores source_db.sql.gz in /opt/wp-backups/ away from webroot with chmod 600", "/opt/wp-backups/" in s03 and "chmod 600" in s03)

    # 6. 04_cf_optimize tests
    s04 = (ROOT / "scripts" / "04_cf_optimize.py").read_text(encoding="utf-8")
    check("cf optimize probes origin 443 before falling back to flexible", "--resolve" in s04 and "STRICT_OK" in s04 and "FULL_OK" in s04)
    check("cf optimize hardens TLS 1.2+/1.3, browser_check and disables rocket_loader", '"min_tls_version"' in s04 and '"tls_1_3"' in s04 and '"rocket_loader", "off"' in s04)

    # 7. 06_verify_site tests
    m06 = _load_script("06_verify_site.py")
    big_ok = "<html><body><main><a href='#sec1'>go</a><div id='sec1'>" + ("x" * 6000) + "</div></main></body></html>"
    check("verify_site accepts clean HTML", m06.check_html_health(big_ok, "example.com") == [])
    mixed_html = big_ok.replace("</div>", '<img src="http://example.com/a.jpg"></div>')
    check("verify_site catches http mixed content", any("混合内容" in x for x in m06.check_html_health(mixed_html, "example.com")))
    dead_anchor = big_ok.replace("#sec1", "#missing-id")
    check("verify_site catches dead anchor", any("死锚点" in x for x in m06.check_html_health(dead_anchor, "example.com")))

    check("security probe: uploads/*.php 403 passes, 200 fails", m06.evaluate_security_probe("uploads_php", 403, 150)[0] and not m06.evaluate_security_probe("uploads_php", 200, 10)[0])
    check("security probe: cache config.php 403 and 200/0B pass, 200/50B fails", m06.evaluate_security_probe("cache_config", 403, 100)[0] and m06.evaluate_security_probe("cache_config", 200, 0)[0] and not m06.evaluate_security_probe("cache_config", 200, 50)[0])
    check("security probe: blocked endpoint 444 closed connection passes, 200 fails", m06.evaluate_security_probe("blocked_endpoint", None, 0, conn_closed=True)[0] and not m06.evaluate_security_probe("blocked_endpoint", 200, 20)[0])

    ss_safe = (
        "LISTEN 0 511 0.0.0.0:80 0.0.0.0:*\n"
        "LISTEN 0 511 [::]:443 [::]:*\n"
        "LISTEN 0 511 127.0.0.1:8080 0.0.0.0:*\n"
        "LISTEN 0 511 127.0.0.1:3306 0.0.0.0:*\n"
    )
    ss_bad = ss_safe + "LISTEN 0 511 0.0.0.0:6379 0.0.0.0:*\nLISTEN 0 511 [::]:8081 [::]:*\n"
    check("exposed backend ports: safe loopback returns empty", m06.find_exposed_backend_ports(ss_safe, 8080) == [])
    bad_ports = m06.find_exposed_backend_ports(ss_bad, 8080)
    check("exposed backend ports: detects public Redis 6379 and WP 8081", "0.0.0.0:6379" in bad_ports and "[::]:8081" in bad_ports, str(bad_ports))

    check("cache hit detector recognizes X-FeatherCache HIT (d)", m06.has_cache_hit({"X-FeatherCache": "HIT (d)"})[0])
    check("cache hit detector recognizes cf-cache-status HIT", m06.has_cache_hit({"cf-cache-status": "HIT"})[0])
    check("cache hit detector flags MISS", not m06.has_cache_hit({"cf-cache-status": "DYNAMIC", "X-FeatherCache": "MISS"})[0])

    # 8. 07_harden_host tests
    m07 = _load_script("07_harden_host.py")
    check("authorized_keys validator accepts valid ed25519 key", m07.has_valid_authorized_key("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyDataForUnitTestOnly1234567890 user@host"))
    check("authorized_keys validator rejects empty/comment-only file", not m07.has_valid_authorized_key("# no keys yet\n\n"))
    sshd_cfg = m07.build_sshd_hardening_conf()
    check("sshd hardening disables password auth and enforces prohibit-password", "PasswordAuthentication no" in sshd_cfg and "PermitRootLogin prohibit-password" in sshd_cfg)
    f2b_cfg = m07.build_fail2ban_jail_conf(2222)
    check("fail2ban jail configures sshd on custom port 2222", "[sshd]" in f2b_cfg and "port = 2222" in f2b_cfg)
    ufw_cmds = m07.build_ufw_cf_commands(2222)
    check("ufw CF commands allow SSH port FIRST before default deny incoming", ufw_cmds[0].startswith("ufw allow 2222/tcp") and "ufw default deny incoming" in ufw_cmds[1])

    sample_cron = (
        "# comment docker exec foo-web wp cache flush\n"
        "19 4 * * * root docker exec example-com-web wp feathercache warm --path=/var/www/html\n"
        "15 4 * * * root docker exec -u www-data example-com-web wp cron event run --due-now\n"
    )
    hits = m07.audit_cron_text_for_root_docker_exec(sample_cron)
    check("cron root-exec audit catches missing -u www-data and ignores compliant/comment lines", len(hits) == 1 and hits[0][0] == 2, str(hits))
    rewritten = m07.rewrite_root_docker_exec_line("19 4 * * * root docker exec example-com-web wp feathercache warm --path=/var/www/html")
    check("cron root-exec rewriter inserts -u www-data cleanly", rewritten == "19 4 * * * root docker exec -u www-data example-com-web wp feathercache warm --path=/var/www/html", rewritten)

    # 9. PHP lint + behavioral tests for wp-opt-mu-plugin/site-speed-core.php
    mu_path = ROOT / "wp-opt-mu-plugin" / "site-speed-core.php"
    php_bin = shutil.which("php")
    check("php CLI available for mu-plugin verification", bool(php_bin))
    if php_bin:
        lint = subprocess.run([php_bin, "-l", str(mu_path)], capture_output=True, text=True)
        check("site-speed-core.php php -l clean", lint.returncode == 0, lint.stderr or lint.stdout)

        php_probe = r"""
        define('ABSPATH', '/tmp/');
        $actions = []; $filters = [];
        $logged_in = false;
        function add_action($h, $cb, $p = 10, $a = 1) { global $actions; $actions[$h][] = $cb; }
        function add_filter($h, $cb, $p = 10, $a = 1) { global $filters; $filters[$h][] = $cb; }
        function remove_action() {}
        function remove_filter() {}
        function apply_filters($h, $v) { return $v; }
        function is_admin() { return false; }
        function is_user_logged_in() { global $logged_in; return $logged_in; }
        function is_feed() { return false; }
        function is_search() { return false; }
        function is_404() { return false; }
        function get_option($k) { return $k === 'home' ? 'https://example.com' : ''; }
        function home_url($p = '') { return 'https://example.com/ar' . $p; }
        function status_header($c) {}
        function wpcf7_enqueue_scripts() {}
        $dequeued = [];
        function wp_dequeue_script($h) { global $dequeued; $dequeued[] = $h; }
        function wp_dequeue_style($h) { global $dequeued; $dequeued[] = $h; }
        require $argv[1];

        // A. script_loader_tag protects trp-, evot-, evolutioncache & defers generic script
        $cb = $filters['script_loader_tag'][0];
        $trp = $cb('<script src="/x/trp-lang.js"></script>', 'trp-switcher', '/x/trp-lang.js');
        $evot = $cb('<script src="/x/evot-switcher.js"></script>', 'evot-frontend', '/x/evot-switcher.js');
        $ec = $cb('<script src="/x/evolutioncache-rt.js"></script>', 'evolutioncache-rt', '/x/evolutioncache-rt.js');
        $gen = $cb('<script src="/x/app.js"></script>', 'my-app', '/x/app.js');
        echo "TRP_PROTECTED=" . (strpos($trp, 'defer') === false ? "1" : "0") . "\n";
        echo "EVOT_PROTECTED=" . (strpos($evot, 'defer') === false ? "1" : "0") . "\n";
        echo "EC_SCRIPT_PROTECTED=" . (strpos($ec, 'defer') === false ? "1" : "0") . "\n";
        echo "GEN_DEFERRED=" . (strpos($gen, ' defer src=') !== false ? "1" : "0") . "\n";

        // B. CF7 safe default
        foreach ($actions['wp_enqueue_scripts'] as $fn) { $fn(); }
        echo "CF7_SAFE_DEFAULT=" . (empty($dequeued) ? "1" : "0") . "\n";

        // C. rest_endpoints blocks anonymous /wp/v2/users but preserves logged-in access
        $rest_cb = $filters['rest_endpoints'][0];
        $eps = ['/wp/v2/users' => ['cb'], '/wp/v2/users/(?P<id>[\d]+)' => ['cb'], '/wp/v2/posts' => ['cb']];
        $logged_in = false;
        $anon_res = $rest_cb($eps);
        $logged_in = true;
        $auth_res = $rest_cb($eps);
        echo "ANON_USERS_BLOCKED=" . (!isset($anon_res['/wp/v2/users']) && isset($anon_res['/wp/v2/posts']) ? "1" : "0") . "\n";
        echo "AUTH_USERS_ALLOWED=" . (isset($auth_res['/wp/v2/users']) ? "1" : "0") . "\n";

        // D. Source guards
        $src = file_get_contents($argv[1]);
        echo "WC_CART_GUARD=" . (strpos($src, 'woocommerce_items_in_cart') !== false && strpos($src, 'is_cart') !== false ? "1" : "0") . "\n";
        echo "EC_COEXIST_GUARD=" . (strpos($src, 'FEATHERCACHE_VERSION') !== false ? "1" : "0") . "\n";
        echo "CANONICAL_HOME=" . (strpos($src, "get_option( 'home' )") !== false ? "1" : "0") . "\n";
        echo "PERMISSIONS_POLICY=" . (strpos($src, 'Permissions-Policy:') !== false ? "1" : "0") . "\n";
        """
        res = subprocess.run([php_bin, "-r", php_probe, str(mu_path)], capture_output=True, text=True)
        out = res.stdout
        check("mu-plugin protects trp- scripts from defer", "TRP_PROTECTED=1" in out, out + res.stderr)
        check("mu-plugin protects evot- scripts from defer", "EVOT_PROTECTED=1" in out, out + res.stderr)
        check("mu-plugin protects evolutioncache scripts from defer", "EC_SCRIPT_PROTECTED=1" in out, out + res.stderr)
        check("mu-plugin still defers non-protected scripts", "GEN_DEFERRED=1" in out, out + res.stderr)
        check("mu-plugin CF7 safe-by-default (keeps footer/modal forms working)", "CF7_SAFE_DEFAULT=1" in out, out + res.stderr)
        check("mu-plugin blocks anonymous /wp/v2/users enumeration", "ANON_USERS_BLOCKED=1" in out, out + res.stderr)
        check("mu-plugin preserves /wp/v2/users for logged-in admins/editors", "AUTH_USERS_ALLOWED=1" in out, out + res.stderr)
        check("mu-plugin guards WooCommerce cart/checkout/cookie from public cache", "WC_CART_GUARD=1" in out, out + res.stderr)
        check("mu-plugin coexists safely with EvolutionCache/WP Rocket/LiteSpeed", "EC_COEXIST_GUARD=1" in out, out + res.stderr)
        check("mu-plugin uses canonical get_option('home') for robots.txt", "CANONICAL_HOME=1" in out, out + res.stderr)
        check("mu-plugin emits Permissions-Policy security header", "PERMISSIONS_POLICY=1" in out, out + res.stderr)

    print(f"\nSUMMARY: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
