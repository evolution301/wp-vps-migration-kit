# CLAUDE.md — Claude Code / WorkBuddy 入口说明

请优先阅读并严格遵循根目录的 [AGENTS.md](AGENTS.md) 与 [prompts/安装网站.md](prompts/安装网站.md)。

当用户输入 `/安装网站` 或请求安装/迁移 WordPress 网站时：
1. 用通俗易懂的中文分轮收集信息并写入本地 `.env`；
2. 按 `scripts/00_preflight.py` → `01` → `02` → `03`（迁移模式）→ `05` → `06 --pre-switch` → `04 --switch-dns` → `06` 顺序执行；
3. 严禁修改老主机数据，严禁跳过上线前预览与上线后二次复查。
