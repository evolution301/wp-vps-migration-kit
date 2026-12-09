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
  - 通过 base64 投递标准 PHP 解析器读取老主机 wp-config.php（兼容单/双引号、host:port 与 Unix socket），
    流式 mysqldump 压缩直传至新 VPS；
  - 用 rsync / tar 管道把 wp-content 直接同步到新 VPS；
  - 自动导入新 VPS 的 MariaDB 容器、同步表前缀并修复文件属主为 www-data。
"""
import argparse
import base64
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config import load_config
from lib.ssh_client import RemoteSSH

MIGRATION_KEY = "/root/.ssh/wp_migrate_ed25519"

# 兼容单/双引号、host:port 与 Unix socket 的通用只读数据库导出脚本（通过 base64 传给远端 php，零引号转义风险）
REMOTE_DUMP_PHP = r"""<?php
$c = file_get_contents('wp-config.php');
if ($c === false) { fwrite(STDERR, "cannot read wp-config.php\n"); exit(1); }
$get = function($key) use ($c) {
    if (preg_match('/define\s*\(\s*[\'"]' . preg_quote($key, '/') . '[\'"]\s*,\s*[\'"]([^\'"]*)[\'"]\s*\)/i', $c, $m)) {
        return $m[1];
    }
    return '';
};
$db_name = $get('DB_NAME');
$db_user = $get('DB_USER');
$db_pass = $get('DB_PASSWORD');
$db_host = $get('DB_HOST') ?: 'localhost';
if (!$db_name || !$db_user) { fwrite(STDERR, "missing DB_NAME or DB_USER in wp-config.php\n"); exit(1); }

$conn = '';
if (strpos($db_host, ':') !== false) {
    list($h, $p) = explode(':', $db_host, 2);
    if ($p !== '' && $p[0] === '/') {
        $conn = '-S ' . escapeshellarg($p);
    } elseif (ctype_digit($p)) {
        $conn = '-h ' . escapeshellarg($h ?: '127.0.0.1') . ' -P ' . escapeshellarg($p);
    } else {
        $conn = '-h ' . escapeshellarg($db_host);
    }
} else {
    $conn = '-h ' . escapeshellarg($db_host);
}

