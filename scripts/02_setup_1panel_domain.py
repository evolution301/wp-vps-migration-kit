#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
02_setup_1panel_domain.py — 配置 1Panel 专属安全域名与高防 Nginx/OpenResty 反代（第 3 步）

职责：
  1. 通过 Cloudflare API 自动添加 1Panel 子域名解析（例如 houtai.example.com -> 新 VPS IP）；
  2. 生成并部署防伪造 Cloudflare 真实 IP 信任链（cloudflare-realip.conf）与 C 级防爆破限流（wp-rate-limit.conf）；
  3. 在新 VPS 的 Nginx 中同时配置：
     - 1Panel 反向代理站点（https://houtai.example.com/houtai -> 127.0.0.1:PANEL_PORT）
     - WordPress 主站高防反代（禁止 uploads/cache 执行 PHP、封锁 EvolutionCache/EvolutionTranslate 私有目录、
       阻断 .env/.git/.sql/.bak/xmlrpc.php/公网 wp-cron.php、对 wp-login.php 与双插件 REST API 限流）；
  4. 同步在 /opt/wp-site/<域名>/ 下落盘 1Panel OpenResty 一键安全片段（openresty-security-snippet.conf）
     及可选的 Cloudflare 源站 IP 白名单模板（cloudflare-origin-allowlist.conf）；
  5. 自动为 1Panel 域名申请免费 Let's Encrypt HTTPS 证书。
"""
import argparse
import base64
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.cf_api import CloudflareClient
from lib.config import load_config
from lib.ssh_client import RemoteSSH

# Cloudflare 官方回源网段（https://www.cloudflare.com/ips/）
CLOUDFLARE_IPV4_CIDRS = (
    "173.245.48.0/20",
    "103.21.244.0/22",
    "103.22.200.0/22",
    "103.31.4.0/22",
    "141.101.64.0/18",
    "108.162.192.0/18",
    "190.93.240.0/20",
    "188.114.96.0/20",
    "197.234.240.0/22",
    "198.41.128.0/17",
    "162.158.0.0/15",
    "104.16.0.0/13",
    "104.24.0.0/14",
    "172.64.0.0/13",
    "131.0.72.0/22",
)

CLOUDFLARE_IPV6_CIDRS = (
    "2400:cb00::/32",
    "2606:4700::/32",
    "2803:f800::/32",
    "2405:b500::/32",
    "2405:8100::/32",
    "2a06:98c0::/29",
    "2c0f:f248::/32",
)


def build_cf_realip_conf() -> str:
    """生成 /etc/nginx/conf.d/cloudflare-realip.conf：防伪造 CF-Connecting-IP / CF-Ray 真实 IP 信任链。

    安全原理：
      1. 仅当原始 TCP 来源 IP（$realip_remote_addr）属于 Cloudflare 官方网段时，才信任 CF-Connecting-IP 并改写 $remote_addr；
      2. 非 Cloudflare 直连请求自动将透传给后端的 CF-Connecting-IP 与 CF-Ray 清空，彻底杜绝黑客直连 VPS IP
         伪造请求头绕过 EvolutionCache / EvolutionTranslate 的 IP 防爆破限流与白名单。
    """
    all_cidrs = CLOUDFLARE_IPV4_CIDRS + CLOUDFLARE_IPV6_CIDRS
    set_real_ip_lines = "\n".join(f"set_real_ip_from {cidr};" for cidr in all_cidrs)
    geo_lines = "\n".join(f"    {cidr} 1;" for cidr in all_cidrs)
    return f"""# Managed by wp-vps-migration-kit — Cloudflare 真实 IP 信任链（防直连伪造 CF 头绕过限流）
{set_real_ip_lines}
real_ip_header CF-Connecting-IP;
real_ip_recursive on;

geo $realip_remote_addr $is_cloudflare_peer {{
    default 0;
{geo_lines}
}}

map $is_cloudflare_peer $trusted_cf_ip {{
    1 $http_cf_connecting_ip;
    default "";
}}

map $is_cloudflare_peer $trusted_cf_ray {{
    1 $http_cf_ray;
    default "";
}}
"""


def build_rate_limit_conf() -> str:
    """生成 /etc/nginx/conf.d/wp-rate-limit.conf：在 Nginx C 层拦截高频爆破登录与 REST 密钥扫描。"""
    return """# Managed by wp-vps-migration-kit — Nginx C 级防爆破限流（把恶意扫库挡在 PHP 门外）
