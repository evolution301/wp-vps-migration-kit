#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
01_vps_bootstrap.py — 新 VPS 自动装机（第 2 步）

职责：
  1. 自动检查并安装 Docker、Docker Compose、Nginx/OpenResty 与 Certbot 基础组件；
  2. 自动安装 1Panel 面板（若尚未安装），并按 .env 配置好安全入口（默认 /houtai）与监听端口；
  3. 在 /opt/wp-site/<域名>/ 下生成标准化的 Docker Compose 栈：
     - wp-db（MariaDB 11）
     - wp-redis（Redis 7，用于 WordPress 对象缓存加速）
     - wp-web（官方 WordPress PHP 8.2 Apache + WP-CLI）
  4. 启动容器并把生成的随机强密码保存在服务器 /opt/wp-site/<域名>/credentials.env（权限 600）。
"""
import argparse
import base64
import secrets
import shlex
import string
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config import load_config
from lib.cron_setup import install_wp_cron, read_site_port
from lib.ssh_client import RemoteSSH


def _rand_secret(length: int = 22) -> str:
    """生成不含特殊引号字符的强随机密码，防止在环境变量中转义出错。"""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def build_opcache_ini() -> str:
    """生成生产级 PHP 8.2 OPcache + JIT 加速与安全隐身配置（动态 TTFB 砍半 + 禁止泄露版本与路径）。"""
    return """[opcache]
opcache.enable=1
opcache.memory_consumption=192
opcache.interned_strings_buffer=16
opcache.max_accelerated_files=20000
opcache.validate_timestamps=1
opcache.revalidate_freq=60
opcache.fast_shutdown=1
opcache.jit=1255
opcache.jit_buffer_size=64M

[php]
expose_php=Off
display_errors=Off
display_startup_errors=Off
log_errors=On
memory_limit=256M
upload_max_filesize=64M
post_max_size=64M
max_execution_time=120
realpath_cache_size=4096K
realpath_cache_ttl=600
"""


def build_apache_security_conf() -> str:
    """生成 Docker Apache 容器内底线安全配置（即使脱离系统 Nginx 走 1Panel OpenResty/Caddy 也能兜底）。

    职责：
      1. 隐藏 Apache 版本号（ServerTokens Prod / ServerSignature Off）；
      2. 启用 mod_remoteip 仅信任本地与 Docker 内网网段传来的 X-Real-IP，让 PHP 内 REMOTE_ADDR
         还原为真实访客 IP（防止 EvolutionCache / EvolutionTranslate IP 限流将所有访客误算成 172.x 网关自锁）；
      3. 彻底禁止 wp-content/uploads、wp-content/cache、wp-content/upgrade 执行任何 PHP；
      4. 封死 EvolutionTranslate 编译快照目录与 EvolutionCache 私有缓存目录（仅放行 assets/ 非隐藏非 PHP 资产）。
    """
    return """ServerTokens Prod
ServerSignature Off

<IfModule mod_remoteip.c>
    RemoteIPHeader X-Real-IP
    RemoteIPInternalProxy 127.0.0.1
    RemoteIPInternalProxy ::1
    RemoteIPInternalProxy 10.0.0.0/8
    RemoteIPInternalProxy 172.16.0.0/12
    RemoteIPInternalProxy 192.168.0.0/16
</IfModule>

# 禁止上传/缓存/升级目录执行 PHP（防 Webshell 与编译快照直访）
<DirectoryMatch "^/var/www/html/wp-content/(?:uploads|cache|upgrade)(?:/|$)">
    Options -Indexes -ExecCGI
    <IfModule mod_php.c>
        php_flag engine off
    </IfModule>
    <FilesMatch "\\.(?i:ph(?:p[0-9]?|tml|ar)|pht)$">
        Require all denied
    </FilesMatch>
</DirectoryMatch>

# 封死 EvolutionTranslate 编译态 PHP 快照目录
<DirectoryMatch "^/var/www/html/wp-content/cache/evolution-translate(?:/|$)">
    Require all denied
</DirectoryMatch>

# 封死 EvolutionCache 私有缓存目录（config.php / config.json / HTML 缓存），仅放行 assets/ 静态打包资产
<DirectoryMatch "^/var/www/html/wp-content/cache/feathercache(?:/|$)">
    Require all denied
</DirectoryMatch>
<DirectoryMatch "^/var/www/html/wp-content/cache/feathercache/assets(?:/|$)">
    Require all granted
    <FilesMatch "(?:^\\.|\\.(?i:ph(?:p[0-9]?|tml|ar)|pht)$)">
        Require all denied
    </FilesMatch>
</DirectoryMatch>
"""


def build_mariadb_cnf() -> str:
    """生成轻量高并发 MariaDB 缓冲池调优配置（减少磁盘同步等待）。"""
    return """[mysqld]
