#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
06_verify_site.py — 切流前预演验收、上线后独立二次审查 & 一键安全自检（第 7 步）

三种模式：
  1. 切流前预演（--pre-switch）：
     不改 DNS，直接通过 Host 头请求新 VPS（http://<VPS_IP>），确认新服务器上的
     首页、登录页返回 200、体积正常、无 PHP Fatal Error，且直连容器 WP-Cron 返回 200。
  2. 上线后独立二次审查（默认无参数）：
     通过真实公网 HTTPS 访问主域名、/wp-login.php 与 1Panel 后台地址，
     核查 HTTP 200、HTML 健康度、WP-Cron 直连 200，并自动执行一键安全自检。
  3. 上线后一键安全自检（--security-audit）：
     专项校验 7 项核心安全与缓存指标：
       - uploads/*.php 返回 403；
       - cache/feathercache/config.php（及旧 config.json）与 cache/evolution-translate/*.php 返回 403 或 0 字节；
       - xmlrpc.php / .env / 公网 wp-cron.php 被拦截；
       - 宿主机 wp-content/cache/ 零 root 属主目录/文件，且宿主机定时任务无 root docker exec wp/php；
       - 宿主机无公网暴露的 DB(3306) / Redis(6379) / 容器后端端口；
       - 直连容器端口 wp-cron.php 返回 200 + 首页缓存 HIT 检验（X-FeatherCache / cf-cache-status）；
       - 安全响应头齐全且无 X-Powered-By PHP 版本泄露。
"""
import argparse
import re
import shlex
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config import load_config
from lib.cron_setup import cron_file_path, read_site_port, verify_wp_cron_endpoint
from lib.ssh_client import RemoteSSH

# 与 07_harden_host.py 复用的高危 cron 检测正则（避免跨脚本硬依赖）
_DOCKER_EXEC_LINE_RE = re.compile(r"\bdocker\s+exec\b(?P<args>[^\n;#]+)")
_HAS_WWW_DATA_RE = re.compile(r"(?:^|\s)(?:-u|--user)(?:\s+|=)(?:['\"]?)www-data(?::www-data)?(?:['\"]?)(?:\s|$)")
_RUNS_WP_OR_PHP_RE = re.compile(r"(?:^|\s|['\"])(?:wp|php)(?:\s|$|['\"])")


def check_html_health(html: str, domain: str) -> List[str]:
    """检查页面 HTML 是否存在致命报错、混合内容或失效 #锚点。"""
    issues: List[str] = []
    if len(html.encode("utf-8", errors="ignore")) < 5000:
        issues.append(f"首页体积异常偏小（仅 {len(html)} 字符），疑似白屏或未完整渲染")

    fatal_patterns = ("Fatal error:", "Parse error:", "Error establishing a database connection")
    for pat in fatal_patterns:
        if pat in html:
            issues.append(f"页面包含致命报错关键词：{pat}")

    mixed = re.findall(rf'(?:src|href)=["\']http://{re.escape(domain)}[^"\']+["\']', html, re.I)
    if mixed:
        issues.append(f"发现 {len(mixed)} 处 http:// 混合内容链接（如 {mixed[0][:70]}）")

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


def evaluate_security_probe(
    kind: str,
    status_code: Optional[int],
    body_len: int,
    conn_closed: bool = False,
) -> Tuple[bool, str]:
    """判定单条公网安全探测是否达标（纯函数，便于单测）。

    kind 取值：
      - uploads_php: /wp-content/uploads/*.php 必须返回 403（或 Nginx 444 断连）
      - cache_config: /wp-content/cache/feathercache/config.php 等必须 403/404/断连，或 200 但 0 字节空白
      - blocked_endpoint: /xmlrpc.php、/.env、/wp-cron.php 等必须被拦截（非 200）
    """
    if conn_closed:
        return True, "444/断连（已拦截）"

    if status_code is None:
        return False, "请求失败且非主动断连"

    if kind == "uploads_php":
        if status_code == 403:
            return True, "HTTP 403（已禁止 uploads PHP 执行）"
        return False, f"期望 HTTP 403，实际返回 HTTP {status_code}（{body_len} B）"

    if kind == "cache_config":
        if status_code in (403, 404, 410):
            return True, f"HTTP {status_code}（已拦截直访）"
        if status_code == 200 and body_len == 0:
            return True, "HTTP 200 / 0 字节（<?php die(); ?> 防护生效）"
        return False, f"疑似暴露敏感缓存文件：HTTP {status_code}（{body_len} B）"

    # blocked_endpoint
    if status_code in (403, 404, 405, 410, 429):
        return True, f"HTTP {status_code}（已拦截）"
    return False, f"高危入口未被拦截：HTTP {status_code}（{body_len} B）"


def find_exposed_backend_ports(ss_output: str, site_port: int = 8080) -> List[str]:
    """解析 `ss -tlnH` 输出，检出任何监听在非回环地址上的 DB(3306)/Redis(6379)/站点后端端口。"""
    watched_ports = {3306, 6379, site_port} | set(range(8080, 8200))
    exposed: List[str] = []
    for raw in (ss_output or "").splitlines():
        parts = raw.split()
        if len(parts) < 4:
            continue
        local_addr = parts[3]
        if ":" not in local_addr:
            continue
        host_part, port_str = local_addr.rsplit(":", 1)
        if not port_str.isdigit():
            continue
        port = int(port_str)
        if port not in watched_ports:
            continue
        host_clean = host_part.strip("[]")
        # 仅允许回环或 Docker 私有桥接网段，拒绝 0.0.0.0 / :: / * 或公网 IP
        if host_clean in ("127.0.0.1", "::1") or host_clean.startswith(("127.", "172.", "10.", "192.168.")):
            continue
        exposed.append(local_addr)
    return exposed


def has_cache_hit(headers: Dict[str, str]) -> Tuple[bool, str]:
    """从响应头判定页面是否命中整页缓存或 Cloudflare 边缘缓存。"""
    lower = {k.lower(): v for k, v in (headers or {}).items()}
    fc = lower.get("x-feathercache", "")
    cf = lower.get("cf-cache-status", "")
    ls = lower.get("x-litespeed-cache", "")
    tags = []
    hit = False
    if fc:
        tags.append(f"X-FeatherCache={fc}")
        if "hit" in fc.lower():
            hit = True
    if cf:
        tags.append(f"cf-cache-status={cf}")
        if cf.upper() in ("HIT", "STALE", "REVALIDATED"):
            hit = True
    if ls:
        tags.append(f"X-LiteSpeed-Cache={ls}")
        if "hit" in ls.lower():
            hit = True
    return hit, (", ".join(tags) if tags else "无缓存命中头")


def run_public_security_probes(domain: str, check_cache_hit: bool = True) -> Tuple[List[str], List[str]]:
    """执行公网侧安全与缓存探测，返回 (failures, warnings)。"""
    failures: List[str] = []
    warnings: List[str] = []
    probes = [
        ("uploads/*.php 防执行", f"https://{domain}/wp-content/uploads/_wp_kit_sec_probe.php", "uploads_php"),
        ("EvolutionCache config.php", f"https://{domain}/wp-content/cache/feathercache/config.php", "cache_config"),
        ("EvolutionCache config.json", f"https://{domain}/wp-content/cache/feathercache/config.json", "cache_config"),
        ("EvolutionTranslate 快照目录", f"https://{domain}/wp-content/cache/evolution-translate/_wp_kit_sec_probe.php", "cache_config"),
        ("xmlrpc.php 阻断", f"https://{domain}/xmlrpc.php", "blocked_endpoint"),
        (".env 敏感文件阻断", f"https://{domain}/.env", "blocked_endpoint"),
        ("公网 wp-cron.php 阻断", f"https://{domain}/wp-cron.php", "blocked_endpoint"),
    ]
    ua = {"User-Agent": "Mozilla/5.0 WP-VPS-Security-Audit"}

    for label, url, kind in probes:
        status_code: Optional[int] = None
        body_len = 0
        conn_closed = False
        try:
            r = requests.get(url, headers=ua, timeout=15, allow_redirects=False)
            status_code = r.status_code
            body_len = len(r.content)
        except requests.exceptions.ConnectionError:
            # Nginx return 444 会直接关闭 TCP 连接，属于预期强拦截
            conn_closed = True
        except Exception as exc:
            failures.append(f"安全探测异常 [{label}] {url}：{exc}")
            continue

        ok, detail = evaluate_security_probe(kind, status_code, body_len, conn_closed=conn_closed)
        mark = "OK  " if ok else "FAIL"
        print(f"  [{mark}] {label:28s} -> {detail}")
        if not ok:
            failures.append(f"安全项未通过 [{label}]（{url}）：{detail}")

    # 校验首页安全头与缓存 HIT（连续 GET 两次，第二次检测是否命中缓存）
    if check_cache_hit:
        home_url = f"https://{domain}/"
        last_resp = None
        for _ in range(2):
            try:
                last_resp = requests.get(home_url, headers=ua, timeout=20, allow_redirects=True)
            except Exception as exc:
                failures.append(f"首页安全头/缓存探测失败：{exc}")
                last_resp = None
                break
        if last_resp is not None:
            hdrs = {k.lower(): v for k, v in last_resp.headers.items()}
            if "x-powered-by" in hdrs and "php" in hdrs["x-powered-by"].lower():
                failures.append(f"响应头泄露 PHP 版本：X-Powered-By: {hdrs['x-powered-by']}（请确认 99-opcache-speed.ini 已设 expose_php=Off）")
            else:
                print("  [OK  ] 响应头隐身校验                   -> 无 X-Powered-By PHP 版本泄露")

            if hdrs.get("x-content-type-options", "").lower() != "nosniff":
                warnings.append("首页缺少 X-Content-Type-Options: nosniff 安全头")
            else:
                print("  [OK  ] 安全响应头校验                   -> X-Content-Type-Options: nosniff")

            hit, hit_desc = has_cache_hit(dict(last_resp.headers))
            if hit:
                print(f"  [OK  ] 首页缓存命中校验                 -> {hit_desc}")
            else:
                warnings.append(f"首页第 2 次访问尚未命中整页/边缘缓存（{hit_desc}）；若已安装 EvolutionCache 请核查缓存目录属主与预热")
                print(f"  [WARN] 首页缓存命中校验                 -> {hit_desc}")

    return failures, warnings


def verify_vps_local_health(cfg, check_home_html: bool = False, check_security: bool = False) -> List[str]:
    """通过 SSH 直连容器本地端口校验 WP-Cron 200、无 root 缓存目录、无公网后端端口与无不安全 root cron。"""
    issues: List[str] = []
    site_dir = f"/opt/wp-site/{cfg.domain}"
    try:
        with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
            site_port = read_site_port(vps, cfg.domain, fallback=cfg.site_port or 8080)
            cpath = cron_file_path(cfg.domain)
            has_cron = "YES" in vps.run(f"[ -f {shlex.quote(cpath)} ] && echo YES || echo NO", timeout=15).stdout
            if not has_cron:
                issues.append(f"缺少系统 WP-Cron 配置文件 {cpath}（请先运行 scripts/05_apply_wp_opt.py）")
            else:
                code = verify_wp_cron_endpoint(vps, cfg.domain, site_port)
                print(f"  [{code:3s}] WP-Cron 直连容器 127.0.0.1:{site_port}/wp-cron.php ({cpath})")
                if code != "200":
                    issues.append(f"WP-Cron 直连容器返回异常状态码 {code}（期望 200）")

            if check_home_html:
                home_res = vps.run(
                    f"curl -sS --max-time 25 -w '\\n__HTTP_CODE__:%{{http_code}}' "
                    f"-H {shlex.quote(f'Host: {cfg.domain}')} -H 'X-Forwarded-Proto: https' "
                    f"{shlex.quote(f'http://127.0.0.1:{site_port}/')}",
                    timeout=35,
                )
                marker = "\n__HTTP_CODE__:"
                if marker in home_res.stdout:
                    body, code_str = home_res.stdout.rsplit(marker, 1)
                    code_str = code_str.strip()
                    print(f"  [{code_str:3s}] 容器直连首页 127.0.0.1:{site_port}/ ({len(body.encode('utf-8', errors='ignore'))} B)")
                    if code_str != "200":
                        issues.append(f"容器直连首页返回 HTTP {code_str}")
                    else:
                        issues.extend(check_html_health(body, cfg.domain))
                else:
                    issues.append("无法通过 SSH 直连容器端口获取首页 HTML")

            if check_security:
                # 1. 检查 wp-content/cache 下是否存在任何 root 属主目录或文件
                root_cache = vps.run(
                    f"[ -d {shlex.quote(site_dir)}/html/wp-content/cache ] && "
                    f"find {shlex.quote(site_dir)}/html/wp-content/cache -user root 2>/dev/null | head -n 10 || true",
                    timeout=30,
                ).stdout.strip()
                if root_cache:
                    sample = root_cache.splitlines()[0]
                    issues.append(f"wp-content/cache 存在 root 属主目录/文件（如 {sample}），会导致 www-data 无法写缓存！请修复 chown 并排查 root cron")
                    print(f"  [FAIL] 缓存目录属主校验                 -> 发现 root 属主：{sample}")
                else:
                    print("  [OK  ] 缓存目录属主校验                 -> wp-content/cache 下零 root 属主文件")

                # 2. 检查是否存在公网监听的 DB(3306)/Redis(6379)/WP 后端端口
                ss_out = vps.run("ss -tlnH 2>/dev/null || true", timeout=20).stdout
                exposed = find_exposed_backend_ports(ss_out, site_port=site_port)
                if exposed:
                    issues.append(f"发现公网暴露的后端/数据库端口：{', '.join(exposed)}（必须绑定 127.0.0.1 或仅容器内网访问）")
                    print(f"  [FAIL] 后端端口暴露校验                 -> 发现公网监听：{', '.join(exposed)}")
                else:
                    print("  [OK  ] 后端端口暴露校验                 -> 零公网暴露的 DB/Redis/WP 容器端口")

                # 3. 检查 credentials.env 权限与 Web 根目录无备份泄露
                cred_mode = vps.run(
                    f"[ -f {shlex.quote(site_dir)}/credentials.env ] && stat -c %a {shlex.quote(site_dir)}/credentials.env || echo MISSING",
                    timeout=15,
                ).stdout.strip()
                if cred_mode not in ("600", "MISSING"):
                    issues.append(f"{site_dir}/credentials.env 权限为 {cred_mode}（必须为 600）")
                web_leaks = vps.run(
                    f"find {shlex.quote(site_dir)}/html -maxdepth 3 -type f \\( -name '*.sql' -o -name '*.sql.gz' -o -name '*.bak' -o -name '.env' \\) 2>/dev/null | head -n 5 || true",
                    timeout=20,
                ).stdout.strip()
                if web_leaks:
                    issues.append(f"Web 根目录残留敏感文件：{web_leaks.splitlines()[0]}（请移出 Web 根目录）")

                # 4. 检查宿主机定时任务是否存在未加 -u www-data 的 docker exec wp/php
                cron_txt = vps.run(
                    "(crontab -l 2>/dev/null || true; cat /etc/cron.d/* 2>/dev/null || true)",
                    timeout=20,
                ).stdout
                bad_cron = []
                for raw in cron_txt.splitlines():
                    line = raw.strip()
                    if not line or line.startswith("#"):
                        continue
                    for m in _DOCKER_EXEC_LINE_RE.finditer(line):
                        seg = m.group("args")
                        if _RUNS_WP_OR_PHP_RE.search(seg) and not _HAS_WWW_DATA_RE.search(seg):
                            bad_cron.append(line[:120])
                            break
                if bad_cron:
                    issues.append(f"宿主机定时任务存在未加 -u www-data 的 docker exec wp/php：{bad_cron[0]}")
                    print(f"  [FAIL] 宿主机 Cron 权限校验             -> 发现危险 root exec：{bad_cron[0]}")
                else:
                    print("  [OK  ] 宿主机 Cron 权限校验             -> 无不安全的 root docker exec wp/php")
    except Exception as exc:
        issues.append(f"SSH 校验容器健康度与安全基线失败：{exc}")
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description="执行切流前预览校验、上线后独立二次审查或一键安全自检")
    parser.add_argument("--pre-switch", action="store_true", help="切 DNS 前直连新 VPS 做预演校验")
    parser.add_argument("--security-audit", action="store_true", help="运行上线后一键安全自检（403/0字节/无root缓存/无公网后端端口/WP-Cron 200/缓存HIT）")
    parser.add_argument("--require-cache-hit", action="store_true", help="将未命中整页/边缘缓存视为失败项（适合已安装 EvolutionCache 后严格验收）")
    parser.add_argument("--skip-ssh", action="store_true", help="跳过 SSH 侧 WP-Cron、属主与端口复核（仅测公网 HTTP）")
    args = parser.parse_args()

    cfg = load_config(require_source=False)
    failures: List[str] = []
    warnings: List[str] = []

    if args.pre_switch:
        print(f"=== 切流前新 VPS 直连预演验收 | VPS={cfg.vps_host} | Host={cfg.domain} ===\n")
        home_html_checked = False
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
                    home_html_checked = True
                    failures.extend(check_html_health(resp.text, cfg.domain))
            except Exception as exc:
                failures.append(f"无法直连新 VPS {path}：{exc}")

        if not args.skip_ssh:
            failures.extend(verify_vps_local_health(cfg, check_home_html=not home_html_checked, check_security=True))
    elif args.security_audit:
        print(f"=== 上线后一键安全自检 | https://{cfg.domain}/ ===\n")
        sec_fail, sec_warn = run_public_security_probes(cfg.domain, check_cache_hit=True)
        failures.extend(sec_fail)
        warnings.extend(sec_warn)
        if args.require_cache_hit and any("尚未命中整页/边缘缓存" in w for w in sec_warn):
            failures.append("已开启 --require-cache-hit，但首页第 2 次访问仍未命中缓存 HIT")
        if not args.skip_ssh:
            failures.extend(verify_vps_local_health(cfg, check_home_html=False, check_security=True))
    else:
        print(f"=== 上线后独立二次审查与安全自检 | https://{cfg.domain}/ ===\n")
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
                    failures.extend(check_html_health(resp.text, cfg.domain))
            except Exception as exc:
                failures.append(f"{label} 访问失败（{url}）：{exc}")

        print("\n--- 安全自检探测 ---")
        sec_fail, sec_warn = run_public_security_probes(cfg.domain, check_cache_hit=True)
        failures.extend(sec_fail)
        warnings.extend(sec_warn)
        if args.require_cache_hit and any("尚未命中整页/边缘缓存" in w for w in sec_warn):
            failures.append("已开启 --require-cache-hit，但首页第 2 次访问仍未命中缓存 HIT")
        if not args.skip_ssh:
            failures.extend(verify_vps_local_health(cfg, check_home_html=False, check_security=True))

    if warnings:
        print("\n⚠️ 提醒项（非阻断）：")
        for w in warnings:
            print(f"  - {w}")

    if failures:
        print("\n❌ 验收发现以下问题，请先处理：")
        for f in failures:
            print(f"  - {f}")
        return 1

    if args.pre_switch:
        print("\n✅ 切流前预演与安全基线全部通过！新 VPS 已就绪，可安全运行：python -X utf8 scripts/04_cf_optimize.py --switch-dns")
    elif args.security_audit:
        print("\n✅ 上线后一键安全自检全部通过！")
    else:
        print("\n✅ 上线后独立二次审查与安全自检全部通过！恭喜你，网站迁移/部署圆满完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
