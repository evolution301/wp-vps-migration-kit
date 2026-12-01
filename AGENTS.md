# AGENTS.md — 通用 AI Agent 总控说明（适配 Codex / ZCode / Cursor / Antigravity 等）

本项目为「WordPress VPS 一键迁移与极速建站工具包」（VPS + 1Panel + Docker WordPress + Redis + Cloudflare + 代码级优化）。

## 触发规则
当用户输入 `/安装网站`、`/install-site`、或说“帮我安装网站 / 帮我迁移网站 / 开始建站”时：
**必须立即完整阅读并严格按 [prompts/安装网站.md](prompts/安装网站.md) 执行交互式引导与自动化脚本流水线。**

## 核心执行脚本（统一入口，禁止绕过脚本手写危险命令）
1. `python -X utf8 scripts/00_preflight.py` — 校验 Cloudflare 域名绑定、Token、新旧服务器连通性
2. `python -X utf8 scripts/01_vps_bootstrap.py` — 新 VPS 装 1Panel + Docker + OpenResty + WP + MariaDB + Redis
3. `python -X utf8 scripts/02_setup_1panel_domain.py` — 配置 CF DNS 与 1Panel 专属域名（默认 `houtai.<域名>/houtai`）
4. `python -X utf8 scripts/03_migrate_s2s.py` — Cloudways / Hostinger / SiteGround 服务器对服务器高速直传
5. `python -X utf8 scripts/05_apply_wp_opt.py` — 部署通用脱敏版 `wp-opt-mu-plugin/site-speed-core.php` 与 Redis 缓存
6. `python -X utf8 scripts/06_verify_site.py --pre-switch` — 切流量前直连新 VPS 预演验收
7. `python -X utf8 scripts/04_cf_optimize.py --switch-dns` — 配置 Cloudflare 免费加速规则、切换主域名解析与清缓存
8. `python -X utf8 scripts/06_verify_site.py` — 上线后独立二次审查验收

## 安全红线
- 严禁把 `.env` 或任何密码/Token 提交到 Git 或在日志/对话中明文重复输出。
- 迁移模式对老主机全程只读，严禁删除老主机文件。
- 未通过 `06_verify_site.py --pre-switch` 前严禁切换主域名 DNS。
