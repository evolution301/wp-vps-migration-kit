#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
03_migrate_s2s.py — 三大老主机服务器对服务器（S2S）高速迁移（第 4 步）

支持：
  - Cloudways（端口 22，自动探测 applications/<app_id>/public_html）
  - Hostinger（端口 65002，自动探测 domains/<域名>/public_html）
  - SiteGround（端口 18765，复用 00_preflight.py 生成的临时 SSH 密钥，自动探测 www/<域名>/public_html）

核心安全机制：
  - 全程对老主机【只读】，不删除、不改写老主机任何文件与数据库；
  - 从老主机读取 wp-config.php 中的数据库凭据，流式 mysqldump 压缩直传至新 VPS；
  - 用 rsync / tar 管道把 wp-content 直接同步到新 VPS；
  - 自动导入新 VPS 的 MariaDB 容器、同步表前缀并修复文件属主为 www-data。
"""
import argparse
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config import load_config
from lib.ssh_client import RemoteSSH

MIGRATION_KEY = "/root/.ssh/wp_migrate_ed25519"


def _ssh_prefix(cfg) -> str:
    """按老主机提供商构造从新 VPS 发往老主机的 SSH 前缀命令。"""
    if cfg.src_provider == "siteground":
        return f"ssh -i {MIGRATION_KEY} -o BatchMode=yes -o StrictHostKeyChecking=no -p {cfg.src_port}"
    return f"SSHPASS={shlex.quote(cfg.src_pass)} sshpass -e ssh -o StrictHostKeyChecking=no -p {cfg.src_port}"


def _detect_wp_path(vps: RemoteSSH, cfg) -> str:
    """按三大主机商目录规律自动定位老主机 WordPress 根目录。"""
    if cfg.src_wp_path:
        return cfg.src_wp_path

    candidates = []
    if cfg.src_provider == "cloudways":
        if cfg.src_app_id:
            candidates.append(f"applications/{cfg.src_app_id}/public_html")
        candidates.append("applications/*/public_html")
    elif cfg.src_provider == "hostinger":
        candidates.extend([f"domains/{cfg.domain}/public_html", "public_html"])
    elif cfg.src_provider == "siteground":
        candidates.extend([f"www/{cfg.domain}/public_html", "public_html"])

    remote_probe = " ; ".join(
        f"for p in {cand}; do [ -f \"$p/wp-config.php\" ] && echo \"$p\" && exit 0; done"
        for cand in candidates
    )
    prefix = _ssh_prefix(cfg)
    target = f"{shlex.quote(cfg.src_user)}@{shlex.quote(cfg.src_host)}"
    res = vps.run(f"{prefix} {target} {shlex.quote(remote_probe)}", timeout=60)
    found = res.stdout.strip().splitlines()
    if not found:
        raise RuntimeError(
            "未能自动找到老主机上的 wp-config.php！\n"
            "请在 .env 中手动填写 SRC_WP_PATH（老主机网站根目录完整路径）后重试。"
        )
    return found[0].strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="执行服务器对服务器（S2S）高速迁移 WordPress 文件与数据库")
    parser.parse_args()

    cfg = load_config(require_source=True)
    if cfg.mode != "migrate":
        print("当前为全新建站模式（MODE=fresh），无需执行迁移脚本。")
        return 0

    site_dir = f"/opt/wp-site/{cfg.domain}"
    safe = cfg.domain.replace(".", "-")
    prefix = _ssh_prefix(cfg)
    target = f"{shlex.quote(cfg.src_user)}@{shlex.quote(cfg.src_host)}"

    print(f"=== 开始服务器对服务器（S2S）高速迁移 | {cfg.src_provider} → {cfg.vps_host} ===\n")

    with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
        # 1. 自动定位老主机 WP 路径
        print("[1/5] 正在自动探测老主机 WordPress 根目录...")
        wp_path = _detect_wp_path(vps, cfg)
        print(f"  OK  定位到老主机站点路径：{wp_path}")

        # 2. 解析老主机 wp-config.php 里的数据库信息并只读导出 SQL 压缩流到新 VPS
        print("[2/5] 正在从老主机只读导出数据库并流式传输到新 VPS（不修改老主机）...")
        dump_remote_cmd = (
            f"cd {shlex.quote(wp_path)} && "
            "php -r '"
            "$c=file_get_contents(\"wp-config.php\");"
            "preg_match(\"/DB_NAME\\x27\\s*,\\s*\\x27([^\\x27]+)/\",$c,$n);"
            "preg_match(\"/DB_USER\\x27\\s*,\\s*\\x27([^\\x27]+)/\",$c,$u);"
            "preg_match(\"/DB_PASSWORD\\x27\\s*,\\s*\\x27([^\\x27]+)/\",$c,$p);"
            "preg_match(\"/DB_HOST\\x27\\s*,\\s*\\x27([^\\x27]+)/\",$c,$h);"
            "$host=$h[1]??\"localhost\";"
            "$cmd=sprintf(\"mysqldump --single-transaction --quick --no-tablespaces -h %s -u %s -p%s %s | gzip -c\","
            "escapeshellarg($host),escapeshellarg($u[1]),escapeshellarg($p[1]),escapeshellarg($n[1]));"
            "passthru($cmd);"
            "'"
        )
        vps.run(
            f"{prefix} {target} {shlex.quote(dump_remote_cmd)} > {shlex.quote(site_dir)}/source_db.sql.gz",
            timeout=600,
            check=True,
        )
        sql_size = vps.run(f"stat -c %s {shlex.quote(site_dir)}/source_db.sql.gz").stdout.strip()
        if not sql_size.isdigit() or int(sql_size) < 1024:
            raise RuntimeError(
                f"导出的数据库文件异常偏小（{sql_size} 字节），请检查老主机是否支持 mysqldump 或 wp-config.php 格式。"
            )
        print(f"  OK  数据库已直传至新 VPS（压缩后 {int(sql_size) // 1024} KB）")

        # 3. 提取老主机数据表前缀（table_prefix）
        prefix_cmd = (
            f"cd {shlex.quote(wp_path)} && "
            "php -r '$c=file_get_contents(\"wp-config.php\"); "
            "preg_match(\"/\\$table_prefix\\s*=\\s*[\\x27\\\"]([^\\x27\\\"]+)/\",$c,$m); echo $m[1]??\"wp_\";'"
        )
        table_prefix = vps.run(f"{prefix} {target} {shlex.quote(prefix_cmd)}").stdout.strip() or "wp_"
        print(f"  OK  检测到原站数据表前缀：{table_prefix}")

        # 4. 服务器对服务器直传 wp-content（优先 rsync 断点续传，缺失时自动降级 tar 管道）
        print("[3/5] 正在服务器对服务器高速同步 wp-content（主题、插件与媒体库）...")
        has_rsync = vps.run(f"{prefix} {target} 'command -v rsync >/dev/null && echo YES || echo NO'").stdout
        if "YES" in has_rsync:
            if cfg.src_provider == "siteground":
                rsh = f"ssh -i {MIGRATION_KEY} -o BatchMode=yes -o StrictHostKeyChecking=no -p {cfg.src_port}"
                rsync_cmd = (
                    f"rsync -az --info=progress2 --exclude='cache/*' --exclude='*.log' "
                    f"-e {shlex.quote(rsh)} "
                    f"{shlex.quote(cfg.src_user)}@{shlex.quote(cfg.src_host)}:{shlex.quote(wp_path)}/wp-content/ "
                    f"{shlex.quote(site_dir)}/html/wp-content/"
                )
            else:
                rsh = f"ssh -o StrictHostKeyChecking=no -p {cfg.src_port}"
                rsync_cmd = (
                    f"SSHPASS={shlex.quote(cfg.src_pass)} sshpass -e "
                    f"rsync -az --exclude='cache/*' --exclude='*.log' "
                    f"-e {shlex.quote(rsh)} "
                    f"{shlex.quote(cfg.src_user)}@{shlex.quote(cfg.src_host)}:{shlex.quote(wp_path)}/wp-content/ "
                    f"{shlex.quote(site_dir)}/html/wp-content/"
                )
            vps.run(rsync_cmd, timeout=1800, check=True)
        else:
            tar_cmd = f"cd {shlex.quote(wp_path)} && tar --exclude='wp-content/cache/*' -czf - wp-content"
            vps.run(
                f"{prefix} {target} {shlex.quote(tar_cmd)} | tar -xzf - -C {shlex.quote(site_dir)}/html/",
                timeout=1800,
                check=True,
            )
        print("  OK  wp-content 全部同步完成")

        # 5. 导入数据库到新 VPS 容器并同步表前缀与文件权限
        print("[4/5] 正在把数据库导入新 VPS 容器并修复权限...")
        vps.run(
            f"set -a && . {shlex.quote(site_dir)}/credentials.env && set +a && "
            f"gunzip -c {shlex.quote(site_dir)}/source_db.sql.gz | docker exec -i {safe}-db sh -c 'mysql -u\"$DB_USER\" -p\"$DB_PASS\" \"$DB_NAME\"'",
            timeout=600,
            check=True,
        )
        vps.run(
            f"docker exec {safe}-web sh -c '"
            f"sed -i \"s/\\$table_prefix = .*/\\$table_prefix = \\x27{table_prefix}\\x27;/\" /var/www/html/wp-config.php && "
            f"chown -R www-data:www-data /var/www/html/wp-content'",
            timeout=180,
            check=True,
        )
        print("  OK  数据库导入成功，表前缀与目录权限已对齐")

        # 6. 刷新固定链接与清理旧缓存残留
        print("[5/5] 正在刷新 WordPress 固定链接规则...")
        vps.run(
            f"docker exec -u www-data {safe}-web wp rewrite flush --hard --path=/var/www/html || true",
            timeout=60,
        )

    print("\n✅ 服务器对服务器（S2S）迁移全部完成！老主机数据毫发无损。")
    print("下一步运行：python -X utf8 scripts/05_apply_wp_opt.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
