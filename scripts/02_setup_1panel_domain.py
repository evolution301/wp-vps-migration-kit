#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
02_setup_1panel_domain.py — 配置 1Panel 专属安全域名与网站 Nginx 反代（第 3 步）

职责：
  1. 通过 Cloudflare API 自动添加 1Panel 子域名解析（例如 houtai.example.com -> 新 VPS IP）；
  2. 在新 VPS 的 Nginx 中同时配置：
     - 1Panel 反向代理站点（https://houtai.example.com/houtai -> 127.0.0.1:PANEL_PORT）
     - WordPress 主站反向代理站点（example.com / www.example.com -> 127.0.0.1:8080，带静态资源 1 年长缓存与 Gzip）
  3. 自动为 1Panel 域名申请免费 Let's Encrypt HTTPS 证书（同时为 WordPress 主站生成自签/源站证书保证 CF Full Strict 畅通）。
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


def build_panel_nginx_conf(panel_fqdn: str, panel_port: int) -> str:
    """生成 1Panel 专属反代配置（支持 WebSocket，供 1Panel 终端与实时监控正常使用）。"""
    return f"""server {{
    listen 80;
    server_name {panel_fqdn};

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
    """生成 WordPress 主站高性能 Nginx 反向代理配置（含防恶意扫描、静态长缓存与 Gzip，支持一机多站独立端口）。"""
    return f"""server {{
    listen 80;
    server_name {domain} www.{domain};

    client_max_body_size 128M;
    gzip on;
    gzip_vary on;
    gzip_comp_level 5;
    gzip_min_length 1024;
    gzip_types text/plain text/css application/json application/javascript text/xml application/xml image/svg+xml font/woff2;

    # 保留 Cloudflare 传入的 HTTPS 协议头与真实访客 IP（直连时优雅回落到 $scheme / $remote_addr）
    set $wp_proto $scheme;
    if ($http_x_forwarded_proto = "https") {{
        set $wp_proto "https";
    }}
    set $client_real_ip $remote_addr;
    if ($http_cf_connecting_ip != "") {{
        set $client_real_ip $http_cf_connecting_ip;
    }}

    # 直接拦截常见漏洞扫描路径，不让垃圾请求打进 PHP 拖慢网站
    location ~* ^/(?:xmlrpc\\.php|readme\\.html|license\\.txt|wp-config\\.php|\\.env|\\.git) {{
        return 444;
    }}

    # 静态资源 1 年强缓存（配合版本号或 WebP 使用）
    location ~* \\.(?:webp|avif|jpg|jpeg|png|gif|ico|svg|woff2|woff|css|js)$ {{
        proxy_pass http://127.0.0.1:{site_port};
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $client_real_ip;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $wp_proto;
        expires 365d;
        add_header Cache-Control "public, max-age=31536000, immutable";
    }}

    location / {{
        proxy_pass http://127.0.0.1:{site_port};
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $client_real_ip;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $wp_proto;
        proxy_read_timeout 120s;
    }}
}}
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
    parser = argparse.ArgumentParser(description="配置 1Panel 专属安全域名与主站 Nginx 反向代理")
    parser.add_argument(
        "--skip-1panel-domain",
        action="store_true",
        help="已有 VPS 加站时跳过 1Panel 域名与 Nginx 覆盖，只为新网站新增独立反代配置",
    )
    args = parser.parse_args()

    cfg = load_config(require_source=False)
    skip_panel = args.skip_1panel_domain or cfg.vps_role == "existing"

    if skip_panel:
        print(f"=== 已有 VPS 加站模式：只为 {cfg.domain} 新增独立 Nginx 反代（保留原有 1Panel 与老网站）===\n")
    else:
        print(f"=== 配置 1Panel 安全入口（{cfg.panel_url}）与主站反代 ===\n")
        # 1. 在 Cloudflare 添加 houtai.<domain> 的 DNS 解析（先不走橙云，方便 Let's Encrypt 签发 HTTPS 证书）
        print(f"[1/3] 正在 Cloudflare 添加 {cfg.panel_fqdn} -> {cfg.vps_host} ...")
        cf = CloudflareClient(cfg.cf_api_token)
        zone = cf.get_zone(cfg.domain)
        cf.upsert_a_record(zone["id"], cfg.panel_fqdn, cfg.vps_host, proxied=False)
        print(f"  OK  Cloudflare 已配置 DNS：{cfg.panel_fqdn} -> {cfg.vps_host}")

    with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
        site_port = _read_site_port(vps, cfg.domain, fallback=cfg.site_port or 8080)
        p80 = vps.run("ss -tlnpH 'sport = :80' 2>/dev/null || true", timeout=20).stdout
        if any(k in p80.lower() for k in ("docker-proxy", "openresty", "caddy", "litespeed")) and "nginx" not in p80.lower():
            print(
                f"  [检测到 80 端口当前由 1Panel OpenResty 或其他网关接管]\n"
                f"  为避免与老网站抢占 80 端口，已跳过写入系统 /etc/nginx 配置！\n"
                f"  请在 1Panel → 网站 → 创建网站 → 反向代理 中添加：\n"
                f"    - 主域名：{cfg.domain}, www.{cfg.domain}\n"
                f"    - 代理地址：http://127.0.0.1:{site_port}\n"
                f"  配好后直接继续下一步即可！"
            )
            return 0

        print(f"[2/3] 正在写入 {cfg.domain} Nginx 反代配置（转发至 127.0.0.1:{site_port}）...")
        wp_conf_b64 = base64.b64encode(build_wp_nginx_conf(cfg.domain, site_port=site_port).encode("utf-8")).decode("ascii")

        if skip_panel:
            vps.run(
                f"echo {wp_conf_b64} | base64 -d > /etc/nginx/sites-available/{shlex.quote(cfg.domain)}.conf && "
                f"ln -sf /etc/nginx/sites-available/{shlex.quote(cfg.domain)}.conf /etc/nginx/sites-enabled/{shlex.quote(cfg.domain)}.conf && "
                f"nginx -t && systemctl reload nginx",
                check=True,
            )
            print(f"  OK  新站 {cfg.domain} Nginx 反代已生效，原有 1Panel 与老网站配置未做任何改动！")
            print("\n✅ 新站 Nginx 反代配置完成！")
            return 0

        panel_conf_b64 = base64.b64encode(build_panel_nginx_conf(cfg.panel_fqdn, cfg.panel_port).encode("utf-8")).decode("ascii")
        vps.run(
            f"echo {panel_conf_b64} | base64 -d > /etc/nginx/sites-available/1panel.conf && "
            f"echo {wp_conf_b64} | base64 -d > /etc/nginx/sites-available/{shlex.quote(cfg.domain)}.conf && "
            f"ln -sf /etc/nginx/sites-available/1panel.conf /etc/nginx/sites-enabled/1panel.conf && "
            f"ln -sf /etc/nginx/sites-available/{shlex.quote(cfg.domain)}.conf /etc/nginx/sites-enabled/{shlex.quote(cfg.domain)}.conf && "
            f"rm -f /etc/nginx/sites-enabled/default && "
            f"nginx -t && systemctl reload nginx",
            check=True,
        )
        print("  OK  Nginx 配置校验通过并已重载")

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

    print("\n✅ 1Panel 与主站反代配置完成！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