innodb_buffer_pool_size=256M
innodb_flush_log_at_trx_commit=2
innodb_log_file_size=64M
max_connections=150
tmp_table_size=32M
max_heap_table_size=32M
"""


def build_compose_yaml(
    domain: str,
    db_name: str,
    db_user: str,
    db_pass: str,
    db_root: str,
    site_port: int = 8080,
) -> str:
    """生成隔离干净的 WordPress + MariaDB + Redis 高性能 Docker Compose 配置（每个站点独立端口，支持一机多站）。"""
    safe = domain.replace(".", "-")
    return f"""services:
  wp-db:
    image: mariadb:11.4
    container_name: {safe}-db
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
    mem_limit: 768m
    pids_limit: 200
    environment:
      MARIADB_DATABASE: {db_name}
      MARIADB_USER: {db_user}
      MARIADB_PASSWORD: {db_pass}
      MARIADB_ROOT_PASSWORD: {db_root}
    volumes:
      - ./db_data:/var/lib/mysql
      - ./conf/99-mariadb-speed.cnf:/etc/mysql/conf.d/99-mariadb-speed.cnf:ro
    healthcheck:
      test: ["CMD", "healthcheck.sh", "--connect", "--innodb_initialized"]
      interval: 10s
      timeout: 5s
      retries: 10

  wp-redis:
    image: redis:7-alpine
    container_name: {safe}-redis
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
    mem_limit: 320m
    pids_limit: 100
    # 纯内存对象缓存：关闭磁盘快照（--save "" --appendonly no），防止持久化刷盘拖慢 VPS IO
    command: ["redis-server", "--maxmemory", "256mb", "--maxmemory-policy", "allkeys-lru", "--save", "", "--appendonly", "no"]

  wp-web:
    image: wordpress:php8.2-apache
    container_name: {safe}-web
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
    mem_limit: 768m
    pids_limit: 200
    depends_on:
      wp-db:
        condition: service_healthy
      wp-redis:
        condition: service_started
    ports:
      - "127.0.0.1:{site_port}:80"
    environment:
      WORDPRESS_DB_HOST: wp-db:3306
      WORDPRESS_DB_NAME: {db_name}
      WORDPRESS_DB_USER: {db_user}
      WORDPRESS_DB_PASSWORD: {db_pass}
      WORDPRESS_CONFIG_EXTRA: |
        if (isset($_SERVER['HTTP_X_FORWARDED_PROTO']) && $_SERVER['HTTP_X_FORWARDED_PROTO'] === 'https') {{
            $_SERVER['HTTPS'] = 'on';
        }}
        define('DISABLE_WP_CRON', true);
        define('WP_REDIS_HOST', 'wp-redis');
        define('WP_REDIS_PORT', 6379);
        define('WP_REDIS_DATABASE', 0);
        define('WP_REDIS_TIMEOUT', 1);
        define('WP_REDIS_READ_TIMEOUT', 1);
        define('WP_POST_REVISIONS', 5);
        define('AUTOSAVE_INTERVAL', 180);
        define('DISALLOW_FILE_EDIT', true);
    volumes:
      - ./html:/var/www/html
      - ./conf/99-opcache-speed.ini:/usr/local/etc/php/conf.d/99-opcache-speed.ini:ro
      - ./conf/99-apache-security.conf:/etc/apache2/conf-enabled/99-apache-security.conf:ro
