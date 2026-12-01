# Cloudflare 绑定域名与浏览器一键授权指南

> **为什么要先绑进 Cloudflare？**
> 把 Cloudflare 想象成你网站的“全球高速收费站 + 免费防弹衣”。域名接进去之后，AI 才能自动帮你加 `houtai.你的域名.com` 解析、秒切服务器、免费上 HTTPS 绿锁并全球加速。

---

## 第一步：确认你的域名已经绑定到 Cloudflare

1. 登录 [dash.cloudflare.com](https://dash.cloudflare.com)（没有账号免费注册一个，选 **Free 免费套餐**）。
2. 如果列表里已经有你的域名，且状态显示为绿色的 **Active（有效）**，直接进入第二步！
3. 如果还没有：
   - 点击右上角 **Add a domain（添加域名）**，输入主域名（如 `mybrand.com`，不要带 `https://`）；
   - 选择 **Free（\$0 免费版）**；
   - Cloudflare 会给你 **2 条 Nameservers**，去买域名的地方（Namecheap / GoDaddy / 阿里云 / 腾讯云等）把 DNS 服务器改成这两条；
   - 等 5–30 分钟变成 **Active** 就完成了！

---

## 第二步：浏览器弹窗一键授权（推荐，点一下就搞定！）

完全不用去后台翻菜单勾权限、复制 Token！直接用 Cloudflare 官方 CLI：

1. 确保电脑装了 **Node.js 22+**（去 [nodejs.org](https://nodejs.org) 下载 LTS 版一路下一步即可）；
2. 在终端运行（或直接让 AI 帮你跑）：
   ```powershell
   npx -y cf auth login
   ```
3. 终端会自动**弹出一个 Cloudflare 授权链接并打开浏览器**（同时显示一个 6 位核对码）；
4. 在浏览器里点一下 **Allow（允许）**，看到“登录成功”关掉网页即可！

---

## 备选方式：如果电脑不想装 Node.js，也可以用 API Token

1. 打开 Cloudflare 后台右上角 **My Profile → API Tokens → Create Token → Create Custom Token**；
2. 勾选 4 条权限：`Zone:Read`、`DNS:Edit`、`Zone Settings:Edit`、`Cache Purge:Purge`；
3. 复制生成的 Token 填进项目根目录 `.env` 的 `CF_API_TOKEN=` 即可。
