# WP VPS 一键迁站与极速建站 AI 工具包（VPS + 1Panel + Docker WP + Cloudflare）

这是一套**专门给不懂代码的站长/学员打造的 AI 自动化建站与迁站工具包**。  
无论你用的是 **ZCode、Codex、WorkBuddy、Claude Code、Cursor 还是 Antigravity**，只要打开本项目并输入：

```text
/安装网站
```

AI 就会像一位 20 年经验的运维老师，一步一步问你需要的账号信息，然后自动帮你完成：
1. **环境检查**：确认域名已经绑进 Cloudflare、新旧服务器网络畅通；
2. **新 VPS 自动装机**：安装 1Panel + Docker + OpenResty + MariaDB + Redis + WordPress；
3. **1Panel 专属安全域名**：默认配好 `https://houtai.你的域名.com/houtai`（前缀与路径均可自定义）并自动上 HTTPS 证书；
4. **服务器对服务器（S2S）高速直传 & 一机多站加站**：直接把 **Hostinger / Cloudways / SiteGround** 上的旧网站文件和数据库拉到新 VPS（不经过你本地电脑，速度极快，且**只读不删老主机**，零风险）；支持**全新安装空白 WordPress**；更支持**往已有 VPS 再加第 2、第 3 个网站**（自动分配 `8081/8082…` 独立端口、独立容器与独立 Nginx，绝不动原有 1Panel 和老网站）；
5. **Cloudflare 免费极速配置**：自动开启 SSL Full (Strict)、HTTPS 强制跳转、Brotli 压缩与免费缓存规则；
6. **代码级性能与安全优化**：通过独立 `mu-plugin` 自动挂载 Redis 对象缓存、LCP 首图加速、安全白名单 JS defer、表单插件按页按需加载，**不改动你的原有主题代码**；
7. **上线前预览 & 上线后自动体检**：先在不切流量的情况下验证新服务器完全正常，再切换 DNS，切完自动跑一轮全检报告。

---

## 一、开始前只需要准备 2 分钟（复制粘贴即可）

