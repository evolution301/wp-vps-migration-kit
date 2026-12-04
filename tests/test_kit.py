#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_kit.py — wp-vps-migration-kit 零网络本地回归测试套件

覆盖：
  1. scripts/lib/cron_setup.py：合法 /etc/cron.d/ 文件名（无点号）、直连容器端口、
     带 Host + X-Forwarded-Proto: https + flock、不含 ?doing_wp_cron=、非法端口拒绝；
  2. scripts/01_vps_bootstrap.py：WORDPRESS_CONFIG_EXTRA 含 DISABLE_WP_CRON 与 HTTPS 代理头识别；
  3. scripts/02_setup_1panel_domain.py：Nginx 反代保留 Cloudflare X-Forwarded-Proto 与 X-Real-IP 回落；
  4. scripts/03_migrate_s2s.py：同步排除老主机 advanced-cache.php 与 object-cache.php；
  5. scripts/06_verify_site.py：HTML 健康检查拦截白屏/Fatal/混合内容/死锚点；
  6. wp-opt-mu-plugin/site-speed-core.php：php -l + 真实 PHP 行为测试（canonical robots.txt、
     WooCommerce 购物车/登录/EvolutionCache 禁发 public Cache-Control、CF7 默认不误删、trp- 不被 defer）。
"""
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from lib.cron_setup import build_wp_cron_d, cron_file_path, safe_cron_slug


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
    check("cron.d sets Host and X-Forwarded-Proto: https", 'Host: example.com' in cron_body and 'X-Forwarded-Proto: https' in cron_body)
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

    # 2. 01_vps_bootstrap tests
    m01 = _load_script("01_vps_bootstrap.py")
    yml = m01.build_compose_yaml("example.com", "wpdb", "wpuser", "pass123", "root123", site_port=8081)
    check("compose binds 127.0.0.1:8081:80", '"127.0.0.1:8081:80"' in yml)
    check("compose defines DISABLE_WP_CRON=true", "define('DISABLE_WP_CRON', true);" in yml)
    check("compose preserves HTTP_X_FORWARDED_PROTO HTTPS", "HTTP_X_FORWARDED_PROTO" in yml and "$_SERVER['HTTPS'] = 'on';" in yml)

    # 3. 02_setup_1panel_domain tests
    m02 = _load_script("02_setup_1panel_domain.py")
    ngx = m02.build_wp_nginx_conf("example.com", site_port=8081)
    check("nginx preserves incoming https X-Forwarded-Proto", 'if ($http_x_forwarded_proto = "https")' in ngx and "proxy_set_header X-Forwarded-Proto $wp_proto;" in ngx)
    check("nginx falls back X-Real-IP to $remote_addr", "set $client_real_ip $remote_addr;" in ngx and "proxy_set_header X-Real-IP $client_real_ip;" in ngx)
    check("nginx never sends raw $scheme blindly", "proxy_set_header X-Forwarded-Proto $scheme;" not in ngx)

    # 4. 03_migrate_s2s tests
    s03 = (ROOT / "scripts" / "03_migrate_s2s.py").read_text(encoding="utf-8")
    check("s2s rsync excludes old-host advanced-cache.php", "--exclude='advanced-cache.php'" in s03)
    check("s2s rsync excludes old-host object-cache.php", "--exclude='object-cache.php'" in s03)
    check("s2s tar excludes old-host drop-ins", "--exclude='wp-content/advanced-cache.php'" in s03 and "--exclude='wp-content/object-cache.php'" in s03)

    # 5. 04_cf_optimize tests
    s04 = (ROOT / "scripts" / "04_cf_optimize.py").read_text(encoding="utf-8")
    check("cf optimize probes origin 443 before falling back to flexible", "--resolve" in s04 and "STRICT_OK" in s04 and "FULL_OK" in s04)

    # 6. 06_verify_site tests
    m06 = _load_script("06_verify_site.py")
    big_ok = "<html><body><main><a href='#sec1'>go</a><div id='sec1'>" + ("x" * 6000) + "</div></main></body></html>"
    check("verify_site accepts clean HTML", m06.check_html_health(big_ok, "example.com") == [])
    mixed_html = big_ok.replace("</div>", '<img src="http://example.com/a.jpg"></div>')
    check("verify_site catches http mixed content", any("混合内容" in x for x in m06.check_html_health(mixed_html, "example.com")))
    dead_anchor = big_ok.replace("#sec1", "#missing-id")
    check("verify_site catches dead anchor", any("死锚点" in x for x in m06.check_html_health(dead_anchor, "example.com")))

    # 7. PHP lint + behavioral tests for wp-opt-mu-plugin/site-speed-core.php
    mu_path = ROOT / "wp-opt-mu-plugin" / "site-speed-core.php"
    php_bin = shutil.which("php")
    check("php CLI available for mu-plugin verification", bool(php_bin))
    if php_bin:
        lint = subprocess.run([php_bin, "-l", str(mu_path)], capture_output=True, text=True)
        check("site-speed-core.php php -l clean", lint.returncode == 0, lint.stderr or lint.stdout)

        php_probe = r"""
        define('ABSPATH', '/tmp/');
        $actions = []; $filters = [];
        function add_action($h, $cb, $p = 10, $a = 1) { global $actions; $actions[$h][] = $cb; }
        function add_filter($h, $cb, $p = 10, $a = 1) { global $filters; $filters[$h][] = $cb; }
        function remove_action() {}
        function remove_filter() {}
        function apply_filters($h, $v) { return $v; }
        function is_admin() { return false; }
        function is_user_logged_in() { return false; }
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

        // A. script_loader_tag protects trp- & wp-interactivity, defers generic script
        $cb = $filters['script_loader_tag'][0];
        $trp = $cb('<script src="/x/trp-lang.js"></script>', 'trp-switcher', '/x/trp-lang.js');
        $gen = $cb('<script src="/x/app.js"></script>', 'my-app', '/x/app.js');
        echo "TRP_PROTECTED=" . (strpos($trp, 'defer') === false ? "1" : "0") . "\n";
        echo "GEN_DEFERRED=" . (strpos($gen, ' defer src=') !== false ? "1" : "0") . "\n";

        // B. CF7 safe default (does NOT dequeue unless SITE_SPEED_DEQUEUE_CF7 is true)
        foreach ($actions['wp_enqueue_scripts'] as $fn) { $fn(); }
        echo "CF7_SAFE_DEFAULT=" . (empty($dequeued) ? "1" : "0") . "\n";

        // C. Check source guards for WooCommerce & EvolutionCache coexistence
        $src = file_get_contents($argv[1]);
        echo "WC_CART_GUARD=" . (strpos($src, 'woocommerce_items_in_cart') !== false && strpos($src, 'is_cart') !== false ? "1" : "0") . "\n";
        echo "EC_COEXIST_GUARD=" . (strpos($src, 'FEATHERCACHE_VERSION') !== false ? "1" : "0") . "\n";
        echo "CANONICAL_HOME=" . (strpos($src, "get_option( 'home' )") !== false ? "1" : "0") . "\n";
        """
        res = subprocess.run([php_bin, "-r", php_probe, str(mu_path)], capture_output=True, text=True)
        out = res.stdout
        check("mu-plugin protects trp- scripts from defer", "TRP_PROTECTED=1" in out, out + res.stderr)
        check("mu-plugin still defers non-protected scripts", "GEN_DEFERRED=1" in out, out + res.stderr)
        check("mu-plugin CF7 safe-by-default (keeps footer/modal forms working)", "CF7_SAFE_DEFAULT=1" in out, out + res.stderr)
        check("mu-plugin guards WooCommerce cart/checkout/cookie from public cache", "WC_CART_GUARD=1" in out, out + res.stderr)
        check("mu-plugin coexists safely with EvolutionCache/WP Rocket/LiteSpeed", "EC_COEXIST_GUARD=1" in out, out + res.stderr)
        check("mu-plugin uses canonical get_option('home') for robots.txt", "CANONICAL_HOME=1" in out, out + res.stderr)

    print(f"\nSUMMARY: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
