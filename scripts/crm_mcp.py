#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EspoCRM (MCP endpoint) 通用客户端：列工具 / 调用工具 / 直连诊断。

鉴权：EspoCRM API 用户用 X-Api-Key 头（不是 Basic/Bearer）。
协议：MCP Streamable HTTP（JSON-RPC 2.0），initialize -> notifications/initialized -> tools/*。
凭证从 config/credentials.env 读取（CRM_ORIGIN / CRM_MCP_PATH / CRM_API_KEY），不打印密钥。

用法：
  python crm_mcp.py diag                       # 连通性诊断：打印鉴权与 scope 状态
  python crm_mcp.py list                       # 列出所有 MCP 工具及参数 schema
  python crm_mcp.py call <tool_name> '<json>'  # 调用工具，参数是 JSON 对象
  python crm_mcp.py raw <method> '<json>'      # 原始 JSON-RPC 方法（如 ping）
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
CRED = SKILL / "config" / "credentials.env"


def load_cred() -> dict:
    vals = {}
    if CRED.exists():
        for line in CRED.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    import os
    for k in ("CRM_ORIGIN", "CRM_MCP_PATH", "CRM_API_KEY"):
        if k in os.environ:
            vals[k] = os.environ[k]
    return vals


class CrmMcp:
    def __init__(self):
        c = load_cred()
        self.url = (c.get("CRM_ORIGIN", "http://c.myzwen.com").rstrip("/")
                    + "/" + c.get("CRM_MCP_PATH", "api/v1/Mcp/workbuddy").lstrip("/"))
        self.key = c.get("CRM_API_KEY", "")
        if not self.key:
            raise SystemExit("缺少 CRM_API_KEY")
        self.session = None
        self.id = 0
        self.protocol = "2026-07-28"  # EspoCRM ext-mcp 唯一支持的版本

    def _post(self, body: dict) -> tuple[dict, dict]:
        self.id += 1
        body = dict(body)
        body.setdefault("jsonrpc", "2.0")
        body["id"] = self.id
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "X-Api-Key": self.key,
            # EspoCRM ext-mcp 强制要求此头；缺头返回 400 -32020
            "MCP-Protocol-Version": self.protocol,
        }
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.url, data=data, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                hdr = {k.lower(): v for k, v in resp.headers.items()}
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            hdr = {k.lower(): v for k, v in e.headers.items()}
            reason = hdr.get("x-status-reason", "")
            raise SystemExit(f"HTTP {e.code} {reason}".strip())
        if hdr.get("mcp-session-id"):
            self.session = hdr["mcp-session-id"]
        return self._parse(raw), hdr

    @staticmethod
    def _parse(raw: str) -> dict:
        """响应可能是纯 JSON 或 SSE（data: {...}）。"""
        raw = raw.strip()
        if not raw:
            return {}
        if raw.startswith("{"):
            return json.loads(raw)
        out = {}
        for line in raw.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload and payload != "[DONE]":
                    try:
                        out = json.loads(payload)
                    except json.JSONDecodeError:
                        pass
        return out

    def initialize(self) -> dict:
        """EspoCRM ext-mcp 有状态但不支持 initialize/ping；握手靠 MCP-Protocol-Version 头。
        保留此方法名只为兼容调用方，实际不做 JSON-RPC 初始化。"""
        return {}

    def _notify(self, method: str, params: dict) -> None:
        self.id += 1
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "X-Api-Key": self.key,
            "MCP-Protocol-Version": self.protocol,
        }
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params},
                          ensure_ascii=False).encode()
        req = urllib.request.Request(self.url, data=body, method="POST", headers=headers)
        try:
            urllib.request.urlopen(req, timeout=30).close()
        except urllib.error.HTTPError:
            pass  # 通知无响应体，失败可忽略

    def tools_list(self) -> list:
        res, _ = self._post({"method": "tools/list", "params": {}})
        if "error" in res:
            raise SystemExit(f"tools/list 失败: {res['error']}")
        return (res.get("result") or {}).get("tools", [])

    def tools_call(self, name: str, args: dict) -> dict:
        res, _ = self._post({"method": "tools/call",
                             "params": {"name": name, "arguments": args}})
        return res

    def raw(self, method: str, params: dict) -> dict:
        res, _ = self._post({"method": method, "params": params})
        return res


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["diag", "list", "call", "raw"])
    p.add_argument("name", nargs="?", default="")
    p.add_argument("args", nargs="?", default="{}")
    a = p.parse_args()

    cli = CrmMcp()
    cli.initialize()

    if a.action == "diag":
        tools = cli.tools_list()
        print(f"OK 已连接 {cli.url} | 工具数 {len(tools)}")
        return
    if a.action == "list":
        tools = cli.tools_list()
        for t in tools:
            print(f"\n## {t.get('name')} — {t.get('description', '')}")
            schema = t.get("inputSchema") or {}
            print(json.dumps(schema, ensure_ascii=False, indent=2))
        print(f"\n共 {len(tools)} 个工具")
        return
    try:
        args = json.loads(a.args)
    except json.JSONDecodeError:
        raise SystemExit("参数不是合法 JSON")
    if a.action == "call":
        res = cli.tools_call(a.name, args)
    else:
        res = cli.raw(a.name, args)
    # 提取可读文本
    result = res.get("result", res)
    if isinstance(result, dict):
        # EspoCRM ext-mcp 把结构化结果放在 structuredContent（content 常为空）
        sc = result.get("structuredContent")
        if sc is not None:
            print(json.dumps(sc, ensure_ascii=False, indent=2))
            return
        content = result.get("content")
        if isinstance(content, list):
            for c in content:
                if c.get("type") == "text":
                    print(c.get("text", ""))
                else:
                    print(json.dumps(c, ensure_ascii=False))
            return
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
