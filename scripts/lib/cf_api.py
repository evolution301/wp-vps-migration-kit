#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cf_api.py — Cloudflare 双模式客户端（首选 cf CLI 浏览器一键授权 + 备选 API Token）

工作方式：
  - 默认模式（.env 中 CF_API_TOKEN 留空）：调用 Cloudflare 官方 `cf` CLI（通过 `cf auth login`
    弹出浏览器授权链接，学员点一下 Allow 即可免手动配权限）；
  - 备选模式（.env 中填写了 CF_API_TOKEN）：直连 Cloudflare REST API v4（适合未装 Node.js 的环境）。
"""
import json
import shutil
import subprocess
from typing import Any, Dict, List, Optional
import requests

API_BASE = "https://api.cloudflare.com/client/v4"


class CloudflareClient:
    """Cloudflare 操作客户端（自动适配 cf CLI 浏览器 OAuth 登录 与 API Token）。"""

    def __init__(self, api_token: str = "", timeout: int = 45):
        self.api_token = (api_token or "").strip()
        self.timeout = timeout
        self.use_cli = not bool(self.api_token)
        self._cli_base = self._resolve_cli() if self.use_cli else []
        self.session = requests.Session()
        if self.api_token:
            self.session.headers.update({
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json",
            })

    @staticmethod
    def _resolve_cli() -> List[str]:
        """定位本机 cf / cloudflare 命令；若未全局安装则自动回落至 npx -y cf。"""
        for bin_name in ("cf", "cloudflare"):
            found = shutil.which(bin_name)
            if found:
                return [found]
        npx = shutil.which("npx")
        if npx:
            return [npx, "-y", "cf"]
        raise RuntimeError(
            "未检测到 Cloudflare CLI（cf）也未检测到 Node.js/npx。\n"
            "请任选一种方式：\n"
            "  方式 1（推荐，弹链接一键授权）：安装 Node.js 22+ 后运行 npm install -g cf && cf auth login\n"
            "  方式 2（免装 Node）：按 docs/01-cloudflare-token-guide.md 获取 API Token 填入 .env 的 CF_API_TOKEN"
        )

    def _run_cli(self, args: List[str], expect_json: bool = True) -> Any:
        """执行 cf CLI 命令并解析标准输出 JSON。"""
        cmd = self._cli_base + args
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=self.timeout)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"Cloudflare CLI 执行失败（{' '.join(args[:4])}）：{err[:300]}")
        out = (proc.stdout or "").strip()
        if not expect_json:
            return out
        if not out:
            return {}
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            # 部分命令输出前可能带有非 JSON 提示行，取第一个 '[' 或 '{' 开始解析
            for ch in ("{", "["):
                pos = out.find(ch)
                if pos != -1:
                    try:
                        return json.loads(out[pos:])
                    except json.JSONDecodeError:
                        pass
            raise RuntimeError(f"无法解析 cf CLI 输出：{out[:240]}")

    def _req(self, method: str, path: str, params: Optional[dict] = None, body: Optional[dict] = None) -> Dict[str, Any]:
        """发送 Cloudflare REST API v4 请求（Token 模式）。"""
        url = f"{API_BASE}{path}"
        resp = self.session.request(method, url, params=params, json=body, timeout=self.timeout)
        try:
            data = resp.json()
        except Exception as exc:
            raise RuntimeError(f"Cloudflare 接口返回非 JSON（HTTP {resp.status_code}）") from exc

        if not resp.ok or not data.get("success", False):
            errs = data.get("errors") or []
            msg = "; ".join(f"[{e.get('code')}] {e.get('message')}" for e in errs) or f"HTTP {resp.status_code}"
            raise RuntimeError(f"Cloudflare API 调用失败（{method} {path}）：{msg}")
        return data

    def ensure_logged_in(self, interactive_login: bool = False) -> str:
        """校验授权状态；CLI 模式未登录且允许交互时，直接弹出浏览器授权链接。"""
        if not self.use_cli:
            tok = self._req("GET", "/user/tokens/verify")["result"]
            return f"API Token（状态: {tok.get('status')}）"

        try:
            who = self._run_cli(["auth", "whoami"], expect_json=False)
            if who and "not logged in" not in who.lower():
                return f"cf CLI 浏览器授权已登录（{who.splitlines()[0][:80]}）"
        except Exception:
            pass

        if not interactive_login:
            raise RuntimeError(
                "尚未登录 Cloudflare！请运行下面命令，在弹出的浏览器页面点一下 Allow（允许）即可：\n"
                f"  {' '.join(self._cli_base)} auth login"
            )

        print("正在打开 Cloudflare 浏览器一键授权链接，请在弹出的网页中点击 Allow（允许）...")
        proc = subprocess.run(self._cli_base + ["auth", "login"])
        if proc.returncode != 0:
            raise RuntimeError("Cloudflare 浏览器授权未完成，请重试。")
        who = self._run_cli(["auth", "whoami"], expect_json=False)
        return f"cf CLI 浏览器授权登录成功（{who.splitlines()[0][:80]}）"

    def get_zone(self, domain: str) -> Dict[str, Any]:
        """查询主域名对应的 Cloudflare Zone，未接入时给出明确引导。"""
        if self.use_cli:
            data = self._run_cli(["zones", "list", "-q"])
            zones = data if isinstance(data, list) else data.get("result", [])
            hits = [z for z in zones if (z.get("name") or "").lower() == domain.lower()]
        else:
            hits = self._req("GET", "/zones", params={"name": domain})["result"]

        if not hits:
            raise RuntimeError(
                f"在你的 Cloudflare 账号里找不到域名 {domain}！\n"
                "请先按 docs/01-cloudflare-token-guide.md 把域名接入 Cloudflare 并等待状态变成 Active。"
            )
        return hits[0]

    def list_dns_records(self, zone_id: str, name: Optional[str] = None) -> List[Dict[str, Any]]:
        """列出指定域名的 DNS 记录。"""
        if self.use_cli:
            data = self._run_cli(["dns", "records", "list", "-z", zone_id, "-q"])
            recs = data if isinstance(data, list) else data.get("result", [])
            if name:
                recs = [r for r in recs if (r.get("name") or "").lower() == name.lower()]
            return recs
        params = {"name": name} if name else {}
        return self._req("GET", f"/zones/{zone_id}/dns_records", params=params)["result"]

    def upsert_a_record(self, zone_id: str, fqdn: str, ip: str, proxied: bool = True) -> Dict[str, Any]:
        """新增或更新一条 A 记录（若同名存在旧 CNAME 会自动先删除避免冲突）。"""
        payload = {"type": "A", "name": fqdn, "content": ip, "ttl": 1, "proxied": proxied}
        recs = self.list_dns_records(zone_id, name=fqdn)
        a_recs = [r for r in recs if r.get("type") == "A"]
        cname_recs = [r for r in recs if r.get("type") == "CNAME"]

        if self.use_cli:
            body_str = json.dumps(payload, ensure_ascii=False)
            if a_recs:
                return self._run_cli(["dns", "records", "update", a_recs[0]["id"], "-z", zone_id, "--body", body_str, "-q"])
            for cn in cname_recs:
                self._run_cli(["dns", "records", "delete", cn["id"], "-z", zone_id, "-f", "-q"], expect_json=False)
            return self._run_cli(["dns", "records", "create", "-z", zone_id, "--body", body_str, "-q"])

        if a_recs:
            return self._req("PUT", f"/zones/{zone_id}/dns_records/{a_recs[0]['id']}", body=payload)["result"]
        for cn in cname_recs:
            self._req("DELETE", f"/zones/{zone_id}/dns_records/{cn['id']}")
        return self._req("POST", f"/zones/{zone_id}/dns_records", body=payload)["result"]

    def update_zone_setting(self, zone_id: str, setting_id: str, value: Any) -> Dict[str, Any]:
        """修改 Cloudflare 站点级设置（如 ssl / always_use_https / brotli）。"""
        if self.use_cli:
            body_str = json.dumps({"value": value}, ensure_ascii=False)
            return self._run_cli(["zones", "settings", "edit", setting_id, "-z", zone_id, "--body", body_str, "-q"])
        return self._req("PATCH", f"/zones/{zone_id}/settings/{setting_id}", body={"value": value})["result"]

    def purge_everything(self, zone_id: str) -> Dict[str, Any]:
        """清理整站 Cloudflare 边缘缓存。"""
        if self.use_cli:
            body_str = json.dumps({"purge_everything": True})
            return self._run_cli(["cache", "purge", "-z", zone_id, "--force", "--body", body_str, "-q"])
        return self._req("POST", f"/zones/{zone_id}/purge_cache", body={"purge_everything": True})["result"]