limit_req_zone $binary_remote_addr zone=wp_login:10m rate=10r/m;
limit_req_zone $binary_remote_addr zone=wp_evo_api:10m rate=30r/m;
limit_req_status 429;
"""


def build_cf_origin_allowlist_conf() -> str:
    """生成可选的 Cloudflare 源站白名单模板（仅允许 Cloudflare 节点与本机环回访问 80/443）。"""
    all_cidrs = CLOUDFLARE_IPV4_CIDRS + CLOUDFLARE_IPV6_CIDRS
    allow_lines = "\n".join(f"allow {cidr};" for cidr in all_cidrs)
    return f"""# 可选：Cloudflare 源站 IP 白名单模板（彻底阻止黑客绕过 Cloudflare 直连 VPS IP）
# 启用前请确认：主域名已开启 Cloudflare 橙云代理且 HTTPS 证书已签发（Let's Encrypt HTTP-01 续签需放行 /.well-known/）
# 用法：在网站 server {{ ... }} 块内加入 `include /opt/wp-site/<域名>/cloudflare-origin-allowlist.conf;` 后重载 Nginx/OpenResty。
allow 127.0.0.1;
allow ::1;
{allow_lines}
deny all;
"""


def build_panel_nginx_conf(panel_fqdn: str, panel_port: int) -> str:
    """生成 1Panel 专属反代配置（支持 WebSocket，供 1Panel 终端与实时监控正常使用）。"""
    return f"""server {{
    listen 80;
    server_name {panel_fqdn};

    server_tokens off;
    client_max_body_size 256M;

    location / {{
        proxy_pass http://127.0.0.1:{panel_port};
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 300s;
    }}
}}
"""


def build_wp_nginx_conf(domain: str, site_port: int = 8080) -> str:
    """生成 WordPress 主站高防高性能 Nginx 反代配置（适配 EvolutionCache + EvolutionTranslate 双插件与一机多站）。"""
    proxy_headers = """        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $wp_proto;
        proxy_set_header CF-Connecting-IP $trusted_cf_ip;
        proxy_set_header CF-Ray $trusted_cf_ray;"""

    return f"""server {{
    listen 80;
    server_name {domain} www.{domain};

    server_tokens off;
    client_max_body_size 128M;
    gzip on;
    gzip_vary on;
    gzip_comp_level 5;
    gzip_min_length 1024;
    gzip_types text/plain text/css application/json application/javascript text/xml application/xml image/svg+xml font/woff2;

    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;
    add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;

    # 保留 Cloudflare 传入的 HTTPS 协议头（直连时优雅回落到 $scheme）；$remote_addr 已由 cloudflare-realip.conf 验证
    set $wp_proto $scheme;
    if ($http_x_forwarded_proto = "https") {{
        set $wp_proto "https";
    }}

    # 1. 禁止外网直接访问/执行缓存、上传与升级目录中的任何 PHP（防木马上传与快照直访）
    location ~* ^/wp-content/(?:cache|uploads|upgrade)/.*\\.php$ {{
        return 403;
    }}

    # 2. 封死 EvolutionTranslate 编译态 PHP 快照目录外网直访
    location ^~ /wp-content/cache/evolution-translate/ {{
        return 403;
    }}

    # 3. EvolutionCache 私有目录精准隔离：仅放行静态打包资产 assets/（且内嵌禁隐藏文件与 .php），其余一律 403
    location ^~ /wp-content/cache/feathercache/assets/ {{
        location ~ (?:/\\.|\\.php$) {{
            return 403;
        }}
        proxy_pass http://127.0.0.1:{site_port};
{proxy_headers}
        expires 365d;
        add_header Cache-Control "public, max-age=31536000, immutable" always;
        add_header X-Content-Type-Options "nosniff" always;
    }}
    location ^~ /wp-content/cache/feathercache/ {{
        return 403;
    }}

    # 4. 封死公网 wp-cron.php（本工具包已用宿主机 /etc/cron.d/ 直连容器本地端口跑系统 Cron，彻底消灭 wp-cron DoS）
    location = /wp-cron.php {{
        return 403;
    }}

    # 5. 直接断开常见漏洞扫描、敏感备份与隐藏文件（保留 /.well-known/ 供 Let's Encrypt 证书续签）
    location ~* (?:/\\.(?!well-known/)|^/(?:xmlrpc\\.php|readme\\.html|license\\.txt|wp-config\\.php|debug\\.log)(?:$|/)|\\.(?:sql|bak|old|orig|swp|log|env|ini|dist)$) {{
        return 444;
    }}

    # 6. 登录入口与 EvolutionCache / EvolutionTranslate 管理 REST 接口 C 级防爆破限流
    location = /wp-login.php {{
        limit_req zone=wp_login burst=5 nodelay;
        proxy_pass http://127.0.0.1:{site_port};
{proxy_headers}
        proxy_read_timeout 60s;
    }}

    location ~* ^/wp-json/(?:evolutioncache|evolutiontranslate)/v1/ {{
        limit_req zone=wp_evo_api burst=20 nodelay;
        proxy_pass http://127.0.0.1:{site_port};
{proxy_headers}
        add_header Cache-Control "no-store, no-cache, must-revalidate, private" always;
        add_header X-Robots-Tag "noindex, nofollow" always;
        add_header X-Content-Type-Options "nosniff" always;
        proxy_read_timeout 120s;
    }}

    # 7. 静态资源 1 年强缓存（配合版本号或 WebP/AVIF 使用）
    location ~* \\.(?:webp|avif|jpg|jpeg|png|gif|ico|svg|woff2|woff|css|js)$ {{
        proxy_pass http://127.0.0.1:{site_port};
{proxy_headers}
        expires 365d;
        add_header Cache-Control "public, max-age=31536000, immutable" always;
        add_header X-Content-Type-Options "nosniff" always;
    }}

    location / {{
        proxy_pass http://127.0.0.1:{site_port};
{proxy_headers}
        proxy_read_timeout 120s;
    }}
}}
"""


def build_openresty_security_snippet(domain: str, site_port: int = 8080) -> str:
    """生成 1Panel OpenResty 站点配置一键可粘贴安全加固片段（含限流与可选 CF 白名单指引）。"""
    return f"""# ==============================================================================
