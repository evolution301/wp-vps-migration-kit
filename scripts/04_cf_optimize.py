#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
04_cf_optimize.py — Cloudflare 免费极速配置、DNS 切换与一键清缓存（第 6 步）

职责：
  1. 切流前自动备份当前 Cloudflare DNS 记录到 migration_logs/，随时支持秒级回滚；
  2. （传入 --switch-dns 时）把主域名与 www 指向新 VPS，自动申请 Let's Encrypt 源站证书，再开启橙云代理；
  3. 自动开启 Cloudflare 免费版核心提速与安全项：
     SSL Full (Strict) / Always Use HTTPS / Automatic HTTPS Rewrites / Brotli / HTTP3 / 0-RTT；
  4. 执行一次全站清缓存（也支持 --purge-only 供日常单独清缓存使用）。
"""
import argparse
import json
import shlex
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.cf_api import CloudflareClient
from lib.config import ROOT_DIR, load_config
from lib.ssh_client import RemoteSSH


def main() -> int:
    parser = argparse.ArgumentParser(description="配置 Cloudflare 免费加速项、切换主域名解析与清理缓存")
    parser.add_argument("--switch-dns", action="store_true", help="将主域名与 www 的 A 记录切换至新 VPS（切前自动备份旧记录）")
    parser.add_argument("--purge-only", action="store_true", help="仅清理 Cloudflare 整站缓存，不改动其他配置")
    args = parser.parse_args()

    cfg = load_config(require_source=False)
    cf = CloudflareClient(cfg.cf_api_token)
    zone = cf.get_zone(cfg.domain)
    zone_id = zone["id"]

    if args.purge_only:
        cf.purge_everything(zone_id)
        print(f"✅ 已清空 {cfg.domain} 的 Cloudflare 整站边缘缓存！")
        return 0

    print(f"=== 配置 Cloudflare 加速与 DNS | 域名: {cfg.domain} ===\n")

    if args.switch_dns:
        # 1. 备份当前 DNS 记录（方便回滚）
        log_dir = ROOT_DIR / "migration_logs"
        log_dir.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_file = log_dir / f"dns_backup_{cfg.domain}_{stamp}.json"
        old_records = cf.list_dns_records(zone_id)
        backup_file.write_text(json.dumps(old_records, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[1/4] 已备份原有 DNS 记录至：{backup_file}")

        # 2. 先灰云切到新 VPS，方便 Certbot 自动签发受信任的 Let's Encrypt 源站证书
        print(f"[2/4] 正在切换 {cfg.domain} 与 www.{cfg.domain} -> {cfg.vps_host} 并签发源站 HTTPS 证书...")
        cf.upsert_a_record(zone_id, cfg.domain, cfg.vps_host, proxied=False)
        cf.upsert_a_record(zone_id, f"www.{cfg.domain}", cfg.vps_host, proxied=False)
        time.sleep(8)

        ssl_mode = "full"
        with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
            p80 = vps.run("ss -tlnpH 'sport = :80' 2>/dev/null || true", timeout=20).stdout.lower()
            has_certbot = "YES" in vps.run("command -v certbot >/dev/null 2>&1 && echo YES || echo NO", timeout=15).stdout
            managed_by_other = any(k in p80 for k in ("docker-proxy", "openresty", "caddy", "litespeed")) and "nginx" not in p80

            if has_certbot and not managed_by_other:
                cert_res = vps.run(
                    f"certbot --nginx -d {shlex.quote(cfg.domain)} -d www.{shlex.quote(cfg.domain)} "
                    f"--non-interactive --agree-tos -m {shlex.quote(cfg.admin_email)} --redirect",
                    timeout=180,
                )
                if cert_res.code == 0:
                    print("  OK  源站 Let's Encrypt HTTPS 证书签发成功（可开启 SSL Full Strict）")
                    ssl_mode = "strict"
                else:
                    print(
                        "  [提示] Certbot 暂未立即签发证书，正在探测源站 443 端口是否已有可用证书..."
                    )
                    ssl_mode = ""
            else:
                print("  [检测] 80/443 端口由 1Panel OpenResty/其他网关管理，跳过系统 certbot --nginx，改为探测源站 443 证书状态...")
                ssl_mode = ""

            if not ssl_mode:
                strict_ok = vps.run(
                    f"curl -fsSI --max-time 10 --resolve {shlex.quote(cfg.domain)}:443:127.0.0.1 "
                    f"https://{shlex.quote(cfg.domain)}/ >/dev/null 2>&1 && echo STRICT_OK || echo NO",
                    timeout=20,
                ).stdout
                full_ok = vps.run(
                    f"curl -ksSI --max-time 10 --resolve {shlex.quote(cfg.domain)}:443:127.0.0.1 "
                    f"https://{shlex.quote(cfg.domain)}/ >/dev/null 2>&1 && echo FULL_OK || echo NO",
                    timeout=20,
                ).stdout
                if "STRICT_OK" in strict_ok:
                    print("  OK  源站 443 已有受信任 HTTPS 证书，启用 SSL Full (Strict)")
                    ssl_mode = "strict"
                elif "FULL_OK" in full_ok:
                    print("  OK  源站 443 已启用 HTTPS（自签/源站证书），启用 SSL Full（绝不降级 Flexible 防止 301 死循环）")
                    ssl_mode = "full"
                else:
                    print(
                        "  [注意] 源站 443 尚未监听 HTTPS，临时采用 Cloudflare SSL Flexible 保证可访问；\n"
                        "  请在 1Panel 为主域名签发证书后重跑 python -X utf8 scripts/04_cf_optimize.py 切到 Full (Strict)！"
                    )
                    ssl_mode = "flexible"

        # 3. 切回橙云代理享受全球 CDN 加速与防火墙保护
        cf.upsert_a_record(zone_id, cfg.domain, cfg.vps_host, proxied=True)
        cf.upsert_a_record(zone_id, f"www.{cfg.domain}", cfg.vps_host, proxied=True)
        print("  OK  主域名与 www 已开启 Cloudflare 橙云全球加速")
    else:
        ssl_mode = "strict"

    # 4. 开启 Cloudflare 免费版核心提速与安全项（显式关闭 Rocket Loader 防破坏现代 JS 与 EvolutionCache/Translate）
    print("[3/4] 正在开启 Cloudflare 免费加速与安全参数...")
    settings = [
        ("ssl", ssl_mode),
        ("min_tls_version", "1.2"),
        ("tls_1_3", "on"),
        ("always_use_https", "on"),
        ("automatic_https_rewrites", "on"),
        ("browser_check", "on"),
        ("brotli", "on"),
        ("http3", "on"),
        ("0rtt", "on"),
        ("rocket_loader", "off"),
    ]
    for key, val in settings:
        try:
            cf.update_zone_setting(zone_id, key, val)
            print(f"  OK  {key} = {val}")
        except Exception as exc:
            print(f"  [跳过] {key} 设置失败（部分免费套餐可能无此项）：{exc}")

    # 5. 清空整站缓存并自动回填预热首页（防清完缓存后首访撞上冷回源慢加载）
    print("[4/4] 正在清理 Cloudflare 边缘缓存并自动回填预热首页...")
    cf.purge_everything(zone_id)
    import requests as _req
    home_url = f"https://{cfg.domain}/"
    statuses = []
    for _ in range(2):
        try:
            r = _req.get(home_url, headers={"User-Agent": "Mozilla/5.0 WP-Warm"}, timeout=20)
            statuses.append(f"{r.status_code}/{r.headers.get('cf-cache-status', '-')}")
        except Exception:
            statuses.append("ERR")
    print(f"  OK  边缘缓存已清空并回填预热（{home_url} -> {' → '.join(statuses)}）")

    print("\n✅ Cloudflare 加速配置与 DNS 切换完成！下一步请跑最终独立复查：python -X utf8 scripts/06_verify_site.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
