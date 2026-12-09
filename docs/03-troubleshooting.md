# 常见报错与 1 分钟急救手册

| 遇到的报错/现象 | 大白话原因 | 怎么解决 |
|---|---|---|
| **Cloudflare 提示找不到域名 / 状态不是 Active** | 域名还没真正转到 Cloudflare 托管，或者刚改完 NS 记录还没生效。 | 检查域名商后台的 NS 记录是否已改成 Cloudflare 给的两条，等 10–30 分钟再重跑 `00_preflight.py`。 |
| **Cloudflare 报 403 / Permission error** | 创建 API Token 时少勾了权限。 | 回到 Cloudflare → API Tokens 编辑该令牌，补齐 `Zone:Read`、`DNS:Edit`、`Zone Settings:Edit`、`Cache Purge:Purge`。 |
| **Hostinger 连接超时（Timed out）** | Hostinger 后台的 SSH 开关没打开，或者端口误填成 `22`。 | 去 hPanel → 高级 → SSH 访问点“启用”，确认 `.env` 里 `SRC_PORT=65002`。 |
| **SiteGround 提示 Permission denied (publickey)** | 还没把新 VPS 生成的公钥导入 SiteGround，或者导进了私钥。 | 把 `00_preflight.py` 打印出的 `ssh-ed25519 ...` 公钥粘进 Site Tools → Devs → SSH Keys Manager → Import。 |
| **打开网站提示重定向次数过多（ERR_TOO_MANY_REDIRECTS）** | Cloudflare SSL 模式停留在 `Flexible`（而新服务器已经配了 HTTPS）。 | 运行 `python -X utf8 scripts/04_cf_optimize.py` 自动把 SSL 模式改成 `Full (Strict)`，并清一次缓存。 |
| **切完域名后看到的还是老网站** | 本地电脑 DNS 缓存或 Cloudflare 边缘缓存还没刷新。 | 等待 1–5 分钟，或在电脑打开无痕窗口访问，并运行 `python -X utf8 scripts/04_cf_optimize.py --purge-only`。 |
| **想紧急切回老主机** | 只需要把 Cloudflare 的 A 记录改回老主机 IP。 | 老主机全程未被改动，登录 Cloudflare → DNS 把 `@` 和 `www` 改回老主机 IP，30 秒内即恢复原状！ |
| **定时发文、缓存预热、翻译队列或自动更新一直不跑（WP-Cron 失灵）** | 开启 `DISABLE_WP_CRON` 后，如果宿主机 crontab 去请求 `http://127.0.0.1/wp-cron.php`（80 端口 OpenResty/Nginx）会被 301 跳 HTTPS，打公网又会被 Cloudflare 拦成 403；传 `?doing_wp_cron=$(date +%s)` 还会与 WP 锁冲突。 | 运行 `python -X utf8 scripts/05_apply_wp_opt.py` 自动在 `/etc/cron.d/wp-cron-<域名>` 写入直连容器端口 `http://127.0.0.1:<SITE_PORT>/wp-cron.php`（带 `Host` + `X-Forwarded-Proto: https` + `flock` 锁），并现场验证返回 `HTTP 200`。 |
| **EvolutionCache 突然全站变 `MISS`，缓存文件写不进去** | 宿主机某条定时任务（或人工维护命令）执行了 `docker exec <容器> wp/php ...` 却**漏加 `-u www-data`**，导致 `wp-content/cache/feathercache/{d,m,index}` 被建成了 `root:root` 属主，Apache `www-data` 没权限写入缓存！ | ① 立即运行 `python -X utf8 scripts/07_harden_host.py` 揪出漏加 `-u www-data` 的宿主机定时任务；<br>② 传入 `--apply --fix-root-cron` 自动备份并改写为 `docker exec -u www-data`，同时把缓存目录属主修回 `www-data:www-data`；<br>③ 用 `python -X utf8 scripts/06_verify_site.py --security-audit` 复验零 `root` 缓存文件与 `HIT`。 |
| **开启 EvolutionCache / EvolutionTranslate 后自己的管理请求被误伤限流（429）** | Docker 容器里的 Apache 默认没开 `mod_remoteip`，导致 PHP 看到的 `REMOTE_ADDR` 全是 Docker 网关 `172.x.0.1`，所有访客和站长共享一个 IP 计数。 | 按最新 `01_vps_bootstrap.py`（挂载 `99-apache-security.conf` 并 `a2enmod remoteip`）+ `02_setup_1panel_domain.py`（部署 `cloudflare-realip.conf`）升级后即可还原不可伪造的真实访客 IP。 |