$cmd = sprintf(
    'mysqldump --single-transaction --quick --no-tablespaces %s -u %s -p%s %s | gzip -c',
    $conn,
    escapeshellarg($db_user),
    escapeshellarg($db_pass),
    escapeshellarg($db_name)
);
if (getenv('DRY_PRINT_CMD') === '1') {
    echo $cmd . "\n";
    exit(0);
}
passthru($cmd, $ret);
exit($ret);
"""

REMOTE_PREFIX_PHP = r"""<?php
$c = file_get_contents('wp-config.php');
if ($c !== false && preg_match('/\$table_prefix\s*=\s*[\'"]([^\'"]+)[\'"]/', $c, $m)) {
    echo $m[1];
} else {
    echo 'wp_';
}
"""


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
        f'for p in {cand}; do [ -f "$p/wp-config.php" ] && echo "$p" && exit 0; done'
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
    backup_dir = f"/opt/wp-backups/{cfg.domain}"
    dump_file = f"{backup_dir}/source_db.sql.gz"
    safe = cfg.domain.replace(".", "-")
    prefix = _ssh_prefix(cfg)
    target = f"{shlex.quote(cfg.src_user)}@{shlex.quote(cfg.src_host)}"

    print(f"=== 开始服务器对服务器（S2S）高速迁移 | {cfg.src_provider} → {cfg.vps_host} ===\n")

    with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
        # 1. 自动定位老主机 WP 路径
        print("[1/5] 正在自动探测老主机 WordPress 根目录...")
        wp_path = _detect_wp_path(vps, cfg)
        print(f"  OK  定位到老主机站点路径：{wp_path}")

        # 2. 解析老主机 wp-config.php 里的数据库信息并只读导出 SQL 压缩流到新 VPS（存入远离 Web 根目录的 /opt/wp-backups/ 且锁 600）
        print("[2/5] 正在从老主机只读导出数据库并流式传输到新 VPS 隔离备份目录（不修改老主机）...")
        dump_b64 = base64.b64encode(REMOTE_DUMP_PHP.encode("utf-8")).decode("ascii")
        dump_remote_cmd = f"cd {shlex.quote(wp_path)} && echo {dump_b64} | base64 -d | php"
        vps.run(
            f"mkdir -p {shlex.quote(backup_dir)} && chmod 700 {shlex.quote(backup_dir)} && "
            f"{prefix} {target} {shlex.quote(dump_remote_cmd)} > {shlex.quote(dump_file)} && "
            f"chmod 600 {shlex.quote(dump_file)}",
            timeout=600,
            check=True,
        )
        sql_size = vps.run(f"stat -c %s {shlex.quote(dump_file)}").stdout.strip()
        if not sql_size.isdigit() or int(sql_size) < 1024:
            raise RuntimeError(
                f"导出的数据库文件异常偏小（{sql_size} 字节），请检查老主机是否支持 mysqldump 或 wp-config.php 格式。"
            )
        print(f"  OK  数据库已直传至隔离备份目录 {dump_file}（压缩后 {int(sql_size) // 1024} KB，权限 600）")

        # 3. 提取老主机数据表前缀（table_prefix）
        prefix_b64 = base64.b64encode(REMOTE_PREFIX_PHP.encode("utf-8")).decode("ascii")
        prefix_cmd = f"cd {shlex.quote(wp_path)} && echo {prefix_b64} | base64 -d | php"
        table_prefix = vps.run(f"{prefix} {target} {shlex.quote(prefix_cmd)}").stdout.strip() or "wp_"
        print(f"  OK  检测到原站数据表前缀：{table_prefix}")

        # 4. 服务器对服务器直传 wp-content（优先 rsync 断点续传，缺失时自动降级 tar 管道）
        #    排除旧主机缓存与 drop-in（advanced-cache.php / object-cache.php），防止 Breeze/SG/LiteSpeed 残留导致新容器 500 白屏
        print("[3/5] 正在服务器对服务器高速同步 wp-content（主题、插件与媒体库，自动剔除老主机缓存残留）...")
        has_rsync = vps.run(f"{prefix} {target} 'command -v rsync >/dev/null && echo YES || echo NO'").stdout
        if "YES" in has_rsync:
            if cfg.src_provider == "siteground":
                rsh = f"ssh -i {MIGRATION_KEY} -o BatchMode=yes -o StrictHostKeyChecking=no -p {cfg.src_port}"
                rsync_cmd = (
                    f"rsync -az --exclude='cache/*' --exclude='*.log' "
                    f"--exclude='advanced-cache.php' --exclude='object-cache.php' "
                    f"-e {shlex.quote(rsh)} "
                    f"{shlex.quote(cfg.src_user)}@{shlex.quote(cfg.src_host)}:{shlex.quote(wp_path)}/wp-content/ "
                    f"{shlex.quote(site_dir)}/html/wp-content/"
                )
            else:
                rsh = f"ssh -o StrictHostKeyChecking=no -p {cfg.src_port}"
                rsync_cmd = (
                    f"SSHPASS={shlex.quote(cfg.src_pass)} sshpass -e "
                    f"rsync -az --exclude='cache/*' --exclude='*.log' "
                    f"--exclude='advanced-cache.php' --exclude='object-cache.php' "
                    f"-e {shlex.quote(rsh)} "
                    f"{shlex.quote(cfg.src_user)}@{shlex.quote(cfg.src_host)}:{shlex.quote(wp_path)}/wp-content/ "
                    f"{shlex.quote(site_dir)}/html/wp-content/"
                )
            vps.run(rsync_cmd, timeout=1800, check=True)
        else:
            tar_cmd = (
                f"cd {shlex.quote(wp_path)} && "
                "tar --exclude='wp-content/cache/*' --exclude='wp-content/advanced-cache.php' "
                "--exclude='wp-content/object-cache.php' -czf - wp-content"
            )
            vps.run(
                f"{prefix} {target} {shlex.quote(tar_cmd)} | tar -xzf - -C {shlex.quote(site_dir)}/html/",
                timeout=1800,
                check=True,
            )
        print("  OK  wp-content 全部同步完成")

        # 5. 导入数据库到新 VPS 容器并同步表前缀与文件权限（严格拆开 chown 与 -u www-data 的 wp-cli 调用）
        print("[4/5] 正在把数据库导入新 VPS 容器并修复权限...")
        vps.run(
            f"gunzip -c {shlex.quote(dump_file)} | "
            f"docker exec -i {safe}-db sh -c "
            f"'BIN=$(command -v mariadb || command -v mysql); \"$BIN\" -u\"$MARIADB_USER\" -p\"$MARIADB_PASSWORD\" \"$MARIADB_DATABASE\"'",
            timeout=600,
            check=True,
        )
        # 安全校验表前缀只含字母/数字/下划线，避免注入；先修属主，再严格以 -u www-data 调 wp-cli
        safe_prefix = "".join(ch for ch in table_prefix if ch.isalnum() or ch == "_") or "wp_"
        vps.run(
            f"docker exec {safe}-web chown -R www-data:www-data /var/www/html/wp-content && "
            f"docker exec -u www-data {safe}-web wp config set table_prefix {safe_prefix} --type=variable --path=/var/www/html",
            timeout=180,
            check=True,
        )
        actual_prefix = vps.run(
            f"docker exec -u www-data {safe}-web wp config get table_prefix --path=/var/www/html",
            timeout=60,
        ).stdout.strip()
        print(f"  OK  数据库导入成功，表前缀已校验为：{actual_prefix or safe_prefix}，目录权限已对齐")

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
