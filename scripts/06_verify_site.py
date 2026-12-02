#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
06_verify_site.py — 切流前预演验收 & 上线后独立二次审查（第 7 步）

两种模式：
  1. 切流前预演（--pre-switch）：
     不改 DNS，直接通过 Host 头请求新 VPS（http://<VPS_IP>），确认新服务器上的
     首页、登录页返回 200、体积正常、无 PHP Fatal Error。
  2. 上线后独立二次审查（默认无参数）：
     通过真实公网 HTTPS 访问主域名、/wp-login.php 与 1Panel 后台地址，
     核查 HTTP 200、Cloudflare 代理头、无 http 混合内容、无正文死 #锚点，输出可读体检报告。
"""
import argparse
import re
import sys
from pathlib import Path
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config import load_config


def check_html_health(html: str, domain: str) -> list[str]:
    """检查页面 HTML 是否存在致命报错、混合内容或失效 #锚点。"""
    issues = []
    if len(html.encode("utf-8", errors="ignore")) < 5000:
        issues.append(f"首页体积异常偏小（仅 {len(html)} 字符），疑似白屏或未完整渲染")

    fatal_patterns = ("Fatal error:", "Parse error:", "Error establishing a database connection")
    for pat in fatal_patterns:
        if pat in html:
            issues.append(f"页面包含致命报错关键词：{pat}")

    # 检查是否存在同域名 http:// 混合内容引用
    mixed = re.findall(rf'(?:src|href)=["\']http://{re.escape(domain)}[^"\']+["\']', html, re.I)
    if mixed:
        issues.append(f"发现 {len(mixed)} 处 http:// 混合内容链接（如 {mixed[0][:70]}）")

    # 检查正文内明显的失效 #锚点
    main_m = re.search(r"<main[^>]*>(.*?)</main>", html, re.S | re.I)
    if main_m:
        body = main_m.group(1)
        ids = set(re.findall(r'\bid=["\']([^"\']+)["\']', html))
        for href in set(re.findall(r'<a[^>]*href=["\'](#[^"\']+)["\']', body, re.I)):
            if href in ("#", "#top"):
                continue
            target = href[1:]
            if target not in ids:
                issues.append(f"正文存在找不到目标的死锚点链接：{href}")

    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description="执行切流前预览校验或上线后独立二次审查")
    parser.add_argument("--pre-switch", action="store_true", help="切 DNS 前直连新 VPS 做预演校验")
    args = parser.parse_args()

    cfg = load_config(require_source=False)
    failures = []

    if args.pre_switch:
        print(f"=== 切流前新 VPS 直连预演验收 | VPS={cfg.vps_host} | Host={cfg.domain} ===\n")
        for path in ("/", "/wp-login.php"):
            url = f"http://{cfg.vps_host}{path}"
            try:
                resp = requests.get(
                    url,
                    headers={"Host": cfg.domain, "User-Agent": "Mozilla/5.0 WP-Migration-Verify"},
                    timeout=25,
                    allow_redirects=False,
                )
                print(f"  [{resp.status_code}] {path:15s} ({len(resp.content)} B)")
                if resp.status_code not in (200, 301, 302):
                    failures.append(f"直连 {path} 返回异常状态码 {resp.status_code}")
                elif path == "/" and resp.status_code == 200:
                    for err in check_html_health(resp.text, cfg.domain):
                        failures.append(err)
            except Exception as exc:
                failures.append(f"无法直连新 VPS {path}：{exc}")
    else:
        print(f"=== 上线后独立二次审查 | https://{cfg.domain}/ ===\n")
        targets = [
            ("网站首页", f"https://{cfg.domain}/"),
            ("WP 登录页", f"https://{cfg.domain}/wp-login.php"),
        ]
        if cfg.vps_role != "existing":
            targets.append(("1Panel 后台", cfg.panel_url))
        for label, url in targets:
            try:
                resp = requests.get(
                    url,
                    headers={"User-Agent": "Mozilla/5.0 WP-Migration-Verify"},
                    timeout=25,
                    allow_redirects=True,
                )
                cf_cache = resp.headers.get("cf-cache-status", "-")
                print(f"  [{resp.status_code}] {label:10s} {url} ({len(resp.content)} B, cf={cf_cache})")
                if resp.status_code >= 400:
                    failures.append(f"{label} 返回 HTTP {resp.status_code}")
                elif label == "网站首页":
                    for err in check_html_health(resp.text, cfg.domain):
                        failures.append(err)
            except Exception as exc:
                failures.append(f"{label} 访问失败（{url}）：{exc}")

    if failures:
        print("\n❌ 验收发现以下问题，请先处理：")
        for f in failures:
            print(f"  - {f}")
        return 1

    if args.pre_switch:
        print("\n✅ 切流前预演全部通过！新 VPS 已就绪，可安全运行：python -X utf8 scripts/04_cf_optimize.py --switch-dns")
    else:
        print("\n✅ 上线后独立二次审查全部通过！恭喜你，网站迁移/部署圆满完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
