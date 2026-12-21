#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EspoCRM 原生 REST 查询：服务端按字段过滤 + 字段裁剪，用于替代 MCP 工具的本地全量扫描。

MCP 的 Find_Contact 只支持 textFilter（名称/邮件/电话），无法按自定义字段筛；
逐个 Read 再本地过滤是 N+1 请求，慢。本脚本走原生 REST：
  GET /api/v1/<Entity>?where[i][field]=...&where[i][type]=...&where[i][value]=...&select[j]=...
一次请求由服务端完成过滤与字段裁剪，响应更快、传输更小。

鉴权：X-Api-Key（同 crm_mcp.py）。凭证读 config/credentials.env（CRM_ORIGIN / CRM_API_KEY）。

用法：
  # 按自定义字段筛（contains / equals / in / startsWith 等）
  python crm_query.py Contact --where cTopicTags contains 中法
  python crm_query.py Contact --where cCooperationForm contains 中法文化交流 --select lastName cPotentialGrade
  # 多条件 AND（可重复 --where）
  python crm_query.py Contact --where cPotentialGrade equals "A（高）" --where cCooperationStatus equals 初步沟通
  # 取全部（不传 --where），只返指定字段
  python crm_query.py Contact --select lastName cWechat phoneNumber --limit 100
  # 列出某实体可用字段
  python crm_query.py Contact --fields
"""
import argparse
import json
import os
import urllib.error
import urllib.parse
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
    for k in ("CRM_ORIGIN", "CRM_API_KEY"):
        if k in os.environ:
            vals[k] = os.environ[k]
    return vals


def origin(c: dict) -> str:
    return c.get("CRM_ORIGIN", "http://c.myzwen.com").rstrip("/") + "/api/v1"


def request(path: str, key: str) -> tuple[int, object]:
    req = urllib.request.Request(
        origin(load_cred()) + path,
        headers={"X-Api-Key": key, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:400]


def fields_of(entity: str, key: str) -> list:
    s, d = request("/Metadata", key)
    if s != 200:
        raise SystemExit(f"Metadata HTTP {s}: {d}")
    f = (d.get("entityDefs") or {}).get(entity, {}).get("fields", {})
    return sorted(f.keys())


def run(a):
    c = load_cred()
    key = c.get("CRM_API_KEY", "")
    if not key:
        raise SystemExit("缺少 CRM_API_KEY")
    if a.fields:
        for f in fields_of(a.entity, key):
            print(f)
        return
    params = {}
    for i, (field, typ, value) in enumerate(a.where or []):
        params[f"where[{i}][field]"] = field
        params[f"where[{i}][type]"] = typ
        params[f"where[{i}][value]"] = value
    # EspoCRM 的 select 必须是逗号分隔的单值；方括号 select[n] 会被忽略（返回全部字段）。
    if a.select:
        params["select"] = ",".join(a.select)
    params["limit"] = a.limit
    if a.order_by:
        params["orderBy"] = a.order_by
        params["order"] = a.order
    q = urllib.parse.urlencode(params, safe="[]")
    s, d = request(f"/{a.entity}?{q}", key)
    if s != 200:
        raise SystemExit(f"HTTP {s}: {d}")
    total = d.get("total", 0)
    rows = d.get("list", [])
    if a.json:
        print(json.dumps({"total": total, "list": rows}, ensure_ascii=False, indent=2))
        return
    print(f"命中 {total} 条（返回 {len(rows)}）")
    for r in rows:
        bits = [f"{k}={v}" for k, v in r.items()
                if k not in ("id",) and v not in (None, "", [], {})]
        print("  " + " | ".join(bits))


def main():
    p = argparse.ArgumentParser(description="EspoCRM 服务端字段过滤查询")
    p.add_argument("entity", help="实体名，如 Contact / Account / Lead / Opportunity")
    p.add_argument("--where", nargs=3, action="append", metavar=("FIELD", "TYPE", "VALUE"),
                   help="过滤条件，可重复；TYPE: contains/equals/in/startsWith/like 等")
    p.add_argument("--select", nargs="+", help="只返回这些字段（字段裁剪，提速）")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--order-by", dest="order_by")
    p.add_argument("--order", choices=["asc", "desc"], default="asc")
    p.add_argument("--fields", action="store_true", help="列出实体所有字段名")
    p.add_argument("--json", action="store_true", help="输出原始 JSON")
    run(p.parse_args())


if __name__ == "__main__":
    main()