### 1. 确保电脑装了 Python 3.10+
打开终端（Windows 用 PowerShell，Mac 用终端），输入：
```powershell
python --version
```
如果提示找不到命令，请先去 [python.org](https://www.python.org/downloads/) 下载安装（安装时务必勾选 **Add Python to PATH**）。

### 2. 下载本项目并安装 3 个轻量依赖
```powershell
git clone https://github.com/evolution301/wp-vps-migration-kit.git
cd wp-vps-migration-kit
pip install -r requirements.txt
```

### 3. 提前把你的域名接入 Cloudflare
- 还没接入的话，请先看 3 分钟步骤：[docs/01-cloudflare-token-guide.md](docs/01-cloudflare-token-guide.md)。
- 确认 Cloudflare 后台里你的域名状态显示为 **Active（已激活）**；授权登录时**不用手动复制 Token**，运行 `/安装网站` 会直接弹出 Cloudflare 链接，浏览器点一下 **Allow** 就搞定！

---

## 二、如何使用（兼容所有主流 AI 软件）

用你手头的任意 AI 编程软件（**ZCode / Codex / WorkBuddy / Claude Code / Cursor / Antigravity**）打开 `wp-vps-migration-kit` 文件夹：

- **支持斜杠命令的软件**：直接输入 `/安装网站` 回车；
- **不支持斜杠命令的软件**：直接发送一句话：“**请严格按照 prompts/安装网站.md 的流程，引导我安装和迁移网站**”。

AI 会立刻开始向你提问，你只需要照着提示把信息发给它即可，全程无需手写任何服务器命令！

---

## 三、技术栈与为什么这样选（大白话解释）

| 组件 | 选型 | 为什么这么选？ |
|---|---|---|
| **面板管理** | **1Panel**（反代到 `houtai.域名.com/houtai`） | 像给服务器装了“图形化手机桌面”，以后备份、看监控、续证书点鼠标就行。 |
| **网站运行环境** | **Docker（WordPress + MariaDB + Redis）** | 像“集装箱”把网站和数据库隔离开，干净稳定、不把服务器弄乱，重装和迁移只要几分钟。 |
| **全球加速与防护** | **Cloudflare（官方 `cf` CLI 浏览器弹链一键授权）** | 弹一个链接在浏览器点一下 Allow 就拿到权限，不用折腾各家软件不统一的 MCP，也不用手动勾权限复制 Token（同时兼容 API Token 备选）。 |
| **服务器对服务器直传** | **SSH + rsync / tar 管道** | 老主机直接把文件传给新 VPS，就像快递从仓库直发新仓库，不用绕回你家里再寄出。 |
| **代码级提速** | **独立 `mu-plugin`（`site-speed-core.php`）** | 像“外挂涡轮增压器”，随时可开关、不破坏你买的任何商业主题或插件。 |
| **整页缓存与前端双 100（官方搭档）** | **[EvolutionCache](https://github.com/evolution301/EvolutionCache)** | 本团队专为这套 VPS 架构打造的开源整页缓存与前端双 100 加速插件（零许可证、零遥测、支持 GitHub 自动更新）；与本项目自动配好的 Redis + OPcache + 直连容器 WP-Cron + Nginx `feathercache/` 目录隔离深度协同，且 `site-speed-core.php` 已内置自动避让、零冲突！ |
| **AI 多语言语义翻译（官方搭档）** | **[EvolutionTranslate](https://github.com/evolution301/EvolutionTranslate)** | 开源 WordPress 多语言语义翻译与自动化巡检插件；本项目已在 Nginx / Apache 双层默认锁死 `wp-content/cache/evolution-translate/` 编译快照直访，并对 `/wp-json/evolutiontranslate/v1/` 配置 C 级限流与真实 IP 信任链。 |
| **5 层纵深安全基线** | **Nginx/OpenResty + Docker/Apache + 宿主机基线 + 一键自检** | 全面封锁 `uploads/cache/*.php`、`.env/.git/.sql/.bak/xmlrpc.php`/公网 `wp-cron.php`；强制 `docker exec -u www-data` 杜绝 `root:root` 缓存写炸；Docker `no-new-privileges` + 内存/进程限额 + `mod_remoteip` 真实 IP 还原；内置 `07_harden_host.py`（SSH 仅密钥/Fail2ban/600 权限/UFW CF 源站锁）与 `06_verify_site.py --security-audit` 一键安全自检。 |

---

## 推荐黄金搭档：装完网站后一键配齐双 100 缓存插件

本工具包帮你把**服务器底层底座**（Docker WordPress + MariaDB + Redis + OPcache + 防 301/403 的直连系统 WP-Cron + Cloudflare）一步拉满；上线后推荐直接在 WordPress 后台安装我们配套开源的整页缓存与前端加速引擎：

👉 **[EvolutionCache（GitHub 官方仓库）](https://github.com/evolution301/EvolutionCache)**

- **开箱冲刺 PageSpeed 手机/桌面双 95–100 分**：纯体 Brotli/Gzip 静态直出、SWR 后台静默更新、自动 Critical CSS、首次点击即开的 JS 延迟引擎、异步多断点 AVIF/WebP 转码队列、LCP 首图与 CLS 零抖动保护；
- **全生态兼容 & AI 可接管**：原生兼容 Elementor / Hello Elementor、Gutenberg、WooCommerce、TranslatePress / WPML / Polylang 多语种，并支持 REST API / WP-CLI 与 WordPress 原生一键自动更新；
- **与本项目无缝协同**：本项目已为你自动配好直连容器端口的系统 WP-Cron（保障 EvolutionCache 自动预热与 AVIF/WebP 队列全天候运行），`site-speed-core.php` 检测到 EvolutionCache 启用后会自动让出 JS 与缓存头控制权，**无需额外设置、零冲突**。

---

## 四、目录结构一览

```text
wp-vps-migration-kit/
├── README.md                          # 你正在看的使用说明书
├── AGENTS.md / CLAUDE.md              # 给 Codex / WorkBuddy / Claude Code 的执行总控
├── .claude/commands/安装网站.md        # 斜杠命令 /安装网站 入口
├── .agents/skills/install-site/       # ZCode / Antigravity Agent Skill 入口
├── prompts/安装网站.md                 # 全平台通用的核心交互向导
├── docs/                              # 保姆级找账号/拿授权/排错 + 95分极速优化实战秘籍
│   ├── 01-cloudflare-token-guide.md   # Cloudflare 绑域名 + 浏览器弹链一键授权
│   ├── 02-source-host-guides.md       # Cloudways / Hostinger / SiteGround 找账号指引
│   ├── 03-troubleshooting.md          # 常见报错 1 分钟急救表
│   └── 04-speed-optimization-playbook.md # 95-100分提速心法（Redis/OPcache/robots/WebP/防踩坑）
├── scripts/                           # 8 个模块化 Python 自动化执行、宿主机加固与安全自检脚本
├── tests/                             # 零网络本地回归与安全红线门禁测试（python -X utf8 tests/test_kit.py）
└── wp-opt-mu-plugin/                  # 通用脱敏版 WordPress 性能与安全优化核心
```

---

## 五、安全承诺与上线一键自检

- 你的所有密码、IP、Cloudflare Token **只保存在你本地电脑的 `.env` 文件中**（已被 `.gitignore` 严格排除，宿主机凭据与数据库备份隔离在 `/opt/wp-backups/<域名>/` 且锁定 `600`/`700` 权限）。
- 迁移模式对 **Hostinger / Cloudways / SiteGround 老主机全程只读**，绝不删除老主机任何文件，切流前可预览验证，不满意随时 10 秒切回老主机。
- 上线后可随时运行两道安全命令自查：
  ```powershell
  # 一键安全自检（验 uploads/*.php 403、cache/config.php 403/0B、零 root 缓存目录、零公网 DB/Redis 端口、WP-Cron 200 与缓存 HIT）
  python -X utf8 scripts/06_verify_site.py --security-audit

  # 宿主机安全基线体检（默认只检不改；确认 SSH 公钥就绪后加 --apply 启用 SSH 仅密钥 + Fail2ban + 凭据 600；加 --fix-root-cron 自动修复危险 root cron）
  python -X utf8 scripts/07_harden_host.py
  ```
