#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EspoCRM MCP Features 批量管理（管理员 REST API，比 UI 逐个添加快得多）。

前置：McpEndpoint 已创建且 Active，API 用户已关联到该端点。
鉴权：管理员账号 Basic Auth（不是 X-Api-Key；API 用户无权读写 McpFeature 实体）。
配置从 credentials.env 读取：CRM_ORIGIN / CRM_ADMIN_USER / CRM_ADMIN_PASS / CRM_MCP_ENDPOINT。

用法：
  python crm_features.py list                              # 列出当前端点全部 feature
  python crm_features.py add --entities Account,Contact --types Find,Read,Create,Update
  python crm_features.py add --entities '*' --types Find,Read
  python crm_features.py remove --entities Account --types Delete
  python crm_features.py preset --level full               # 预置常用组合

说明：
  - add 幂等：同名 feature 已存在则跳过。
  - 每个 (entity, type) 生成一个 feature；Create/Update 自动带全量 writeFields。
  - '*' 表示端点可见的全部实体（受用户 ACL 限制）。
"""
import argparse
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
CRED = SKILL / "config" / "credentials.env"
ENDPOINT_FALLBACK = "c5664ccb222fa72a3"

# 预置组合；full 覆盖日常 CRM 高频操作；readonly 只读。
BUSINESS_ENTITIES = ["Account", "Contact", "Lead", "Opportunity", "Task",
                     "Meeting", "Call", "Case", "Email", "TargetList", "Document"]
PRESETS = {
    "readonly": (BUSINESS_ENTITIES, ["Find", "Read"]),
    "full": (BUSINESS_ENTITIES, ["Find", "Read", "Create", "Update"]),
    "core": (["Account", "Contact", "Lead", "Opportunity"],
             ["Find", "Read", "Create", "Update"]),
}

TYPES = {"Find", "Read", "Create", "Update", "Delete", "Link", "RecordStream", "CreatePost"}
TYPE_DATA = {
    "Find": {"textFilter": True, "primaryFilters": [], "boolFilters": [],
             "selectFields": [], "filterFields": []},
    "Read": {"selectFields": []},
    "Create": None,   # None = 需动态拉取实体字段
    "Update": None,
    "Delete": {},
    "Link": {},
    "RecordStream": {},
    "CreatePost": {},
}


def load_cred() -> dict:
    vals = {}
    if CRED.exists():
        for line in CRED.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    import os
    for k in ("CRM_ORIGIN", "CRM_ADMIN_USER", "CRM_ADMIN_PASS", "CRM_MCP_ENDPOINT"):
        if k in os.environ:
            vals[k] = os.environ[k]
    return vals


class CrmAdmin:
    def __init__(self):
        import base64
        c = load_cred()
        self.origin = c.get("CRM_ORIGIN", "http://c.myzwen.com").rstrip("/")
        self.endpoint = c.get("CRM_MCP_ENDPOINT", ENDPOINT_FALLBACK)
        u, p = c.get("CRM_ADMIN_USER", ""), c.get("CRM_ADMIN_PASS", "")
        if not u or not p:
            raise SystemExit("缺少 CRM_ADMIN_USER / CRM_ADMIN_PASS")
        self.hdr = {
            "Authorization": "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode(),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def req(self, path, method="GET", body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.origin + path, data=data, method=method, headers=self.hdr)
        try:
            with urllib.request.urlopen(r, timeout=40) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            raise SystemExit(f"HTTP {e.code} on {method} {path}: {raw[:500]}")

    def features(self):
        _, d = self.req("/api/v1/McpFeature?limit=500")
        return [f for f in d.get("list", []) if f.get("endpointId") == self.endpoint]

    def metadata(self):
        if not hasattr(self, "_meta"):
            _, self._meta = self.req("/api/v1/Metadata")
        return self._meta

    def entities(self):
        """可配置实体 = metadata 中非系统、可读写的业务实体。"""
        meta = self.metadata()
        scopes = set((meta.get("scopes") or {}).keys())
        return [e for e in BUSINESS_ENTITIES if e in scopes]

    # Create/Update 的 writeFields 只保留通用基础字段名。其它字段（尤其
    # personName/address/foreign 及部分 link）会让 tools/list 报 -32603
    # "Unsupported feature value."，且会导致整批工具全部失效。
    SAFE_FIELDS = ["name", "firstName", "lastName", "title", "description",
                   "emailAddress", "phoneNumber", "website", "amount",
                   "dateStart", "dueDate", "status", "subject"]

    def fields(self, entity):
        ed = (self.metadata().get("entityDefs") or {}).get(entity, {})
        available = set((ed.get("fields") or {}).keys())
        return [f for f in self.SAFE_FIELDS if f in available]

    def create(self, entity, typ, fields=None):
        data = dict(TYPE_DATA[typ]) if TYPE_DATA[typ] is not None else {}
        data["entityType"] = entity
        if typ in ("Create", "Update"):
            data["writeFields"] = [{"name": f} for f in (fields or [])]
        body = {
            "name": f"{entity} . {typ}",
            "type": typ,
            "status": "Active",
            "endpointId": self.endpoint,
            "data": data,
        }
        return self.req("/api/v1/McpFeature", "POST", body)

    def remove(self, fid):
        return self.req(f"/api/v1/McpFeature/{fid}", "DELETE")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["list", "add", "remove", "preset", "entities"])
    p.add_argument("--entities", default="")
    p.add_argument("--types", default="")
    p.add_argument("--level", default="full", choices=list(PRESETS))
    a = p.parse_args()

    cli = CrmAdmin()
    if a.action == "list":
        fs = cli.features()
        for f in fs:
            t = f.get("type")
            e = (f.get("data") or {}).get("entityType", "?")
            print(f"{f['id']}  {f.get('status')}  {t}/{e}  {f.get('name')}")
        print(f"共 {len(fs)} 个 feature")
        return
    if a.action == "entities":
        print(", ".join(cli.entities()))
        return

    if a.action == "preset":
        ents, types = PRESETS[a.level]
    else:
        ents = [x.strip() for x in a.entities.split(",") if x.strip()]
        types = [x.strip() for x in a.types.split(",") if x.strip()]
    types = [t for t in types if t in TYPES]
    if "*" in ents:
        ents = cli.entities()
    if not ents or not types:
        raise SystemExit("需指定 --entities 与 --types（合法 type: " + ", ".join(sorted(TYPES)) + "）")

    existing = {(f.get("type"), (f.get("data") or {}).get("entityType")) for f in cli.features()}
    field_cache = {}
    added = skipped = 0
    for e in ents:
        for t in types:
            if (t, e) in existing:
                skipped += 1
                continue
            fields = None
            if t in ("Create", "Update"):
                if e not in field_cache:
                    field_cache[e] = cli.fields(e)
                fields = field_cache[e]
            cli.create(e, t, fields)
            added += 1
            print(f"ADDED {t}/{e}")
    print(f"完成：新增 {added}，跳过（已存在）{skipped}，实体 {len(ents)} × 操作 {len(types)}")


if __name__ == "__main__":
    main()
