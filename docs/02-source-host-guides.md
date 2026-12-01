# 三大老主机（Cloudways / Hostinger / SiteGround）找账号指引

> 迁移采用**“服务器对服务器（S2S）直传”**，就像快递直接从老仓库发往新仓库，速度极快，且**全程只读，绝不删老主机任何文件**。
> 你只需要按你现在用的主机商，找到下面对应的几项发给 AI 即可。

---

## 1. Cloudways（最省心，默认端口 22）

1. 登录 [platform.cloudways.com](https://platform.cloudways.com)；
2. 顶部点击 **Servers（服务器）**，点进你装 WordPress 的那台服务器；
3. 左侧点 **Master Credentials（主凭据）**，复制发给 AI：
   - **Public IP**（服务器 IP）
   - **Username**（Master 用户名）
   - **Password**（Master 密码）
4. *(可选)* 顶部点 **Applications → 点你的网站 → Access Details**，把 **Application Folder / Database Name**（一串类似 `ab12cd34ef` 的字符）也发给 AI；如果忘了找也没关系，脚本会自动探测。

---

## 2. Hostinger（注意：SSH 端口是 `65002`，不是 22！）

1. 登录 [hpanel.hostinger.com](https://hpanel.hostinger.com)，进入你的网站管理面板；
2. 左侧菜单点击 **高级（Advanced） → SSH 访问（SSH Access）**；
3. 如果状态是关闭的，先点击 **启用（Enable）**；
4. 复制下面 3 项发给 AI：
   - **SSH IP**（类似 `185.xxx.xxx.xxx`）
   - **SSH 用户名**（`u` 开头，类似 `u123456789`）
   - **SSH 密码**（就是你主机的 FTP/SSH 密码，如果忘了可以在同一页或“文件 → FTP 账户”重置）
   - *(端口默认 `65002`，AI 会自动帮你填好)*

---

## 3. SiteGround（注意：端口是 `18765`，只认 SSH 密钥不认密码！）

SiteGround 安全性高，默认禁止用密码登录 SSH，所以我们用**“自动配钥匙”**的方式，全程只要复制粘贴一次：

1. 登录 [my.siteground.com](https://my.siteground.com) → **Websites → Site Tools**；
2. 左侧菜单点击 **Devs → SSH Keys Manager**；
3. 在页面上方能看到你的 **Hostname / IP** 和 **Username**（类似 `u1234-abcdef`），先把这两项发给 AI；
4. AI 会自动在你的**新 VPS** 上生成一把临时专用钥匙，并把一段 `ssh-ed25519 AAAA...` 开头的内容发给你；
5. 你回到 SiteGround 的 **SSH Keys Manager → Import（导入）** 标签页：
   - **Key Name**：随便填 `migration-temp`
   - **Public Key**：把 AI 给你的那段 `ssh-ed25519 ...` 粘贴进去
   - 点 **Import** 保存；
6. 告诉 AI“粘好了”，AI 会自动验证连通并开始高速服务器对服务器直传！（迁完后你可以回这里把 `migration-temp` 删掉。）

---

## 兜底方案（如果老主机连 SSH 都没有）

极少数最便宜的共享主机套餐未开放 SSH。如果你遇到这种情况，直接告诉 AI，脚本会自动生成一份**用完即焚的临时 PHP 打包脚本**，你把它上传到老主机网站根目录，新 VPS 会直接拉取整站并提醒你删除临时文件。
