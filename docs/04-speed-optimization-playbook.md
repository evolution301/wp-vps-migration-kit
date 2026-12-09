# WordPress 95–100 分极限提速与防踩坑实战秘籍

这份手册总结了我们把外贸/品牌独立站从“慢吞吞 50 分”一路打磨到 **手机端 PageSpeed 95–100 分** 的全部实战经验。
所有底层服务器与核心 PHP 优化已经自动写进本仓库脚本里，下面把**原理 + 避坑红线**用大白话全部讲透，方便你后续自己改版页面时也能一直保持飞快！

---

## 一、VPS 底层 3 件套（为什么同样 2 核 4G 服务器，别人快 3 倍？）

本工具包的 `scripts/01_vps_bootstrap.py` 已经自动帮你配好以下 3 项：

1. **Redis 纯内存对象缓存（不写硬盘！）**
   - **原理**：WordPress 每打开一页都要问数据库几十上百次。装上 Redis 就像在厨师手边放了个“常用调料盒”，高频查询直接从内存毫秒级返回。
   - **关键参数**：`--maxmemory 256mb --maxmemory-policy allkeys-lru --save "" --appendonly no`。
   - **避坑**：千万不要在缓存用途的 Redis 里开磁盘快照（RDB/AOF），否则刷盘瞬间会把便宜 VPS 的硬盘 IO 卡死！
2. **PHP 8.2 OPcache + JIT（让动态页面速度直接砍半）**
   - **原理**：PHP 默认每次访问都要重新把代码翻译成机器码；开启 OPcache + JIT（`99-opcache-speed.ini`）相当于把翻译好的结果长期背在脑子里，省掉 50% 以上 CPU 消耗。
   - **关键参数**：`opcache.memory_consumption=192`、`opcache.max_accelerated_files=20000`、`opcache.jit=1255`、`realpath_cache_size=4096K`。
3. **MariaDB 缓冲池调优（`99-mariadb-speed.cnf`）**
   - **关键参数**：`innodb_buffer_pool_size=256M`（按你 VPS 内存大小可适当调到总内存的 25%–30%）、`innodb_flush_log_at_trx_commit=2`（大幅减少每次写表的磁盘阻塞）。
