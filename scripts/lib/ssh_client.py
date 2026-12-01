#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ssh_client.py — 稳健的 SSH / SFTP 远程执行封装

职责：
  统一处理新 VPS 的 SSH 连接、命令执行、超时控制与文件上传下载，
  并在密码错误、端口不通或连接超时时输出小白能看懂的排查建议。
"""
from dataclasses import dataclass
from pathlib import Path
import socket
import paramiko


@dataclass
class CmdResult:
    """远程命令执行结果对象。"""
    code: int
    stdout: str
    stderr: str


class RemoteSSH:
    """面向运维脚本的轻量 SSH 客户端（支持 with 上下文自动关闭）。"""

    def __init__(self, host: str, port: int, username: str, password: str = "", key_path: str = "", timeout: int = 20):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.key_path = key_path
        self.timeout = timeout
        self._client = None

    def connect(self) -> "RemoteSSH":
        """建立 SSH 连接，失败时输出明确原因。"""
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs = {
            "hostname": self.host,
            "port": self.port,
            "username": self.username,
            "timeout": self.timeout,
            "allow_agent": False,
            "look_for_keys": False,
        }
        if self.key_path:
            kwargs["key_filename"] = self.key_path
        elif self.password:
            kwargs["password"] = self.password

        try:
            client.connect(**kwargs)
        except paramiko.AuthenticationException as exc:
            raise RuntimeError(
                f"SSH 认证失败（{self.username}@{self.host}:{self.port}）：用户名、密码或密钥不正确。"
            ) from exc
        except (socket.timeout, TimeoutError) as exc:
            raise RuntimeError(
                f"SSH 连接超时（{self.host}:{self.port}）：请检查 IP/端口是否正确、服务器防火墙或 SSH 开关是否已开启。"
            ) from exc
        except Exception as exc:
            raise RuntimeError(f"无法连接 SSH（{self.host}:{self.port}）：{exc}") from exc

        self._client = client
        return self

    def close(self) -> None:
        """关闭 SSH 连接。"""
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> "RemoteSSH":
        return self.connect()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def run(self, command: str, timeout: int = 300, check: bool = False) -> CmdResult:
        """在远端执行一条 bash 命令并返回退出码、标准输出与错误输出。"""
        if self._client is None:
            raise RuntimeError("SSH 尚未连接，请先调用 connect() 或使用 with 语句。")
        _, stdout, stderr = self._client.exec_command(command, timeout=timeout)
        out_txt = stdout.read().decode("utf-8", errors="replace").strip()
        err_txt = stderr.read().decode("utf-8", errors="replace").strip()
        code = stdout.channel.recv_exit_status()
        if check and code != 0:
            raise RuntimeError(
                f"远程命令执行失败（exit={code}）：\n命令：{command[:200]}\n错误：{err_txt or out_txt}"
            )
        return CmdResult(code=code, stdout=out_txt, stderr=err_txt)

    def put_file(self, local_path: Path, remote_path: str) -> None:
        """通过 SFTP 上传本地文件到远端指定路径。"""
        if self._client is None:
            raise RuntimeError("SSH 尚未连接。")
        sftp = self._client.open_sftp()
        try:
            sftp.put(str(local_path), remote_path)
        finally:
            sftp.close()
