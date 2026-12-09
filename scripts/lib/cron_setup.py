#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cron_setup.py — 独立安全的宿主机系统 WP-Cron 管理模块

为什么必须这样配（避坑根因）：
  1. 禁用 WordPress 内置访问触发（DISABLE_WP_CRON=true）后，如果宿主机 crontab 去打
     `http://127.0.0.1/wp-cron.php`（80 端口 OpenResty/Nginx），会被强制 301 跳到 HTTPS；
     而打公网 `https://域名/wp-cron.php` 又常被 Cloudflare WAF 拦成 403，导致定时发文、
     缓存预热、图片转码、翻译队列与自动更新全部悄无声息死掉。
  2. 传入多余的 `?doing_wp_cron=$(date +%s)` 整数参数容易与 WordPress 内部 microtime 锁冲突，
     应直接请求无参 `/wp-cron.php`。
  3. 必须直连该站点独立容器端口 `127.0.0.1:<SITE_PORT>`，附带 `Host` 与 `X-Forwarded-Proto: https`，
     走 Apache (`www-data`) 执行，彻底杜绝 `root` 权限脏文件，并用 `flock -n` 防重入叠加。
"""
import base64
import re
import shlex
from typing import Tuple


def safe_cron_slug(domain: str) -> str:
    """将域名转为 /etc/cron.d/ 允许的合法文件名标识（仅字母/数字/连字符，绝不含点号）。"""
    slug = re.sub(r"[^a-zA-Z0-9-]+", "-", (domain or "").strip().lower()).strip("-")
    return slug or "wp-site"


def cron_file_path(domain: str) -> str:
    """返回该站点专属的 /etc/cron.d/ 路径（一机多站完全隔离，互不覆盖）。"""
    return f"/etc/cron.d/wp-cron-{safe_cron_slug(domain)}"


def build_wp_cron_d(domain: str, site_port: int) -> str:
    """生成 /etc/cron.d/wp-cron-<slug> 文件内容（严格 LF 换行、带 flock 防重叠与单行状态日志）。"""
    if not isinstance(site_port, int) or site_port < 1024 or site_port > 65535:
        raise ValueError(f"非法站点端口：{site_port}")
    slug = safe_cron_slug(domain)
    lock_file = f"/run/wp-cron-{slug}.lock"
    log_file = f"/opt/wp-site/{domain}/cron-last.log"
    url = f"http://127.0.0.1:{site_port}/wp-cron.php"
    # 注意：/etc/cron.d/ 中 % 必须转义为 \%，否则 cron 会将其当作换行截断命令
    cmd = (
        f"/usr/bin/flock -n {lock_file} "
        f"/bin/sh -c 'code=$(/usr/bin/curl -sS -o /dev/null --max-time 120 "
        f"-w \"\\%{{http_code}}\" -H \"Host: {domain}\" -H \"X-Forwarded-Proto: https\" \"{url}\" 2>&1); "
        f"printf \"\\%s wp-cron:\\%s\\n\" \"$(date -u +\\%FT\\%TZ)\" \"$code\" > \"{log_file}\"'"
    )
    return (
        f"# Managed by wp-vps-migration-kit for {domain} (direct container port {site_port})\n"
        "SHELL=/bin/bash\n"
        "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n"
        f"*/5 * * * * root {cmd}\n"
    )


def build_docker_wp_exec_cmd(container_name: str, wp_args: str) -> str:
    """构造宿主机维护任务调用 WordPress 容器内 WP-CLI / PHP 的唯一合法命令（强制 -u www-data）。

    红线原因：若以 root 执行 docker exec <container> wp/php，WordPress/EvolutionCache 会在
    wp-content/cache/feathercache/{d,m,index} 下创建 root:root 属主目录，导致后续 Apache
    www-data 无法写入页面缓存（静默全站 MISS）。
    """
    cname = (container_name or "").strip()
    if not cname or not re.fullmatch(r"[a-zA-Z0-9_.-]+", cname):
        raise ValueError(f"非法容器名：{container_name}")
    args = (wp_args or "").strip()
    if not args:
        raise ValueError("维护命令参数不能为空")
    return f"docker exec -u www-data {cname} {args}"


def build_wp_maint_cron_d(
    domain: str,
    container_name: str,
    wp_command: str = "wp cron event run --due-now --path=/var/www/html",
    schedule: str = "15 4 * * *",
) -> str:
    """生成宿主机定时维护 /etc/cron.d/ 模板：强制 docker exec -u www-data + flock 防重入。"""
    slug = safe_cron_slug(domain)
    lock_file = f"/run/wp-maint-{slug}.lock"
    log_file = f"/opt/wp-site/{domain}/maint-last.log"
    exec_cmd = build_docker_wp_exec_cmd(container_name, wp_command)
    return (
        f"# Managed by wp-vps-migration-kit host maintenance for {domain} (strict -u www-data)\n"
        "SHELL=/bin/bash\n"
        "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n"
        f"{schedule} root /usr/bin/flock -n {lock_file} /bin/sh -c '{exec_cmd} > \"{log_file}\" 2>&1'\n"
    )


def read_site_port(vps, domain: str, fallback: int = 8080) -> int:
    """从服务器 /opt/wp-site/<域名>/credentials.env 读取该站自动分配的本地端口。"""
    site_dir = f"/opt/wp-site/{domain}"
    res = vps.run(
        f"grep '^SITE_PORT=' {shlex.quote(site_dir)}/credentials.env 2>/dev/null | cut -d= -f2",
        timeout=20,
    )
    raw = res.stdout.strip()
    if raw.isdigit():
        return int(raw)
    return fallback if 1024 <= fallback <= 65535 else 8080


def install_wp_cron(vps, domain: str, site_port: int, trigger_now: bool = True) -> Tuple[str, str]:
    """
    写入 /etc/cron.d/wp-cron-<slug>（644 root:root），确保系统 cron 服务在线，
    可选立即直连容器端口触发一次并返回 HTTP 状态码。
    """
    cron_path = cron_file_path(domain)
    content = build_wp_cron_d(domain, site_port)
    b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")

    vps.run(
        "command -v cron >/dev/null 2>&1 || (export DEBIAN_FRONTEND=noninteractive && apt-get update -qq && apt-get install -y -qq cron); "
        "systemctl enable --now cron >/dev/null 2>&1 || service cron start >/dev/null 2>&1 || true; "
        f"mkdir -p {shlex.quote(f'/opt/wp-site/{domain}')} && "
        f"echo {b64} | base64 -d > {shlex.quote(cron_path)} && "
        f"chown root:root {shlex.quote(cron_path)} && "
        f"chmod 644 {shlex.quote(cron_path)}",
        timeout=120,
        check=True,
    )

    if not trigger_now:
        return cron_path, "SKIPPED"

    code = verify_wp_cron_endpoint(vps, domain, site_port)
    return cron_path, code


def verify_wp_cron_endpoint(vps, domain: str, site_port: int) -> str:
    """直连容器本地端口触发一次 wp-cron.php（带 Host + HTTPS 代理头），返回 HTTP 状态码。"""
    slug = safe_cron_slug(domain)
    lock_file = f"/run/wp-cron-{slug}.lock"
    log_file = f"/opt/wp-site/{domain}/cron-last.log"
    res = vps.run(
        f"/usr/bin/flock -n {shlex.quote(lock_file)} "
        f"/usr/bin/curl -sS -o /dev/null --max-time 60 -w '%{{http_code}}' "
        f"-H {shlex.quote(f'Host: {domain}')} "
        f"-H 'X-Forwarded-Proto: https' "
        f"{shlex.quote(f'http://127.0.0.1:{site_port}/wp-cron.php')}",
        timeout=75,
    )
    code = (res.stdout or "").strip() or f"ERR({res.code})"
    vps.run(
        f"printf '%s wp-cron:%s\\n' \"$(date -u +%FT%TZ)\" {shlex.quote(code)} > {shlex.quote(log_file)}",
        timeout=15,
    )
    return code