4. **整页缓存与前端双 100 黄金搭档：[EvolutionCache](https://github.com/evolution301/EvolutionCache)**
   - 本工具包配好 Redis + OPcache + 直连容器 WP-Cron 底座后，强烈建议直接在 WordPress 后台安装我们配套开源的 **[EvolutionCache](https://github.com/evolution301/EvolutionCache)**（从其 Releases 下载 `evolutioncache.zip` 上传激活即可，支持后续 GitHub 自动更新）：
   - 下方列出的多尺寸 AVIF/WebP、LCP 首图 `preload`、YouTube/Vimeo Facade 封面壳、自动 Critical CSS、安全 JS 懒执行与自驱缓存预热均已内建在 EvolutionCache 中，且 `site-speed-core.php` 会自动与其协同避让，省去手工折腾！

---

## 二、`robots.txt` 与 2026 AI 搜索（GEO）放行写法

很多老站速度慢，其实是被垃圾爬虫疯狂扫 `/?s=...`、`/?add-to-cart=`、`xmlrpc.php` 把 PHP 进程打满导致的。
本仓库 `wp-opt-mu-plugin/site-speed-core.php` 已内置**极速短路由 `/robots.txt`**（不加载主题，5 毫秒直接返回）：

```text
User-agent: *
Allow: /
Disallow: /wp-admin/
Allow: /wp-admin/admin-ajax.php
Disallow: /wp-login.php
Disallow: /?s=
Disallow: /search/
Disallow: /*?replytocom=
Disallow: /*?add-to-cart=
Disallow: /*?orderby=

# 明确放行主流 AI 搜索检索爬虫（让 ChatGPT / Perplexity / Claude 能引用你的内容）
User-agent: OAI-SearchBot
Allow: /

User-agent: PerplexityBot
Allow: /

User-agent: Claude-SearchBot
Allow: /

Sitemap: https://你的域名/sitemap_index.xml
```

同时，Nginx 层（`02_setup_1panel_domain.py`）直接把 `xmlrpc.php`、`.env`、`readme.html` 等漏洞扫描请求返回 `444`（直接断连），连 PHP 门都进不去！

---

## 三、前端页面冲上 95–100 分的 5 个核心动作

| 优化项 | 怎么干（大白话） | 效果 |
|---|---|---|
| **1. 图片全换多尺寸 WebP** | 不要把 3MB 的原图直接塞网页！每张图生成 `480w / 768w / 1200w` 多个 WebP 尺寸并用 `srcset` + `sizes`，且必须写死 `width` 和 `height` 属性。 | 手机端只下 30KB 小图，彻底消灭画面上下跳动（CLS = 0）。 |
| **2. 首屏主图特殊优待（LCP）** | 首屏第一张大图**严禁加 `loading="lazy"`**，必须加上 `fetchpriority="high"`，并在 `<head>` 用 `<link rel="preload" as="image">` 提前预加载。 | 手机端最大内容绘制（LCP）直接从 4 秒压进 1.5 秒内。 |
| **3. 字体本地化（WOFF2）** | 不要远程外链 Google Fonts（海外链路抖动 + 阻塞渲染）。把字体下载成 `.woff2` 放自己服务器，加上 `font-display: swap;`。 | 首屏文字瞬间出来，不再“白屏等字体”。 |
| **4. 视频封面壳（Facade 模式）** | 页面里嵌入 YouTube/Vimeo 视频时，不要直接塞 `<iframe>`（一进来就偷跑 1MB+ JS）。先放一张轻量 WebP 封面图 + 播放按钮，**用户真正点击后再动态插入 `<iframe>`**！ | 直接省掉 1MB+ 第三方脚本，跑分暴涨 20–30 分。 |
| **5. 按页条件加载插件** | Contact Form 7、轮播插件只在真正用到它们的页面加载；非核心 JS 用安全白名单 `defer`（`site-speed-core.php` 已内置）。 | 首页和文章页零冗余加载。 |

---

## 四、5 条用真金白银换来的“防踩坑红线”（千万别踩！）

1. **JS `defer` 严禁一刀切**：
   - 千万不要给 `jquery`、`wp-hooks`、`wp-i18n`、`woocommerce`、`elementor` 加 `defer`，否则会出现 `wp is not defined`、表单点提交没反应、购物车报错！
2. **CSS 瘦身严禁只扫本地 HTML**：
   - Contact Form 7 的表单网格样式、弹窗的 `.active` / `.is-open` 动态类名在本地未展开 HTML 里看不到；盲目裁剪 CSS 会把联系表单压扁成“单列一排过”。
3. **WordPress 页面内联 `<script>` 严禁写裸 `&&`**：
   - WordPress 存数据库时会把 `&` 自动转义成 `&#038;`，导致 `if (a && b)` 变成 `if (a &#038;&#038; b)`，整段 JS 直接语法报错死掉！请改用嵌套 `if (a) { if (b) { ... } }`。
4. **清完缓存必须立刻“回填预热”**：
   - 清掉 Cloudflare 边缘缓存后，所有页面都是冷状态（`MISS`），马上访问或用脚本把核心页面 GET 两遍直到返回 `cf-cache-status: HIT`，不要让第一个客户替你扛冷回源。
5. **搞好之后必须再去审查**：
   - 跑分 99 分 **不等于** 按钮都能点！每次提速或改版并清完缓存后，务必在电脑和手机上真正去点一下：菜单、表单、轮播箭头、弹窗、FAQ，并用 `scripts/06_verify_site.py` 跑一次独立复检。
6. **系统 WP-Cron 严禁打 80 端口或公网域名**：
   - 关闭内置 `WP-Cron`（`DISABLE_WP_CRON=true`）后，宿主机定时任务**必须直连该站点的容器本地端口**（`http://127.0.0.1:<SITE_PORT>/wp-cron.php`）并附带 `Host: <域名>` 与 `X-Forwarded-Proto: https`、`flock -n` 防重叠锁，绝不要打 80 端口（会被 OpenResty/Nginx 301 跳转）或带 `?doing_wp_cron=$(date +%s)` 伪锁参数，也不要用 `root` 身份在容器内执行 PHP 以免污染 `www-data` 权限（`scripts/01` 与 `scripts/05` 已全自动配齐并验 `200`）。
7. **宿主机维护脚本严禁不带 `-u www-data` 进 WP 容器**：
   - 凡宿主机 `/etc/cron.d/` 或手工运维脚本需要调用容器内 `wp` / `php`，必须写成 **`docker exec -u www-data <容器名> wp ...`**；否则一旦 `root` 创建了 `wp-content/cache/feathercache/{d,m,index}`，Apache `www-data` 将无法写入页面缓存。可用 `scripts/07_harden_host.py` 与 `scripts/06_verify_site.py --security-audit` 定期巡检。
8. **Nginx / OpenResty 与容器内双重安全防线**：
   - `02_setup_1panel_domain.py` 与 `01_vps_bootstrap.py` 已从网关与 Apache 引擎两层同时封锁 `uploads/cache/*.php`、`evolution-translate/` 与 `feathercache/` 私有目录（仅放行 `assets/` 且内嵌禁隐藏文件与 `.php`），并配齐 Cloudflare 真实 IP 信任链 + `mod_remoteip` + `limit_req` 防爆破限流。使用 1Panel OpenResty 时直接粘入自动生成的 `/opt/wp-site/<域名>/openresty-security-snippet.conf` 即可。