# 1Panel OpenResty 站点安全加固片段（域名：{domain} | 后端：127.0.0.1:{site_port}）
#
# 【第一步（必选）】把下面 Part A 粘贴到 1Panel → 网站 → {domain} → 配置 → 配置文件 的 server {{ ... }} 内：
# ==============================================================================

server_tokens off;
add_header X-Content-Type-Options "nosniff" always;
add_header X-Frame-Options "SAMEORIGIN" always;
add_header Referrer-Policy "strict-origin-when-cross-origin" always;
add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;

# 1. 禁止上传/缓存/升级目录执行 PHP
location ~* ^/wp-content/(?:cache|uploads|upgrade)/.*\\.php$ {{
    return 403;
}}

# 2. 封锁 EvolutionTranslate 编译态 PHP 快照目录
location ^~ /wp-content/cache/evolution-translate/ {{
    return 403;
}}

# 3. 封锁 EvolutionCache 私有缓存目录，仅放行 assets/ 静态资产（且禁隐藏文件与 .php）
location ^~ /wp-content/cache/feathercache/assets/ {{
    location ~ (?:/\\.|\\.php$) {{
        return 403;
    }}
    proxy_pass http://127.0.0.1:{site_port};
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    expires 365d;
    add_header Cache-Control "public, max-age=31536000, immutable" always;
    add_header X-Content-Type-Options "nosniff" always;
}}
location ^~ /wp-content/cache/feathercache/ {{
    return 403;
}}

# 4. 封锁公网 wp-cron.php 与扫描器/敏感备份文件（保留 /.well-known/ 供证书续签）
location = /wp-cron.php {{
    return 403;
}}
location ~* (?:/\\.(?!well-known/)|^/(?:xmlrpc\\.php|readme\\.html|license\\.txt|wp-config\\.php|debug\\.log)(?:$|/)|\\.(?:sql|bak|old|orig|swp|log|env|ini|dist)$) {{
    return 444;
}}

