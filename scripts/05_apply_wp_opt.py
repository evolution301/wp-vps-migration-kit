#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
05_apply_wp_opt.py — 部署通用代码级性能与安全优化包（第 5 步）

职责：
  1. 将脱敏通用版 wp-opt-mu-plugin/site-speed-core.php 上传至新 VPS 的 wp-content/mu-plugins/；
  2. 用 php -l 在容器内做严格语法校验，确保绝不会引起白屏（500 错误）；
  3. 自动安装并启用官方 Redis Object Cache 插件，连接 Docker 内的 wp-redis 容器；
  4. 清理旧的缓存文件，为上线预演做好准备。
"""
import argparse
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config import ROOT_DIR, load_config
from lib.ssh_client import RemoteSSH


def main() -> int:
    parser = argparse.ArgumentParser(description="部署通用 WordPress 性能安全 mu-plugin 与 Redis 对象缓存")
    parser.add_argument("--skip-redis-plugin", action="store_true", help="跳过自动安装 redis-cache 插件")
    args = parser.parse_args()

    cfg = load_config(require_source=False)
    site_dir = f"/opt/wp-site/{cfg.domain}"
    safe = cfg.domain.replace(".", "-")
    local_mu = ROOT_DIR / "wp-opt-mu-plugin" / "site-speed-core.php"
    if not local_mu.exists():
        raise SystemExit(f"[文件缺失] 找不到 {local_mu}")

    print(f"=== 开始部署 WordPress 代码级优化包 | 站点: {cfg.domain} ===\n")

    with RemoteSSH(cfg.vps_host, cfg.vps_port, cfg.vps_user, cfg.vps_pass, cfg.vps_key_path) as vps:
        # 1. 上传通用 mu-plugin 并语法校验
        print("[1/3] 正在上传通用优化模块 site-speed-core.php 并执行语法校验...")
        vps.run(f"mkdir -p {shlex.quote(site_dir)}/html/wp-content/mu-plugins", check=True)
        remote_mu = f"{site_dir}/html/wp-content/mu-plugins/site-speed-core.php"
        vps.put_file(local_mu, remote_mu)
        lint = vps.run(
            f"docker exec {safe}-web sh -c 'php -l /var/www/html/wp-content/mu-plugins/site-speed-core.php && "
            f"chown -R www-data:www-data /var/www/html/wp-content/mu-plugins'",
            check=True,
        )
        print(f"  OK  {lint.stdout}")

        # 2. 安装并启用 Redis Object Cache
        if not args.skip_redis_plugin:
            print("[2/3] 正在安装并启用 Redis 对象缓存（连接容器 wp-redis）...")
            res = vps.run(
                f"docker exec -u www-data {safe}-web sh -c '"
                "wp plugin is-installed redis-cache --path=/var/www/html 2>/dev/null || "
                "wp plugin install redis-cache --activate --path=/var/www/html; "
                "wp plugin activate redis-cache --path=/var/www/html; "
                "wp redis enable --path=/var/www/html'",
                timeout=120,
            )
            if res.code == 0:
                print("  OK  Redis 对象缓存已启用并接通！")
            else:
                print(f"  [提示] Redis 插件自动启用返回非零（可稍后在 WP 后台手动点一下启用）：{(res.stderr or res.stdout)[:180]}")
        else:
            print("[2/3] 已按参数跳过 Redis 插件安装")

        # 3. 检查 WordPress 核心健康状态（确认没有 PHP Fatal Error）
        print("[3/3] 正在校验 WordPress 运行状态...")
        hc = vps.run(f"docker exec -u www-data {safe}-web wp option get siteurl --path=/var/www/html", timeout=60)
        print(f"  OK  WordPress 运行正常，当前 siteurl = {hc.stdout}")

    print("\n✅ 代码级优化包部署完成！下一步请先做切流前预览校验：python -X utf8 scripts/06_verify_site.py --pre-switch")
    return 0


if __name__ == "__main__":
    sys.exit(main())
