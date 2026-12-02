#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
00_preflight.py — 上线前环境体检（第 1 步）

检查项：
  1. 校验 Cloudflare API Token 有效且主域名已接入 Cloudflare 并处于 Active 状态；
  2. 校验新 VPS SSH 连通性、操作系统、可用内存与剩余磁盘空间；
  3. 若为迁移模式（MODE=migrate）：
     - Cloudways / Hostinger：直接测试从新 VPS 连通老主机 SSH；
     - SiteGround：自动在新 VPS 生成临时 SSH 公私钥，若尚未绑定公钥则打印公钥引导学员粘贴到 Site Tools。
"""
import argparse
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.cf_api import CloudflareClient
from lib.config import load_config
from lib.ssh_client import RemoteSSH

MIGRATION_KEY = "/root/.ssh/wp_migrate_ed25519"


def main() -> int:
    parser = argparse.ArgumentParser(description="检查 Cloudflare、新 VPS 与老主机的连通性与环境就绪度")
    parser.add_argument("--login-cf", action="store_true", help="若尚未登录 Cloudflare，自动弹出浏览器一键授权链接")
    args = parser.parse_args()

    cfg = load_config(require_source=True)
    print(f"=== 开始环境体检 | 模式: {cfg.mode} | 域名: {cfg.domain} ===\n")

    # 1. 检查 Cloudflare 浏览器一键授权（或 Token）与域名绑定状态
    print("[1/3] 正在检查 Cloudflare 授权与域名状态...")
    cf = CloudflareClient(cfg.cf_api_token)
    auth_info = cf.ensure_logged_in(interactive_login=args.login_cf)
    zone = cf.get_zone(cfg.domain)
    zone_status = zone.get("status", "unknown")
    print(f"  OK  Cloudflare 授权正常：{auth_info}")
    print(f"  OK  已找到域名 {cfg.domain}（Zone ID: {zone['id']}，状态: {zone_status}）")
    if zone_status != "active":
        print(
            f"\n[等待激活] 域名 {cfg.domain} 在 Cloudflare 的状态目前是 '{zone_status}'，还不是 active。\n"
            "请确认你已在域名注册商处改成 Cloudflare 提供的 2 条 Nameservers，等待生效后再重跑本脚本。"
        )
        return 1

    # 2. 检查新 VPS 连通性与资源（若为已有 VPS 加站，同步列出已有站点、80 端口占用者与内存预警）
    print(f"\n[2/3] 正在检查 VPS 连通性与硬件资源（角色: {cfg.vps_role}）...")
    with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
        info = vps.run(
            "echo OS=$(grep -m1 PRETTY_NAME /etc/os-release | cut -d= -f2 | tr -d '\"'); "
            "echo MEM_TOTAL_MB=$(free -m | awk '/Mem:/ {print $2}'); "
            "echo MEM_AVAIL_MB=$(free -m | awk '/Mem:/ {print $7}'); "
            "echo DISK_AVAIL=$(df -h / | awk 'NR==2 {print $4}'); "
            "echo EXISTING_SITES=$(ls -1 /opt/wp-site 2>/dev/null | paste -sd, - || true); "
            "echo PORT80_PROC=$(ss -tlnpH 'sport = :80' 2>/dev/null | head -n1 | grep -oE 'users:\\(\\(\"[^\"]+\"' | cut -d'\"' -f2 || echo none)"
        )
        print("  OK  VPS SSH 连通成功：")
        avail_mb = None
        for line in info.stdout.splitlines():
            print(f"      {line}")
            if line.startswith("MEM_AVAIL_MB="):
                raw_m = line.split("=", 1)[1].strip()
                if raw_m.isdigit():
                    avail_mb = int(raw_m)
        if cfg.vps_role == "existing" and avail_mb is not None and avail_mb < 600:
            print(
                f"  [内存提醒] 当前 VPS 剩余可用内存仅 {avail_mb} MB（每套 WP+MariaDB+Redis 约需 350–500 MB）。\n"
                "  建议确认已开启 Swap 虚拟内存或适当升级配置，避免多站同时访问时内存吃紧。"
            )

        if cfg.mode == "fresh":
            print("\n[3/3] 当前为全新建站模式（MODE=fresh），跳过老主机检查。")
            print("\n✅ 环境体检全部通过！可以继续运行 scripts/01_vps_bootstrap.py")
            return 0

        # 3. 迁移模式：检查从新 VPS 到老主机的服务器对服务器（S2S）连通性
        print(f"\n[3/3] 正在测试从新 VPS 直连老主机（{cfg.src_provider} | {cfg.src_host}:{cfg.src_port}）...")

        if cfg.src_provider == "siteground":
            # SiteGround 仅支持 SSH 密钥登录：自动在新 VPS 生成临时密钥
            vps.run(
                f"mkdir -p /root/.ssh && chmod 700 /root/.ssh && "
                f"[ -f {MIGRATION_KEY} ] || ssh-keygen -t ed25519 -N '' -f {MIGRATION_KEY} -C 'wp-migration-temp' >/dev/null",
                check=True,
            )
            test_cmd = (
                f"ssh -i {MIGRATION_KEY} -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=12 "
                f"-p {cfg.src_port} {shlex.quote(cfg.src_user)}@{shlex.quote(cfg.src_host)} 'echo S2S_OK'"
            )
            res = vps.run(test_cmd)
            if res.code == 0 and "S2S_OK" in res.stdout:
                print("  OK  新 VPS → SiteGround 服务器直连测试通过！")
            else:
                pub = vps.run(f"cat {MIGRATION_KEY}.pub", check=True).stdout
                print("\n[需要你复制粘贴 1 次公钥] SiteGround 默认禁用密码登录，请按下面 2 步授权：")
                print("  1) 打开 SiteGround → Site Tools → Devs → SSH Keys Manager → Import")
                print("  2) Key Name 填 migration-temp，Public Key 粘贴下面一整行并保存：\n")
                print(f"  {pub}\n")
                print("  保存后请重新运行：python -X utf8 scripts/00_preflight.py")
                return 2
        else:
            # Cloudways / Hostinger：先确认新 VPS 有 sshpass 以便免交互直传
            vps.run(
                "command -v sshpass >/dev/null 2>&1 || (apt-get update -qq && apt-get install -y -qq sshpass rsync)",
                timeout=180,
                check=True,
            )
            test_cmd = (
                f"SSHPASS={shlex.quote(cfg.src_pass)} sshpass -e "
                f"ssh -o StrictHostKeyChecking=no -o ConnectTimeout=12 "
                f"-p {cfg.src_port} {shlex.quote(cfg.src_user)}@{shlex.quote(cfg.src_host)} 'echo S2S_OK'"
            )
            res = vps.run(test_cmd)
            if res.code == 0 and "S2S_OK" in res.stdout:
                print(f"  OK  新 VPS → {cfg.src_provider} 服务器直连测试通过！")
            else:
                print(f"\n[连接失败] 无法从新 VPS 直连老主机：{res.stderr or res.stdout}")
                print("请核对 docs/02-source-host-guides.md 中的主机端口与 SSH 开关是否已启用。")
                return 1

    print("\n✅ 环境体检全部通过！下一步运行：python -X utf8 scripts/01_vps_bootstrap.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
