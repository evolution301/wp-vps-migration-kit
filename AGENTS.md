# AGENTS.md — 通用 AI Agent 总控说明（适配 Codex / ZCode / Cursor / Antigravity 等）

本项目为「WordPress VPS 一键迁移与极速建站工具包」（VPS + 1Panel + Docker WordPress + Redis + Cloudflare + 代码级优化）。

## 触发规则
当用户输入 `/安装网站`、`/install-site`、或说“帮我安装网站 / 帮我迁移网站 / 开始建站”时：
**必须立即完整阅读并严格按 [prompts/安装网站.md](prompts/安装网站.md) 执行交互式引导与自动化脚本流水线。**

## 核心执行脚本（统一入口，禁止绕过脚本手写危险命令）
1. `python -X utf8 scripts/00_preflight.py` — 校验 Cloudflare 域名绑定、Token、新旧服务器连通性
2. `python -X utf8 scripts/01_vps_bootstrap.py` — 新 VPS 装 1Panel + Docker + Nginx/OpenResty + WP + MariaDB + Redis（含 `no-new-privileges`、资源限额、Apache `mod_remoteip` 与容器内安全防线）
3. `python -X utf8 scripts/02_setup_1panel_domain.py` — 配置 CF DNS、1Panel 专属域名、高防 Nginx/OpenResty 模板（`uploads/cache` 禁 PHP、双插件目录隔离、`limit_req` 限流、CF 真实 IP 信任链与可选源站白名单）
4. `python -X utf8 scripts/03_migrate_s2s.py` — Cloudways / Hostinger / SiteGround 服务器对服务器高速直传（数据库转存隔离在 `/opt/wp-backups/` 且权限 `600`）
5. `python -X utf8 scripts/05_apply_wp_opt.py` — 部署通用脱敏版 `wp-opt-mu-plugin/site-speed-core.php`、Redis 缓存与直连容器端口系统 WP-Cron
6. `python -X utf8 scripts/06_verify_site.py --pre-switch` — 切流量前直连新 VPS 预演验收（含缓存属主与后端端口安全校验）
7. `python -X utf8 scripts/04_cf_optimize.py --switch-dns` — 配置 Cloudflare 免费加速与安全基线（TLS 1.2+/1.3、关 Rocket Loader）、切换主域名解析与清缓存预热
8. `python -X utf8 scripts/06_verify_site.py`（或 `--security-audit`）— 上线后独立二次审查 + 一键安全自检（`uploads/*.php` 403、`cache/config.php` 403/0B、零 root 缓存目录、零公网后端端口、WP-Cron 200、缓存 HIT）
9. `python -X utf8 scripts/07_harden_host.py`（只读体检；加 `--apply` 落地）— 宿主机安全基线（SSH 仅密钥防误锁、Fail2ban、凭据 600、备份隔离、宿主机 Cron root `docker exec` 巡检修复与可选 UFW Cloudflare 源站锁）

## 安全红线
- 严禁把 `.env` 或任何密码/Token 提交到 Git 或在日志/对话中明文重复输出。
- 迁移模式对老主机全程只读，严禁删除老主机文件。
- 未通过 `06_verify_site.py --pre-switch` 前严禁切换主域名 DNS。
- **容器权限铁律**：所有进入 `*-web` WordPress 容器执行 `php` 或 `wp` 的命令（含宿主机定时维护/预热任务）**必须显式加 `-u www-data`**（`docker exec -u www-data <container> ...`），严禁以 `root` 触发缓存写入导致 `wp-content/cache/feathercache/{d,m,index}` 属主变成 `root:root` 而破坏 `www-data` 写缓存。
- **端口与备份隔离**：MariaDB（3306）、Redis（6379）严禁暴露公网，WP 容器仅绑定 `127.0.0.1:<SITE_PORT>:80`；所有数据库转存与备份一律放在 `/opt/wp-backups/<域名>/`（700/600），严禁落在 Web 根目录 `html/` 内。
