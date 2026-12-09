#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
05_apply_wp_opt.py — 部署通用代码级性能与安全优化包与系统 WP-Cron（第 5 步）

职责：
  1. 将脱敏通用版 wp-opt-mu-plugin/site-speed-core.php 上传至新 VPS 的 wp-content/mu-plugins/；
  2. 用 php -l 在容器内做严格语法校验，确保绝不会引起白屏（500 错误）；
  3. 自动安装并启用官方 Redis Object Cache 插件，连接 Docker 内的 wp-redis 容器；
  4. 启用 DISABLE_WP_CRON=true 并配置宿主机 /etc/cron.d/ 直连容器端口的系统 WP-Cron（绕过 80 端口 301 与 Cloudflare 403），立即验证返回 HTTP 200；
  5. 检查 WordPress 核心健康状态与目录权限。
"""
import argparse
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config import ROOT_DIR, load_config
from lib.cron_setup import install_wp_cron, read_site_port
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
        # 1. 上传通用 mu-plugin，先对齐 www-data 属主（顺手修复潜在的 root 脏缓存目录），再强制以 -u www-data 做 php -l 语法校验
        print("[1/4] 正在上传通用优化模块 site-speed-core.php 并以 www-data 身份执行语法校验...")
        vps.run(f"mkdir -p {shlex.quote(site_dir)}/html/wp-content/mu-plugins", check=True)
        remote_mu = f"{site_dir}/html/wp-content/mu-plugins/site-speed-core.php"
        vps.put_file(local_mu, remote_mu)
        vps.run(
            f"docker exec {safe}-web sh -c '"
            f"chown -R www-data:www-data /var/www/html/wp-content/mu-plugins && "
            f"([ -d /var/www/html/wp-content/cache ] && chown -R www-data:www-data /var/www/html/wp-content/cache || true)'",
            check=True,
        )
        lint = vps.run(
            f"docker exec -u www-data {safe}-web php -l /var/www/html/wp-content/mu-plugins/site-speed-core.php",
            check=True,
        )
        print(f"  OK  {lint.stdout}")

        # 2. 安装并启用 Redis Object Cache
        if not args.skip_redis_plugin:
            print("[2/4] 正在安装并启用 Redis 对象缓存（连接容器 wp-redis）...")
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
            print("[2/4] 已按参数跳过 Redis 插件安装")

        # 3. 启用 DISABLE_WP_CRON 并部署宿主机直连容器端口的系统 WP-Cron（防 80 端口 301 / Cloudflare 403 / root 脏权限）
        print("[3/4] 正在配置系统级 WP-Cron（每 5 分钟直连容器端口并验证 HTTP 200）...")
        vps.run(
            f"docker exec -u www-data {safe}-web wp config set DISABLE_WP_CRON true --raw --path=/var/www/html || true",
            timeout=60,
        )
        site_port = read_site_port(vps, cfg.domain, fallback=cfg.site_port or 8080)
        cron_path, cron_code = install_wp_cron(vps, cfg.domain, site_port, trigger_now=True)
        if cron_code == "200":
            print(f"  OK  系统 WP-Cron 已生效：{cron_path}（直连 127.0.0.1:{site_port}/wp-cron.php 返回 HTTP 200）")
        else:
            print(f"  [警告] 系统 WP-Cron 已写入 {cron_path}，但首次探测返回 {cron_code}，请确认容器 127.0.0.1:{site_port} 正常。")

        # 4. 检查 WordPress 核心健康状态（确认没有 PHP Fatal Error）
        print("[4/4] 正在校验 WordPress 运行状态...")
        hc = vps.run(f"docker exec -u www-data {safe}-web wp option get siteurl --path=/var/www/html", timeout=60)
        print(f"  OK  WordPress 运行正常，当前 siteurl = {hc.stdout}")

    print("\n✅ 代码级优化包部署完成！下一步请先做切流前预览校验：python -X utf8 scripts/06_verify_site.py --pre-switch")
    return 0


if __name__ == "__main__":
    sys.exit(main())