"""


def _pick_free_port(vps: RemoteSSH, preferred: int = 0) -> int:
    """在 VPS 上自动挑选一个未被占用的本地端口（8080 起递增），避免一机多站时端口冲突（连停机容器也一起排除）。"""
    if preferred and preferred >= 1024:
        return preferred
    probe = (
        "used=$( ("
        "ss -tlnH 2>/dev/null | awk '{print $4}' | grep -oE '[0-9]+$' ; "
        "grep -h '^SITE_PORT=' /opt/wp-site/*/credentials.env 2>/dev/null | cut -d= -f2 ; "
        "grep -hoE '127\\.0\\.0\\.1:[0-9]+:80' /opt/wp-site/*/docker-compose.yml 2>/dev/null | cut -d: -f2"
        ") | sort -nu ); "
        "for p in $(seq 8080 8199); do "
        "  echo \"$used\" | grep -qx \"$p\" || { echo \"$p\"; exit 0; }; "
        "done; echo 8080"
    )
    out = vps.run(probe, timeout=30).stdout.strip().splitlines()
    for line in out:
        if line.strip().isdigit():
            return int(line.strip())
    return 8080


def main() -> int:
    parser = argparse.ArgumentParser(description="在新 VPS 上自动安装 Docker、1Panel 与 WordPress + Redis 容器栈")
    parser.add_argument("--skip-1panel", action="store_true", help="如果服务器上已装好其他面板，可跳过 1Panel 安装")
    args = parser.parse_args()

    cfg = load_config(require_source=False)
    site_dir = f"/opt/wp-site/{cfg.domain}"
    safe = cfg.domain.replace(".", "-")
    print(f"=== 开始新 VPS 自动装机 | 目标目录: {site_dir} ===\n")

    with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
        # 1. 安装基础工具、Docker 与 Nginx（已有 VPS 若 80 端口已由 1Panel OpenResty/Caddy 占用，则不强启系统 nginx 避免冲突）
        print("[1/4] 正在检查/安装 Docker、Nginx 与常用工具（首次安装约需 1-2 分钟）...")
        vps.run(
            "export DEBIAN_FRONTEND=noninteractive; "
            "apt-get update -qq && apt-get install -y -qq curl wget ca-certificates rsync sshpass cron; "
            "systemctl enable --now cron >/dev/null 2>&1 || service cron start >/dev/null 2>&1 || true; "
            "command -v docker >/dev/null 2>&1 || curl -fsSL https://get.docker.com | sh; "
            "systemctl enable --now docker; "
            "p80=$(ss -tlnpH 'sport = :80' 2>/dev/null || true); "
            "if echo \"$p80\" | grep -qiE 'docker-proxy|openresty|caddy|apache2|litespeed'; then "
            "  echo 'PORT80_MANAGED_BY_OTHER'; "
            "else "
            "  apt-get install -y -qq nginx certbot python3-certbot-nginx && systemctl enable --now nginx && echo 'PORT80_SYSTEM_NGINX'; "
            "fi",
            timeout=420,
            check=True,
        )
        print("  OK  Docker 与 Web 基础环境就绪")

        # 2. 安装 1Panel（仅全新 VPS 且未指定跳过时安装；已有 VPS 加站直接复用现有面板）
        if args.skip_1panel or cfg.vps_role == "existing":
            print("[2/4] 当前为已有 VPS 加站模式（或已指定跳过），直接复用服务器现有 1Panel 与老网站，绝不覆盖！")
        else:
            print(f"[2/4] 正在检查/安装 1Panel（安全入口: /{cfg.panel_entrance}，本地端口: {cfg.panel_port}）...")
            has_1p = vps.run("command -v 1pctl >/dev/null 2>&1 && echo YES || echo NO").stdout
            if "YES" not in has_1p:
                panel_pass = _rand_secret(16)
                install_cmd = (
                    f"curl -sSL https://resource.fit2cloud.com/1panel/package/quick_start.sh -o /tmp/1panel_install.sh && "
                    f"printf '\\n{cfg.panel_port}\\n{cfg.panel_entrance}\\nadmin\\n{panel_pass}\\n' | bash /tmp/1panel_install.sh >/tmp/1panel_install.log 2>&1 || true"
                )
                vps.run(install_cmd, timeout=420)
                vps.run(
                    f"mkdir -p {shlex.quote(site_dir)} && "
                    f"printf 'PANEL_URL={cfg.panel_url}\\nPANEL_USER=admin\\nPANEL_PASS={panel_pass}\\n' > {shlex.quote(site_dir)}/1panel_credentials.txt && "
                    f"chmod 600 {shlex.quote(site_dir)}/1panel_credentials.txt",
                    check=True,
                )
                print(f"  OK  1Panel 已安装，初始登录凭据已安全保存在服务器 {site_dir}/1panel_credentials.txt")
            else:
                print("  OK  检测到服务器已安装 1Panel，直接复用")

        # 3. 写入 WordPress + MariaDB + Redis 容器栈（若已存在 credentials.env 则幂等复用）
        print("[3/4] 正在部署 WordPress + MariaDB + Redis 容器栈...")
        has_creds = vps.run(f"[ -f {shlex.quote(site_dir)}/credentials.env ] && echo YES || echo NO").stdout
        if "YES" not in has_creds:
            site_port = _pick_free_port(vps, cfg.site_port)
            db_name = "wpdb"
            db_user = "wpuser"
            db_pass = _rand_secret(20)
            db_root = _rand_secret(24)
            compose_yml = build_compose_yaml(cfg.domain, db_name, db_user, db_pass, db_root, site_port=site_port)
            b64_yml = base64.b64encode(compose_yml.encode("utf-8")).decode("ascii")
            b64_op = base64.b64encode(build_opcache_ini().encode("utf-8")).decode("ascii")
            b64_ap = base64.b64encode(build_apache_security_conf().encode("utf-8")).decode("ascii")
            b64_db = base64.b64encode(build_mariadb_cnf().encode("utf-8")).decode("ascii")
            creds_txt = (
                f"SITE_PORT={site_port}\n"
                f"DB_NAME={db_name}\n"
                f"DB_USER={db_user}\n"
                f"DB_PASS={db_pass}\n"
                f"DB_ROOT={db_root}\n"
            )
            b64_creds = base64.b64encode(creds_txt.encode("utf-8")).decode("ascii")
            backup_dir = f"/opt/wp-backups/{cfg.domain}"
            vps.run(
                f"mkdir -p {shlex.quote(site_dir)}/html {shlex.quote(site_dir)}/db_data {shlex.quote(site_dir)}/conf {shlex.quote(backup_dir)} && "
                f"chmod 700 {shlex.quote(backup_dir)} && "
                f"echo {b64_op} | base64 -d > {shlex.quote(site_dir)}/conf/99-opcache-speed.ini && "
                f"echo {b64_ap} | base64 -d > {shlex.quote(site_dir)}/conf/99-apache-security.conf && "
                f"echo {b64_db} | base64 -d > {shlex.quote(site_dir)}/conf/99-mariadb-speed.cnf && "
                f"echo {b64_yml} | base64 -d > {shlex.quote(site_dir)}/docker-compose.yml && "
                f"echo {b64_creds} | base64 -d > {shlex.quote(site_dir)}/credentials.env && "
                f"chmod 600 {shlex.quote(site_dir)}/credentials.env",
                check=True,
            )
            print(f"  OK  已为 {cfg.domain} 自动分配独立本地端口：127.0.0.1:{site_port}（与 VPS 上其他站点完全隔离，备份隔离目录：{backup_dir}）")

        vps.run(f"cd {shlex.quote(site_dir)} && docker compose up -d", timeout=300, check=True)

        # 在 wp-web 容器内启用 mod_remoteip（还原真实访客 IP）并安装 wp-cli（仅做二进制写入，不运行 php/wp）
        vps.run(
            f"docker exec {safe}-web sh -c '"
            f"(a2query -m remoteip >/dev/null 2>&1 || (a2enmod remoteip >/dev/null && apache2ctl graceful)) && "
            f"(command -v wp >/dev/null 2>&1 || "
            f"(curl -sSL https://raw.githubusercontent.com/wp-cli/builds/gh-pages/phar/wp-cli.phar -o /usr/local/bin/wp && chmod +x /usr/local/bin/wp))'",
            timeout=120,
            check=True,
        )
        print("  OK  WordPress + MariaDB + Redis 容器已启动（已启用 mod_remoteip 与容器内安全防线）")

        # 4. 配置宿主机直连容器端口的系统 WP-Cron（绕过 80 端口 301 与 Cloudflare 403，且防重入）
        effective_port = read_site_port(vps, cfg.domain, fallback=cfg.site_port or 8080)
        cron_path, _ = install_wp_cron(vps, cfg.domain, effective_port, trigger_now=False)
        print(f"  OK  已配置系统 WP-Cron：{cron_path}（每 5 分钟直连 127.0.0.1:{effective_port}/wp-cron.php）")

        # 5. 若为全新建站模式（MODE=fresh），自动完成 WordPress 初始化安装
        if cfg.mode == "fresh":
            print("[4/4] 当前为全新建站模式，正在自动初始化空白 WordPress...")
            wp_pass = _rand_secret(16)
            vps.run(
                f"docker exec -u www-data {safe}-web sh -c '"
                f"wp core is-installed --path=/var/www/html 2>/dev/null || "
                f"wp core install --path=/var/www/html "
                f"--url=https://{shlex.quote(cfg.domain)} "
                f"--title={shlex.quote(cfg.domain)} "
                f"--admin_user=admin "
                f"--admin_password={shlex.quote(wp_pass)} "
                f"--admin_email={shlex.quote(cfg.admin_email)} --skip-email'",
                timeout=120,
                check=True,
            )
            vps.run(
                f"printf 'WP_ADMIN_URL=https://{cfg.domain}/wp-admin\\nWP_USER=admin\\nWP_PASS={wp_pass}\\n' "
                f">> {shlex.quote(site_dir)}/credentials.env",
                check=True,
            )
            _, cron_code = install_wp_cron(vps, cfg.domain, effective_port, trigger_now=True)
            print(f"  OK  空白 WordPress 已初始化完成（WP-Cron 首测 HTTP {cron_code}），后台初始密码保存在服务器 {site_dir}/credentials.env")
        else:
            print("[4/4] 迁移模式容器底座已就绪，等待第 4 步从老主机拉取整站数据。")

    print("\n✅ 新 VPS 装机完成！下一步运行：python -X utf8 scripts/02_setup_1panel_domain.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
