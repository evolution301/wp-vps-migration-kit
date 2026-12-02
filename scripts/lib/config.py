#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
config.py — 统一加载并校验项目根目录 .env 配置

职责：
  把学员填好的 .env 参数转换成结构化配置对象；一旦缺少关键参数，
  直接输出通俗中文提示（告诉学员缺哪一项、应该去哪里找），避免抛出晦涩报错。
"""
from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT_DIR / ".env"

# 三大主流老主机默认 SSH 端口映射
PROVIDER_DEFAULT_PORTS = {
    "cloudways": 22,
    "hostinger": 65002,
    "siteground": 18765,
}


@dataclass
class SiteConfig:
    """整站部署与迁移的核心配置对象。"""
    vps_role: str             # new | existing（全新 VPS 装首站 / 已有 VPS 加新站）
    mode: str                 # migrate | fresh
    domain: str               # 主域名，例如 example.com
    admin_email: str          # 管理员邮箱
    site_port: int            # 站点本地反代端口（0 表示自动从 8080 起分配空闲端口）
    cf_api_token: str         # Cloudflare API Token
    vps_host: str             # 新 VPS IP
    vps_port: int             # 新 VPS SSH 端口
    vps_user: str             # 新 VPS 用户名（默认 root）
    vps_pass: str             # 新 VPS 密码
    vps_key_path: str         # 新 VPS 私钥路径（可选）
    panel_subdomain: str      # 1Panel 前缀，默认 houtai
    panel_entrance: str       # 1Panel 安全入口，默认 houtai
    panel_port: int           # 1Panel 本地监听端口，默认 18090
    src_provider: str         # cloudways | hostinger | siteground
    src_host: str             # 老主机 SSH IP/主机名
    src_port: int             # 老主机 SSH 端口
    src_user: str             # 老主机 SSH 用户名
    src_pass: str             # 老主机 SSH 密码（SiteGround 可留空走公钥）
    src_app_id: str           # Cloudways 应用目录名（可选）
    src_wp_path: str          # 老主机 WP 路径（可选，留空自动探测）

    @property
    def panel_fqdn(self) -> str:
        """返回 1Panel 专属访问域名，例如 houtai.example.com。"""
        return f"{self.panel_subdomain}.{self.domain}"

    @property
    def panel_url(self) -> str:
        """返回 1Panel 完整 HTTPS 登录地址，例如 https://houtai.example.com/houtai。"""
        return f"https://{self.panel_fqdn}/{self.panel_entrance}"


def _clean_domain(raw: str) -> str:
    """清理域名中的协议头、空白与结尾斜杠。"""
    val = (raw or "").strip().lower()
    for prefix in ("https://", "http://"):
        if val.startswith(prefix):
            val = val[len(prefix):]
    val = val.strip("/")
    if val.startswith("www."):
        val = val[4:]
    return val


def load_config(require_source: bool = False) -> SiteConfig:
    """加载 .env 并按当前模式校验必填项。"""
    if not ENV_PATH.exists():
        raise SystemExit(
            f"[配置缺失] 找不到配置文件 {ENV_PATH}。\n"
            "请先复制 .env.example 为 .env 并填好信息（或输入 /安装网站 让 AI 帮你填）。"
        )

    load_dotenv(ENV_PATH, override=True)

    vps_role = (os.getenv("VPS_ROLE") or "new").strip().lower()
    if vps_role not in ("new", "existing"):
        raise SystemExit(f"[配置错误] VPS_ROLE 只能是 new 或 existing，当前是：{vps_role}")

    mode = (os.getenv("MODE") or "migrate").strip().lower()
    if mode not in ("migrate", "fresh"):
        raise SystemExit(f"[配置错误] MODE 只能是 migrate 或 fresh，当前是：{mode}")

    domain = _clean_domain(os.getenv("DOMAIN", ""))
    admin_email = (os.getenv("ADMIN_EMAIL") or f"admin@{domain}").strip()
    site_port_raw = (os.getenv("SITE_PORT") or "").strip()
    site_port = int(site_port_raw) if site_port_raw.isdigit() else 0
    cf_api_token = (os.getenv("CF_API_TOKEN") or "").strip()

    vps_host = (os.getenv("VPS_HOST") or "").strip()
    vps_port = int((os.getenv("VPS_PORT") or "22").strip())
    vps_user = (os.getenv("VPS_USER") or "root").strip()
    vps_pass = (os.getenv("VPS_PASS") or "").strip()
    vps_key_path = (os.getenv("VPS_KEY_PATH") or "").strip()

    panel_subdomain = (os.getenv("PANEL_SUBDOMAIN") or "houtai").strip().strip(".")
    panel_entrance = (os.getenv("PANEL_ENTRANCE") or "houtai").strip().strip("/")
    panel_port = int((os.getenv("PANEL_PORT") or "18090").strip())

    src_provider = (os.getenv("SRC_PROVIDER") or "cloudways").strip().lower()
    default_src_port = PROVIDER_DEFAULT_PORTS.get(src_provider, 22)
    src_host = (os.getenv("SRC_HOST") or "").strip()
    src_port = int((os.getenv("SRC_PORT") or str(default_src_port)).strip())
    src_user = (os.getenv("SRC_USER") or "").strip()
    src_pass = (os.getenv("SRC_PASS") or "").strip()
    src_app_id = (os.getenv("SRC_APP_ID") or "").strip()
    src_wp_path = (os.getenv("SRC_WP_PATH") or "").strip()

    missing = []
    if not domain or domain == "example.com":
        missing.append("DOMAIN（网站主域名）")
    if not vps_host:
        missing.append("VPS_HOST（新 VPS 的 IP 地址）")
    if not vps_pass and not vps_key_path:
        missing.append("VPS_PASS 或 VPS_KEY_PATH（新 VPS 登录密码或私钥）")

    if require_source and mode == "migrate":
        if src_provider not in PROVIDER_DEFAULT_PORTS:
            missing.append("SRC_PROVIDER（须为 cloudways / hostinger / siteground 之一）")
        if not src_host:
            missing.append("SRC_HOST（老主机 SSH IP/主机名）")
        if not src_user:
            missing.append("SRC_USER（老主机 SSH 用户名）")
        if src_provider != "siteground" and not src_pass:
            missing.append("SRC_PASS（老主机 SSH 密码）")

    if missing:
        msg = "\n".join(f"  - {item}" for item in missing)
        raise SystemExit(f"[配置未填完] 请在 .env 中补齐以下信息后再重试：\n{msg}")

    return SiteConfig(
        vps_role=vps_role,
        mode=mode,
        domain=domain,
        admin_email=admin_email,
        site_port=site_port,
        cf_api_token=cf_api_token,
        vps_host=vps_host,
        vps_port=vps_port,
        vps_user=vps_user,
        vps_pass=vps_pass,
        vps_key_path=vps_key_path,
        panel_subdomain=panel_subdomain,
        panel_entrance=panel_entrance,
        panel_port=panel_port,
        src_provider=src_provider,
        src_host=src_host,
        src_port=src_port,
        src_user=src_user,
        src_pass=src_pass,
        src_app_id=src_app_id,
        src_wp_path=src_wp_path,
    )
