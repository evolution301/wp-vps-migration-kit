---
name: install-site
description: 一键引导不懂代码的学员完成 WordPress 网站从 Hostinger / Cloudways / SiteGround 到新 VPS 的服务器对服务器迁移、在空白 VPS 全新建站，或往已有 VPS 再加第 2/3 个独立站点（自动分配空闲端口，绝不动老站与 1Panel）。当用户输入 /安装网站 或要求安装/迁移/加站时触发。
---

# Install Site Skill（`/安装网站`）

触发本技能后，**必须立即阅读 `prompts/安装网站.md`** 并按其定义的分轮提问、`.env` 写入与 `scripts/00_preflight.py` ~ `scripts/06_verify_site.py` 流水线执行。

执行过程中参考：
- Cloudflare 绑域名与 Token 教程：`docs/01-cloudflare-token-guide.md`
- 三大主机（Hostinger / Cloudways / SiteGround）找账号指引：`docs/02-source-host-guides.md`
- 报错排障手册：`docs/03-troubleshooting.md`
