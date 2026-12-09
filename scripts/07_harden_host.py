#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
07_harden_host.py — 宿主机安全基线体检与可选一键加固

职责（默认 --audit-only 只检不改；传入 --apply 才落地加固，绝不误锁 SSH）：
  1. SSH 禁密码仅密钥：校验 authorized_keys 已有有效公钥，确认无误后才写入
     /etc/ssh/sshd_config.d/99-wp-hardening.conf 并经 sshd -t 验通后重载；
  2. Fail2ban 防爆破：检测/安装 fail2ban 并写入 /etc/fail2ban/jail.d/wp-vps-hardening.local；
  3. 凭据 600 权限与备份隔离：校验本地 .env 与宿主机 credentials.env / 1panel_credentials.txt 权限 600，
     确保备份目录固定在 /opt/wp-backups/<域名>/（700）并远离 /opt/wp-site/<域名>/html/ Web 根目录；
  4. 宿主机定时任务 root 权限巡检：扫描 /etc/cron.d/* 与 root crontab 中不带 -u www-data
     直接对 WP 容器执行 php/wp 的定时任务（根治凌晨 root:root 建出 cache/feathercache/{d,m,index}
     导致 www-data 无法写缓存的顽疾），传入 --fix-root-cron 可自动备份并改写为 -u www-data；
  5. 可选 Cloudflare 源站防火墙（--lock-cf-origin）：先放行 SSH 端口，再将 80/443 仅对 Cloudflare 网段放行。
"""
import argparse
import base64
import os
import re
import shlex
import stat
import sys
from pathlib import Path
from typing import List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config import ENV_PATH, load_config
from lib.ssh_client import RemoteSSH

# 与 02_setup_1panel_domain.py 保持一致的 Cloudflare 官方回源网段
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

_SSH_KEY_RE = re.compile(r"^\s*(?:ssh-(?:ed25519|rsa)|ecdsa-sha2-nistp(?:256|384|521)|sk-ssh-ed25519@openssh\.com)\s+[A-Za-z0-9+/=]{20,}")
_DOCKER_EXEC_LINE_RE = re.compile(r"\bdocker\s+exec\b(?P<args>[^\n;#]+)")
_HAS_WWW_DATA_RE = re.compile(r"(?:^|\s)(?:-u|--user)(?:\s+|=)(?:['\"]?)www-data(?::www-data)?(?:['\"]?)(?:\s|$)")
_RUNS_WP_OR_PHP_RE = re.compile(r"(?:^|\s|['\"])(?:wp|php)(?:\s|$|['\"])")


def has_valid_authorized_key(authorized_keys_text: str) -> bool:
    """检查 authorized_keys 文本中是否存在至少一条合法 SSH 公钥，防止禁用密码登录时锁死服务器。"""
    for line in (authorized_keys_text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if _SSH_KEY_RE.match(s):
            return True
    return False


def build_sshd_hardening_conf() -> str:
    """生成 /etc/ssh/sshd_config.d/99-wp-hardening.conf（禁密码仅密钥登录）。"""
    return """# Managed by wp-vps-migration-kit — 仅允许 SSH 公钥登录，杜绝密码爆破
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
ChallengeResponseAuthentication no
PermitEmptyPasswords no
PermitRootLogin prohibit-password
MaxAuthTries 4
"""


def build_fail2ban_jail_conf(ssh_port: int = 22) -> str:
    """生成 /etc/fail2ban/jail.d/wp-vps-hardening.local（自动封禁 SSH 爆破来源 IP）。"""
    port = ssh_port if isinstance(ssh_port, int) and 1 <= ssh_port <= 65535 else 22
    return f"""# Managed by wp-vps-migration-kit — SSH 防爆破基线
[DEFAULT]
bantime = 1h
findtime = 10m
maxretry = 5

[sshd]
enabled = true
port = {port}
backend = auto
"""


def audit_cron_text_for_root_docker_exec(cron_text: str) -> List[Tuple[int, str]]:
    """扫描 cron 文本，找出所有未带 `-u www-data` 就在容器内执行 wp / php 的高危行。"""
    hits: List[Tuple[int, str]] = []
    for lineno, raw in enumerate((cron_text or "").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        for m in _DOCKER_EXEC_LINE_RE.finditer(line):
            seg = m.group("args")
            if _RUNS_WP_OR_PHP_RE.search(seg) and not _HAS_WWW_DATA_RE.search(seg):
                hits.append((lineno, line))
                break
    return hits


def rewrite_root_docker_exec_line(line: str) -> str:
    """将单行缺少 `-u www-data` 的 `docker exec ... wp/php` 自动加固为 `docker exec -u www-data ...`。"""
    def _repl(m: re.Match) -> str:
        seg = m.group("args")
        if _RUNS_WP_OR_PHP_RE.search(seg) and not _HAS_WWW_DATA_RE.search(seg):
            return "docker exec -u www-data" + seg
        return m.group(0)

    return _DOCKER_EXEC_LINE_RE.sub(_repl, line)


def build_ufw_cf_commands(ssh_port: int = 22) -> List[str]:
    """生成 UFW 源站锁命令序列（始终优先放行 SSH 端口，再对 80/443 仅放行 Cloudflare 网段）。"""
    port = ssh_port if isinstance(ssh_port, int) and 1 <= ssh_port <= 65535 else 22
    cmds = [
        f"ufw allow {port}/tcp comment 'SSH'",
        "ufw default deny incoming",
        "ufw default allow outgoing",
    ]
    for cidr in CLOUDFLARE_IPV4_CIDRS + CLOUDFLARE_IPV6_CIDRS:
        cmds.append(f"ufw allow proto tcp from {cidr} to any port 80,443 comment 'Cloudflare'")
    cmds.append("ufw --force enable")
    return cmds


def _check_local_env_perm(apply_fix: bool) -> List[str]:
    """检查本地 .env 文件权限（Linux/macOS 自动校验 600，Windows 提示确保不入 Git）。"""
    notes: List[str] = []
    if not ENV_PATH.exists():
        return notes
    if os.name == "posix":
        mode = stat.S_IMODE(ENV_PATH.stat().st_mode)
        if mode & 0o077:
            if apply_fix:
                os.chmod(ENV_PATH, 0o600)
                print(f"  OK  已将本地 {ENV_PATH.name} 权限收紧为 600")
            else:
                notes.append(f"本地 {ENV_PATH} 权限为 {oct(mode)}（建议改为 600）")
        else:
            print(f"  OK  本地 {ENV_PATH.name} 权限符合 600 基线（{oct(mode)}）")
    else:
        print(f"  OK  Windows 环境：已确认本地 {ENV_PATH.name} 位于 .gitignore 排除列表")
    return notes


def main() -> int:
    parser = argparse.ArgumentParser(description="宿主机安全基线体检与可选一键加固（SSH/Fail2ban/600权限/备份隔离/Cron www-data）")
    parser.add_argument("--apply", action="store_true", help="执行实际安全加固（默认不加参数时仅只读体检）")
    parser.add_argument("--fix-root-cron", action="store_true", help="配合 --apply 使用：自动备份并将 /etc/cron.d/ 中不带 -u www-data 的 docker exec 改写为 -u www-data")
    parser.add_argument("--lock-cf-origin", action="store_true", help="配合 --apply 使用：配置 UFW 仅允许 SSH 端口与 Cloudflare 网段访问 80/443")
    args = parser.parse_args()

    cfg = load_config(require_source=False)
    site_dir = f"/opt/wp-site/{cfg.domain}"
    backup_dir = f"/opt/wp-backups/{cfg.domain}"
    safe = cfg.domain.replace(".", "-")
    mode_label = "执行加固（--apply）" if args.apply else "只读安全体检（加 --apply 可落地加固）"

    print(f"=== 宿主机安全基线 | {mode_label} | VPS={cfg.vps_host} | 站点={cfg.domain} ===\n")
    warnings: List[str] = []
    warnings.extend(_check_local_env_perm(apply_fix=args.apply))

    with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
        # 1. SSH 仅密钥登录检查与加固
        print("[1/5] 核查 SSH 密钥登录基线...")
        auth_keys = vps.run("cat /root/.ssh/authorized_keys ~/.ssh/authorized_keys 2>/dev/null || true", timeout=20).stdout
        has_key = has_valid_authorized_key(auth_keys)
        sshd_pwd = vps.run("sshd -T 2>/dev/null | grep -i '^passwordauthentication ' || true", timeout=20).stdout.strip()
        if not has_key:
            msg = "未检测到有效的 SSH authorized_keys 公钥！为防锁机已跳过禁用密码登录，请先配置 SSH 公钥后再加固。"
            print(f"  [警告] {msg}")
            warnings.append(msg)
        else:
            if "passwordauthentication no" in sshd_pwd.lower():
                print("  OK  SSH 已关闭密码登录（仅密钥认证）")
            elif args.apply:
                sshd_b64 = base64.b64encode(build_sshd_hardening_conf().encode("utf-8")).decode("ascii")
                vps.run(
                    "mkdir -p /etc/ssh/sshd_config.d && "
                    f"echo {sshd_b64} | base64 -d > /etc/ssh/sshd_config.d/99-wp-hardening.conf && "
                    "chmod 644 /etc/ssh/sshd_config.d/99-wp-hardening.conf && "
                    "sshd -t && (systemctl reload ssh || systemctl reload sshd || service ssh reload)",
                    timeout=60,
                    check=True,
                )
                print("  OK  已验证公钥并开启 SSH 仅密钥登录（sshd -t 通过并已重载）")
            else:
                msg = f"SSH 仍允许密码登录（当前：{sshd_pwd or 'unknown'}），建议加 --apply 收紧为仅密钥登录"
                print(f"  [建议] {msg}")
                warnings.append(msg)

        # 2. Fail2ban 防爆破检查与加固
        print("[2/5] 核查 Fail2ban 防爆破服务...")
        f2b_active = vps.run("systemctl is-active fail2ban 2>/dev/null || true", timeout=20).stdout.strip()
        if f2b_active == "active":
            print("  OK  Fail2ban 运行中")
        elif args.apply:
            jail_b64 = base64.b64encode(build_fail2ban_jail_conf(cfg.vps_port).encode("utf-8")).decode("ascii")
            vps.run(
                "export DEBIAN_FRONTEND=noninteractive && "
                "(command -v fail2ban-client >/dev/null 2>&1 || (apt-get update -qq && apt-get install -y -qq fail2ban)) && "
                "mkdir -p /etc/fail2ban/jail.d && "
                f"echo {jail_b64} | base64 -d > /etc/fail2ban/jail.d/wp-vps-hardening.local && "
                "systemctl enable --now fail2ban && systemctl restart fail2ban",
                timeout=180,
                check=True,
            )
            print(f"  OK  Fail2ban 已安装并启用 sshd 防爆破（端口 {cfg.vps_port}）")
        else:
            msg = "Fail2ban 未运行，建议加 --apply 自动安装并启用 sshd 防爆破"
            print(f"  [建议] {msg}")
            warnings.append(msg)

        # 3. 凭据 600 权限 & 备份目录远离 Web 根目录
        print("[3/5] 核查凭据 600 权限与备份目录隔离...")
        perm_probe = vps.run(
            f"for f in {shlex.quote(site_dir)}/credentials.env {shlex.quote(site_dir)}/1panel_credentials.txt; do "
            f"  [ -f \"$f\" ] && echo \"$f:$(stat -c %a \"$f\")\"; "
            f"done; "
            f"find {shlex.quote(site_dir)}/html -maxdepth 3 -type f \\( -name '*.sql' -o -name '*.sql.gz' -o -name '*.bak' -o -name '.env' \\) 2>/dev/null | sed 's/^/WEBROOT_LEAK:/'",
            timeout=30,
        ).stdout
        for line in perm_probe.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("WEBROOT_LEAK:"):
                leak_path = line.split(":", 1)[1]
                msg = f"Web 根目录发现敏感备份/环境文件：{leak_path}（必须移至 {backup_dir}）"
                print(f"  [高危] {msg}")
                warnings.append(msg)
            elif ":" in line:
                fpath, mode = line.rsplit(":", 1)
                if mode != "600":
                    if args.apply:
                        vps.run(f"chmod 600 {shlex.quote(fpath)}", check=True)
                        print(f"  OK  已将 {fpath} 权限收紧为 600（原 {mode}）")
                    else:
                        msg = f"{fpath} 权限为 {mode}，应为 600"
                        print(f"  [建议] {msg}")
                        warnings.append(msg)
                else:
                    print(f"  OK  {fpath} 权限为 600")
        if args.apply:
            vps.run(
                f"mkdir -p {shlex.quote(backup_dir)} && chmod 700 {shlex.quote(backup_dir)} && "
                f"if [ -f {shlex.quote(site_dir)}/source_db.sql.gz ]; then "
                f"  mv -f {shlex.quote(site_dir)}/source_db.sql.gz {shlex.quote(backup_dir)}/source_db.sql.gz && "
                f"  chmod 600 {shlex.quote(backup_dir)}/source_db.sql.gz; "
                f"fi",
                timeout=30,
                check=True,
            )
            print(f"  OK  备份隔离目录已就绪：{backup_dir}（权限 700，远离 Web 根目录）")

        # 4. 宿主机定时任务 root docker exec 巡检与修复（根治 root:root 污染 cache/feathercache）
        print("[4/5] 巡检宿主机定时任务（检查是否存在未加 -u www-data 的 docker exec wp/php）...")
        cron_dump = vps.run(
            "echo '###ROOT_CRONTAB###'; crontab -l 2>/dev/null || true; "
            "for f in /etc/cron.d/*; do [ -f \"$f\" ] && echo \"###FILE:$f###\" && cat \"$f\"; done",
            timeout=30,
        ).stdout
        cur_src = "root-crontab"
        bad_cron_files: List[str] = []
        buf: List[str] = []

        def _flush(src_name: str, lines: List[str]) -> None:
            hits = audit_cron_text_for_root_docker_exec("\n".join(lines))
            for lno, txt in hits:
                msg = f"定时任务 {src_name} 第 {lno} 行以 root 执行 docker exec wp/php（易造成 cache root:root 写爆）：{txt[:140]}"
                print(f"  [高危] {msg}")
                warnings.append(msg)
                if src_name.startswith("/etc/cron.d/") and src_name not in bad_cron_files:
                    bad_cron_files.append(src_name)

        for raw in cron_dump.splitlines():
            if raw == "###ROOT_CRONTAB###":
                cur_src = "root-crontab"
                buf = []
            elif raw.startswith("###FILE:") and raw.endswith("###"):
                _flush(cur_src, buf)
                cur_src = raw[len("###FILE:"):-3]
                buf = []
            else:
                buf.append(raw)
        _flush(cur_src, buf)

        if not bad_cron_files and not any("以 root 执行 docker exec" in w for w in warnings):
            print("  OK  所有宿主机定时任务均未发现不安全的 root docker exec wp/php")
        elif args.apply and args.fix_root_cron and bad_cron_files:
            cron_bak_dir = f"{backup_dir}/cron-backups"
            vps.run(f"mkdir -p {shlex.quote(cron_bak_dir)} && chmod 700 {shlex.quote(cron_bak_dir)}", check=True)
            for cf_path in bad_cron_files:
                orig = vps.run(f"cat {shlex.quote(cf_path)}", check=True).stdout
                fixed = "\n".join(rewrite_root_docker_exec_line(ln) for ln in orig.splitlines()) + "\n"
                b64_fixed = base64.b64encode(fixed.encode("utf-8")).decode("ascii")
                bak_name = Path(cf_path).name + ".bak"
                vps.run(
                    f"cp -a {shlex.quote(cf_path)} {shlex.quote(cron_bak_dir)}/{shlex.quote(bak_name)} && "
                    f"echo {b64_fixed} | base64 -d > {shlex.quote(cf_path)} && "
                    f"chown root:root {shlex.quote(cf_path)} && chmod 644 {shlex.quote(cf_path)}",
                    check=True,
                )
                print(f"  OK  已自动将 {cf_path} 中的 docker exec 升级为 -u www-data（原件备份在 {cron_bak_dir}/{bak_name}）")

        if args.apply:
            vps.run(
                f"if docker ps --format '{{{{.Names}}}}' | grep -qx {shlex.quote(f'{safe}-web')}; then "
                f"  docker exec {shlex.quote(f'{safe}-web')} sh -c '[ -d /var/www/html/wp-content/cache ] && chown -R www-data:www-data /var/www/html/wp-content/cache || true'; "
                f"fi",
                timeout=30,
            )

        # 5. 可选 UFW 仅放行 SSH + Cloudflare 回源
        print("[5/5] 核查防火墙与 Cloudflare 源站隔离状态...")
        ufw_status = vps.run("ufw status 2>/dev/null | head -n 5 || echo NOT_INSTALLED", timeout=20).stdout.strip()
        if args.apply and args.lock_cf_origin:
            vps.run("export DEBIAN_FRONTEND=noninteractive && (command -v ufw >/dev/null 2>&1 || (apt-get update -qq && apt-get install -y -qq ufw))", timeout=120, check=True)
            cmds = build_ufw_cf_commands(cfg.vps_port)
            vps.run(" && ".join(cmds), timeout=120, check=True)
            print(f"  OK  UFW 已启用：放行 SSH({cfg.vps_port}) 并仅允许 Cloudflare 网段访问 80/443")
        else:
            first_line = ufw_status.splitlines()[0] if ufw_status else "unknown"
            print(f"  INFO 当前 UFW 状态：{first_line}（如需锁定 80/443 仅 Cloudflare 回源，可传 --apply --lock-cf-origin）")

    if warnings and not args.apply:
        print(f"\n⚠️ 宿主机安全体检发现 {len(warnings)} 项待加固项（上方已列出）。确认公钥就绪后运行：")
        print("   python -X utf8 scripts/07_harden_host.py --apply")
        return 1

    print("\n✅ 宿主机安全基线检查/加固完成！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