# ==============================================================================
# 【第二步（强烈推荐）】在 OpenResty 主配置 http {{ ... }} 块引入以下两项后再取消下方注释：
#   1) limit_req_zone $binary_remote_addr zone=wp_login:10m rate=10r/m;
#   2) limit_req_zone $binary_remote_addr zone=wp_evo_api:10m rate=30r/m;
#   3) include /opt/wp-site/{domain}/cloudflare-realip.conf;
# ==============================================================================
# location = /wp-login.php {{
#     limit_req zone=wp_login burst=5 nodelay;
#     proxy_pass http://127.0.0.1:{site_port};
#     proxy_set_header Host $host;
#     proxy_set_header X-Real-IP $remote_addr;
#     proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
#     proxy_set_header X-Forwarded-Proto $scheme;
# }}
# location ~* ^/wp-json/(?:evolutioncache|evolutiontranslate)/v1/ {{
#     limit_req zone=wp_evo_api burst=20 nodelay;
#     proxy_pass http://127.0.0.1:{site_port};
#     proxy_set_header Host $host;
#     proxy_set_header X-Real-IP $remote_addr;
#     proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
#     proxy_set_header X-Forwarded-Proto $scheme;
#     add_header Cache-Control "no-store, no-cache, must-revalidate, private" always;
#     add_header X-Robots-Tag "noindex, nofollow" always;
#     add_header X-Content-Type-Options "nosniff" always;
# }}
#
# 【第三步（可选源站隐藏）】开启 Cloudflare 橙云代理并签发证书后，可在 server {{}} 中引入：
# include /opt/wp-site/{domain}/cloudflare-origin-allowlist.conf;
"""


def _read_site_port(vps: RemoteSSH, domain: str, fallback: int = 8080) -> int:
    """从服务器 /opt/wp-site/<域名>/credentials.env 读取该站自动分配的本地端口。"""
    site_dir = f"/opt/wp-site/{domain}"
    res = vps.run(f"grep '^SITE_PORT=' {shlex.quote(site_dir)}/credentials.env 2>/dev/null | cut -d= -f2", timeout=20)
    raw = res.stdout.strip()
    if raw.isdigit():
        return int(raw)
    return fallback if fallback >= 1024 else 8080


def main() -> int:
    parser = argparse.ArgumentParser(description="配置 1Panel 专属安全域名与高防主站 Nginx/OpenResty 反向代理")
    parser.add_argument(
        "--skip-1panel-domain",
        action="store_true",
        help="已有 VPS 加站时跳过 1Panel 域名与 Nginx 覆盖，只为新网站新增独立反代配置",
    )
    args = parser.parse_args()

    cfg = load_config(require_source=False)
    skip_panel = args.skip_1panel_domain or cfg.vps_role == "existing"
    site_dir = f"/opt/wp-site/{cfg.domain}"

    if skip_panel:
        print(f"=== 已有 VPS 加站模式：只为 {cfg.domain} 新增独立反代与安全模板（保留原有 1Panel 与老网站）===\n")
    else:
        print(f"=== 配置 1Panel 安全入口（{cfg.panel_url}）与主站高防反代 ===\n")
        # 1. 在 Cloudflare 添加 houtai.<domain> 的 DNS 解析（先不走橙云，方便 Let's Encrypt 签发 HTTPS 证书）
        print(f"[1/3] 正在 Cloudflare 添加 {cfg.panel_fqdn} -> {cfg.vps_host} ...")
        cf = CloudflareClient(cfg.cf_api_token)
        zone = cf.get_zone(cfg.domain)
        cf.upsert_a_record(zone["id"], cfg.panel_fqdn, cfg.vps_host, proxied=False)
        print(f"  OK  Cloudflare 已配置 DNS：{cfg.panel_fqdn} -> {cfg.vps_host}")

    with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
        site_port = _read_site_port(vps, cfg.domain, fallback=cfg.site_port or 8080)

        # 无论系统 Nginx 还是 1Panel OpenResty，均在 /opt/wp-site/<域名>/ 落盘 OpenResty 片段、CF 真实 IP 与源站白名单模板
        cf_realip_b64 = base64.b64encode(build_cf_realip_conf().encode("utf-8")).decode("ascii")
        cf_allow_b64 = base64.b64encode(build_cf_origin_allowlist_conf().encode("utf-8")).decode("ascii")
        rate_limit_b64 = base64.b64encode(build_rate_limit_conf().encode("utf-8")).decode("ascii")
        openresty_b64 = base64.b64encode(
            build_openresty_security_snippet(cfg.domain, site_port=site_port).encode("utf-8")
        ).decode("ascii")

        vps.run(
            f"mkdir -p {shlex.quote(site_dir)} && "
            f"echo {cf_realip_b64} | base64 -d > {shlex.quote(site_dir)}/cloudflare-realip.conf && "
            f"echo {cf_allow_b64} | base64 -d > {shlex.quote(site_dir)}/cloudflare-origin-allowlist.conf && "
            f"echo {openresty_b64} | base64 -d > {shlex.quote(site_dir)}/openresty-security-snippet.conf",
            check=True,
        )

        p80 = vps.run("ss -tlnpH 'sport = :80' 2>/dev/null || true", timeout=20).stdout
        if any(k in p80.lower() for k in ("docker-proxy", "openresty", "caddy", "litespeed")) and "nginx" not in p80.lower():
            print(
                f"  [检测到 80 端口当前由 1Panel OpenResty 或其他网关接管]\n"
                f"  为避免与老网站抢占 80 端口，已跳过写入系统 /etc/nginx 配置！\n"
                f"  请在 1Panel → 网站 → 创建网站 → 反向代理 中添加：\n"
                f"    - 主域名：{cfg.domain}, www.{cfg.domain}\n"
                f"    - 代理地址：http://127.0.0.1:{site_port}\n"
                f"  并把已自动生成的安全加固片段粘贴进该站点的「配置文件」：\n"
                f"    - 安全规则片段：{site_dir}/openresty-security-snippet.conf\n"
                f"    - 可选 CF 源站白名单：{site_dir}/cloudflare-origin-allowlist.conf\n"
                f"  配好后直接继续下一步即可！"
            )
            return 0

        print(f"[2/3] 正在写入 {cfg.domain} 高防 Nginx 配置（含 CF 真实 IP 信任链、C 级限流与双插件目录隔离，转发至 127.0.0.1:{site_port}）...")
        wp_conf_b64 = base64.b64encode(build_wp_nginx_conf(cfg.domain, site_port=site_port).encode("utf-8")).decode("ascii")

        global_conf_cmd = (
            f"mkdir -p /etc/nginx/conf.d && "
            f"echo {cf_realip_b64} | base64 -d > /etc/nginx/conf.d/cloudflare-realip.conf && "
            f"echo {rate_limit_b64} | base64 -d > /etc/nginx/conf.d/wp-rate-limit.conf && "
        )

        if skip_panel:
            vps.run(
                global_conf_cmd
                + f"echo {wp_conf_b64} | base64 -d > /etc/nginx/sites-available/{shlex.quote(cfg.domain)}.conf && "
                f"ln -sf /etc/nginx/sites-available/{shlex.quote(cfg.domain)}.conf /etc/nginx/sites-enabled/{shlex.quote(cfg.domain)}.conf && "
                f"nginx -t && systemctl reload nginx",
                check=True,
            )
            print(f"  OK  新站 {cfg.domain} 高防 Nginx 反代已生效，原有 1Panel 与老网站配置未做任何改动！")
            print(f"  OK  可选 Cloudflare 源站白名单模板已保存在：{site_dir}/cloudflare-origin-allowlist.conf")
            print("\n✅ 新站 Nginx 反代配置完成！")
            return 0

        panel_conf_b64 = base64.b64encode(build_panel_nginx_conf(cfg.panel_fqdn, cfg.panel_port).encode("utf-8")).decode("ascii")
        vps.run(
            global_conf_cmd
            + f"echo {panel_conf_b64} | base64 -d > /etc/nginx/sites-available/1panel.conf && "
            f"echo {wp_conf_b64} | base64 -d > /etc/nginx/sites-available/{shlex.quote(cfg.domain)}.conf && "
            f"ln -sf /etc/nginx/sites-available/1panel.conf /etc/nginx/sites-enabled/1panel.conf && "
            f"ln -sf /etc/nginx/sites-available/{shlex.quote(cfg.domain)}.conf /etc/nginx/sites-enabled/{shlex.quote(cfg.domain)}.conf && "
            f"rm -f /etc/nginx/sites-enabled/default && "
            f"nginx -t && systemctl reload nginx",
            check=True,
        )
        print("  OK  Nginx 全局防伪造 IP、限流与站点高防配置校验通过并已重载")

        # 3. 为 1Panel 专属域名自动申请免费 HTTPS 证书
        print(f"[3/3] 正在为 {cfg.panel_fqdn} 自动申请免费 HTTPS 证书...")
        cert_res = vps.run(
            f"certbot --nginx -d {shlex.quote(cfg.panel_fqdn)} --non-interactive --agree-tos "
            f"-m {shlex.quote(cfg.admin_email)} --redirect",
            timeout=180,
        )
        if cert_res.code == 0:
            print(f"  OK  HTTPS 证书申请成功！你可以直接访问：{cfg.panel_url}")
        else:
            print(
                f"  [提示] 证书暂未立即签发（可能 DNS 刚生效还在传播中）：{(cert_res.stderr or cert_res.stdout)[:200]}\n"
                "  可等 2 分钟后重新运行本脚本，或临时通过 http 访问。"
            )

    print("\n✅ 1Panel 与主站高防反代配置完成！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
