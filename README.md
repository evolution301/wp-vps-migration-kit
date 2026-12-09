<div align="center">

# WP VPS Migration Kit

**Evolution301 AI 建站基础设施 · 服务器底座（1/4）**

*一句 `/安装网站` 全自动搞定 WordPress VPS 装机、无损迁站、一机多站隔离与 5 层服务器纵深安全加固*

[![Stack](https://img.shields.io/badge/底座-Docker%20%2B%201Panel%20%2B%20Redis%20%2B%20CF-09090b?style=flat-square)](#三技术架构与核心特性)
[![PHP](https://img.shields.io/badge/PHP-8.2%2B%20OPcache%20%2B%20JIT-4f46e5?style=flat-square)](#三技术架构与核心特性)
[![Security](https://img.shields.io/badge/安全基线-5层纵深防护%20%2B%20一键自检-16a34a?style=flat-square)](#四5-层服务器纵深安全基线与一键自检)
[![Tests](https://img.shields.io/badge/回归门禁-73%20项断言全通-09090b?style=flat-square)](#五目录结构与本地验证)
[![AI Ready](https://img.shields.io/badge/适配-全系%20AI%20编程工具-0f172a?style=flat-square)](#二如何使用全系-ai-工具通用)

[2 分钟前置准备](#一2-分钟前置准备) ·
[如何使用（AI 一键接管）](#二如何使用全系-ai-工具通用) ·
[架构与核心特性](#三技术架构与核心特性) ·
[5 层安全基线与自检](#四5-层服务器纵深安全基线与一键自检) ·
[AI 建站四大金刚矩阵](#六evolution301-ai-建站四大金刚开源底座)

</div>

---

## 为什么做这套工具包？

在 AI 建站时代，很多人已经能用 AI 很快做出漂亮的 WordPress 页面，但依然卡在最脏、最容易踩坑的服务器底层：**老主机慢且贵、手工迁站怕白屏、一机多站端口撞车、WP-Cron 失灵导致缓存和队列全死、安全配置漏掉一条就被扫爆。**

`wp-vps-migration-kit` 把 20 年运维实战经验沉淀为一套 **AI 可直接执行的标准化自动化流水线**。无论你用的是 **Antigravity、Claude Code、Codex、Cursor、Windsurf、ZCode 还是 WorkBuddy**，只需打开本项目输入 `/安装网站`，AI 就会一步步引导并自动完成全部底层搭建：

1. **上线前环境体检**：自动校验 Cloudflare 授权、域名激活状态、新 VPS 资源及老主机连通性；
2. **新 VPS 自动装机**：一键编排 **1Panel + Docker（WordPress + MariaDB 11 + Redis 7 + PHP OPcache/JIT）+ Nginx/OpenResty**；
3. **1Panel 专属安全域名**：自动配置如 `https://houtai.你的域名.com/houtai` 并签发 HTTPS 证书；
4. **S2S 服务器直传 & 一机多站隔离**：支持将 **Hostinger / Cloudways / SiteGround** 老站直接“服务器对服务器”高速拉取到新 VPS（**全程对老主机只读、不删任何文件**），支持全新空白建站，也支持往已有 VPS 追加第 2、第 3 个独立站（自动分配 `8081/8082…` 空闲端口，绝不动老站与现有面板）；
5. **Cloudflare 免费极速与安全基线**：支持官方 `cf` CLI 浏览器弹链一键授权（无需手填复杂权限 Token），自动开启 SSL Full (Strict)、TLS 1.2+/1.3、Brotli、HTTP/3 并关闭破坏脚本的 Rocket Loader；
6. **代码级优化 & 5 层安全加固**：自动部署通用 `mu-plugin`、Redis 对象缓存、防 301/403 的**直连容器端口系统 WP-Cron**，以及网关/容器/宿主机多层安全基线；
7. **切流前预演 + 上线一键安全自检**：切换 DNS 前先直连新 VPS 预演验绿，上线后再自动执行全项安全与缓存验收。

---

## 一、2 分钟前置准备

### 1. 确保本机已安装 Python 3.10+
打开终端（Windows 用 PowerShell，macOS 用终端）：
```powershell
python --version
```
未安装请前往 [python.org](https://www.python.org/downloads/) 下载（Windows 安装时请勾选 **Add Python to PATH**）。

### 2. 下载项目并安装 3 个轻量依赖
```powershell
git clone https://github.com/evolution301/wp-vps-migration-kit.git
cd wp-vps-migration-kit
pip install -r requirements.txt
```

### 3. 将域名提前接入 Cloudflare
- 未接入请按 3 分钟图文指引操作：[docs/01-cloudflare-token-guide.md](docs/01-cloudflare-token-guide.md)；
- 确认域名在 Cloudflare 后台状态为 **Active（已激活）**；授权登录无需手动拼权限，运行流程时会自动弹出 Cloudflare 授权链接，在浏览器点击 **Allow** 即可。

---

## 二、如何使用（全系 AI 工具通用）

用你常用的任意 AI 编程软件（**Antigravity / Claude Code / Codex / Cursor / Windsurf / ZCode / WorkBuddy**）打开 `wp-vps-migration-kit` 文件夹：

- **支持斜杠命令的工具**：直接输入 `/安装网站` 回车；
- **任意 AI 对话工具（直接复制下方指令）**：
  > 请严格按照 `AGENTS.md` 与 `prompts/安装网站.md` 的流程，分轮收集我的服务器与域名信息，引导并帮我完成 WordPress 建站/无损迁移与安全自检。

### 已按旧版装好 VPS 的老用户如何无痛升级？
无需重装网站、不影响线上访问，在项目目录对 AI 发送：
> 请在 `wp-vps-migration-kit` 目录执行 `git pull`（保留本地 `.env`），按最新基线无痛更新网关防护规则、容器 `mod_remoteip`、`site-speed-core.php` 与 Cloudflare 安全项，最后跑一遍 `07_harden_host.py`（先只读体检）与 `06_verify_site.py --security-audit` 向我汇报结果。

---

## 三、技术架构与核心特性

| 层级 | 技术选型 | 核心设计亮点 |
|---|---|---|
| **面板运维** | **1Panel**（反代至专属 HTTPS 子域入口） | 图形化管理备份、证书与监控；避免直接裸露面板默认端口 |
| **容器运行底座** | **Docker（WordPress + MariaDB 11 + Redis 7）** | 站点与数据库物理隔离；Redis 禁用磁盘快照（`--save "" --appendonly no`）杜绝 IO 抖动；PHP 开启 OPcache + JIT |
| **直连系统 WP-Cron** | 宿主机 `/etc/cron.d/wp-cron-<域名>` + `flock` | 直连容器回环端口 `127.0.0.1:<SITE_PORT>/wp-cron.php`，绕开 80 端口 301 与 Cloudflare 403，保障定时发文、缓存预热与翻译队列 24 小时不掉线 |
| **高速无损迁站** | **SSH + `rsync` / `tar` 管道（S2S）** | 老主机直传新 VPS，不经本机中转；自动剔除老主机缓存 Drop-in 防白屏；**对老主机 100% 只读** |
| **全球边缘网络** | **Cloudflare（`cf` CLI OAuth + Token 双模式）** | 切流前自动备份 DNS 记录支持 30 秒回滚；清缓后自动回填预热首页 |
| **代码级通用优化** | 独立 `mu-plugin`（`site-speed-core.php`） | 极速 `/robots.txt` 短路由（放行主流 AI 检索爬虫支持 GEO）、安全白名单 `defer`、禁用 XML-RPC 与匿名用户枚举，检测到 `EvolutionCache` 自动避让零冲突 |

---

## 四、5 层服务器纵深安全基线与一键自检

面向开源插件生态与现代公网扫描威胁，本工具包内置开箱即用的 5 层防线：

1. **网关层（Nginx / 1Panel OpenResty）**：
   - 封锁 `/wp-content/(?:cache|uploads|upgrade)/.*\.php$`（`403`）、封锁公网 `/wp-cron.php`（`403`）、阻断 `.env/.git/.sql/.bak/xmlrpc.php`（保留 `/.well-known/`）；
   - 精准隔离 **EvolutionCache**（仅放行 `assets/` 静态打包资产且内嵌禁隐藏文件与 `.php`）与 **EvolutionTranslate**（封死编译态快照目录）；
   - C 级 `limit_req` 防爆破限流（`/wp-login.php` 与双插件 REST API）+ 防伪造 `CF-Connecting-IP` 真实 IP 信任链 + 可选 Cloudflare 源站 IP 白名单模板。
2. **容器与引擎层（Docker + Apache + PHP）**：
   - MariaDB / Redis 严禁暴露公网，WP 容器仅绑定 `127.0.0.1:<SITE_PORT>:80`；三容器启用 `no-new-privileges:true` 与 `mem_limit` / `pids_limit`；
   - 关闭 `expose_php` 与 `display_errors`；挂载 `99-apache-security.conf` 开启 `mod_remoteip` 还原真实访客 IP（防止容器网关 IP 导致插件限流误伤），并在 Apache 引擎层二次兜底禁 `uploads/cache` PHP 执行。
3. **权限隔离铁律（杜绝 `root` 污染缓存）**：
   - 全仓库脚本与宿主机维护模板强制使用 **`docker exec -u www-data`** 执行一切 `php` / `wp` 命令，彻底杜绝 `root` 创建缓存子目录导致 `www-data` 写缓存失败。
4. **宿主机安全基线（`scripts/07_harden_host.py`）**：
   - 默认只读体检，传入 `--apply` 落地：核验存在有效 SSH 公钥后才关闭密码登录（防误锁）、自动配置 Fail2ban、收紧 `.env` 与凭据为 `600`、数据库转存隔离在 `/opt/wp-backups/<域名>/`（远离 Web 根目录）、巡检并可一键修复不带 `-u www-data` 的宿主机定时任务，支持可选 `--lock-cf-origin` UFW 源站锁。
5. **上线后一键安全自检（`scripts/06_verify_site.py --security-audit`）**：
   ```powershell
   # 一键验收 uploads/*.php 403、cache/config.php 403/0B、零 root 缓存目录、零公网后端端口、WP-Cron 200 与缓存 HIT
   python -X utf8 scripts/06_verify_site.py --security-audit

   # 宿主机安全基线体检（默认只检不改；确认 SSH 公钥就绪后加 --apply 加固）
   python -X utf8 scripts/07_harden_host.py
   ```

---

## 五、目录结构与本地验证

```text
wp-vps-migration-kit/
├── README.md                              # 项目中文总览与上手说明
├── AGENTS.md / CLAUDE.md                  # 通用 AI Agent 执行总控与安全红线
├── .claude/commands/安装网站.md            # 斜杠命令 /安装网站 入口
├── .agents/skills/install-site/           # Agent Skill 入口
├── prompts/安装网站.md                     # 全平台通用的核心交互向导
├── docs/                                  # 保姆级账号指引、排错手册与 95-100 分提速秘籍
├── scripts/                               # 8 个模块化 Python 自动化部署、宿主机加固与验收脚本
├── tests/test_kit.py                      # 零网络本地回归与安全红线门禁测试（73 项断言）
└── wp-opt-mu-plugin/site-speed-core.php   # 通用脱敏版 WordPress 性能与安全优化核心
```

本地运行全套回归与安全红线验证：
```powershell
python -X utf8 tests/test_kit.py
```

---

## 六、Evolution301 AI 建站「四大金刚」开源底座

本项目是 **[Evolution301](https://github.com/evolution301)** 开源 AI 建站基础设施套件的 **第 1 块拼图**。四个开源项目从服务器、设计系统、双 100 加速到全球多语言全链路原生打通，助你用 AI 低成本打造专业级品牌独立站：

| 环节 | 开源项目 | 解决的核心问题 |
|---|---|---|
| **1. 服务器与安全底座** | **[wp-vps-migration-kit](https://github.com/evolution301/wp-vps-migration-kit)**（本仓库） | 一键 VPS 装机、无损 S2S 迁站、一机多站端口隔离、直连 WP-Cron 与 5 层服务器纵深安全基线 |
| **2. 品牌视觉与设计系统** | **[brand-vi-architect](https://github.com/evolution301/brand-vi-architect)** | 写代码前 20 分钟用 60 套交互工作台确立品牌 VI 2.0 与组件规范，并冻结为 AI 长期执行准则 |
| **3. 整页缓存与双 100 加速** | **[EvolutionCache](https://github.com/evolution301/EvolutionCache)** | 零拷贝 Brotli/Gzip 整页缓存、AVIF/WebP 队列、3 档稳妥兜底与 AI 自主排障自愈，冲击 PageSpeed 双 100 |
| **4. AI 原生语义多语言** | **[EvolutionTranslate](https://github.com/evolution301/EvolutionTranslate)** | 前台 0 SQL 编译态快照、整句 `<b1>/<a1>` 语序重排、95% Google 收录门禁，支持全系 AI Agent 零 API 费接管 |

> **隐私与安全承诺**：你的所有密码、IP 与 Token 仅保存在本机 `.env` 中（已由 `.gitignore` 严格排除）；迁站模式对老主机全程只读，随时可 30 秒回滚。
