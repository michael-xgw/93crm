#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EspoCRM 自定义字段批量管理（管理员 REST API）。

EspoCRM 10.x 创建自定义字段的正确端点是 FieldManager：
  POST   /api/v1/Admin/fieldManager/<Entity>      创建字段
  GET    /api/v1/Metadata                         查已建字段（自定义字段自动加 c 前缀）
  POST   /api/v1/Admin/rebuild                    重建元数据使字段落库
不是 EntityManager/action/*（那些端点 404）。

字段清单外置在 config/guest_contact_fields.json，可按需修改后重跑。

用法：
  python crm_fields.py create            # 按默认 Contact 配置批量创建字段（幂等）+ rebuild + 扩展 MCP writeFields
  python crm_fields.py --config config/guest_account_fields.json create   # 客户 Account 配置
  python crm_fields.py list              # 列出目标实体已有自定义字段
  python crm_fields.py rebuild           # 仅重建元数据
  python crm_fields.py sync-wf           # 仅把字段同步进 Create/Update_<Entity> 的 writeFields
  python crm_fields.py layout            # 按配置重排编辑布局，让自定义字段出现在创建/编辑界面
  python crm_fields.py layout-reset      # 从备份恢复原布局

--config 可放在子命令前后；不传时沿用原 Contact 配置，保持旧调用兼容。

关键：EspoCRM 建了字段也不会自动显示在 create/detail 界面，必须写 layout。
"""
import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
CFG = SKILL / "config" / "guest_contact_fields.json"


def cname(name: str) -> str:
    """EspoCRM 自定义字段自动加 c 前缀：wechat -> cWechat。"""
    return "c" + name[0].upper() + name[1:]


def load_cfg(path=None):
    p = Path(path) if path else CFG
    return json.loads(p.read_text(encoding="utf-8"))


def admin():
    from crm_features import CrmAdmin
    return CrmAdmin()


def req(cli, path, method="GET", body=None):
    return cli.req(path, method, body)


def cmd_create(a):
    cli = admin()
    cfg = load_cfg(a.config)
    entity = cfg["entity"]
    _, meta = req(cli, "/api/v1/Metadata")
    existing = (meta.get("entityDefs") or {}).get(entity, {}).get("fields", {})
    added = skipped = failed = 0
    for f in cfg["fields"]:
        cn = cname(f["name"])
        if cn in existing:
            print(f"SKIP  {f['name']:<20} (已存在 {cn})")
            skipped += 1
            continue
        s, d = req(cli, f"/api/v1/Admin/fieldManager/{entity}", "POST", f)
        ok = s == 200
        print(f"{'OK  ' if ok else 'FAIL'} {f['name']:<20} -> HTTP {s}")
        added += ok
        failed += not ok
    print(f"\n新建 {added}，跳过 {skipped}，失败 {failed}")
    if failed:
        print("有失败项，未 rebuild；请排查后重跑。")
        return
    cmd_rebuild(a)
    cmd_sync_wf(a)


def cmd_rebuild(a):
    cli = admin()
    s, d = req(cli, "/api/v1/Admin/rebuild", "POST", {})
    print(f"REBUILD -> HTTP {s} {d}")


def cmd_list(a):
    cli = admin()
    cfg = load_cfg(a.config)
    entity = cfg["entity"]
    _, meta = req(cli, "/api/v1/Metadata")
    flds = (meta.get("entityDefs") or {}).get(entity, {}).get("fields", {})
    for f in cfg["fields"]:
        cn = cname(f["name"])
        got = flds.get(cn)
        print(f"  {cn:<22} {got.get('type') if got else 'MISSING':<10} {f['label']}")


def cmd_sync_wf(a):
    """把 systemFields + 自定义字段写进 Create/Update_<Entity> 的 writeFields。"""
    cli = admin()
    cfg = load_cfg(a.config)
    entity = cfg["entity"]
    wf_names = list(cfg["systemFields"]) + [cname(f["name"]) for f in cfg["fields"]]
    wf = [{"name": n} for n in wf_names]
    for typ in ("Create", "Update"):
        feat = next((x for x in cli.features()
                     if x["type"] == typ and (x.get("data") or {}).get("entityType") == entity), None)
        if not feat:
            print(f"WARN 未找到 {typ}/{entity} Feature，跳过")
            continue
        s, _ = cli.req(f"/api/v1/McpFeature/{feat['id']}", "PATCH",
                       {"data": {"entityType": entity, "writeFields": wf}})
        print(f"SYNC  {typ}/{entity} -> HTTP {s} ({len(wf)} 字段)")


def layout_names(lc):
    """支持单个 name（兼容旧配置）或多个 names。"""
    return lc.get("names") or [lc.get("name", "detail")]


def layout_backup_path(entity, lname="detail"):
    if lname == "detail":
        return SKILL / "config" / f"{entity.lower()}_layout_backup.json"
    return SKILL / "config" / f"{entity.lower()}_{lname}_layout_backup.json"


def cmd_layout(a):
    """按 config 的 layout.rows 重排一个或多个布局；重排前自动备份原布局。"""
    cli = admin()
    cfg = load_cfg(a.config)
    entity = cfg["entity"]
    lc = cfg.get("layout") or {}
    rows = lc.get("rows")
    if not rows:
        raise SystemExit("配置缺少 layout.rows")
    new = [{"rows": rows, "style": "default", "label": ""}]
    custom = [cname(f["name"]) for f in cfg["fields"]]
    for lname in layout_names(lc):
        path = f"/api/v1/{entity}/layout/{lname}"
        bp = layout_backup_path(entity, lname)
        s, old = req(cli, path)
        if s == 200 and not bp.exists():
            bp.write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"已备份原布局 {lname} -> {bp.name}")
        s, _ = req(cli, path, "PUT", new)
        print(f"PUT layout/{lname} -> HTTP {s}")
        _, got = req(cli, path)
        names = []
        for panel in got:
            for row in panel.get("rows", []):
                for cell in row:
                    if isinstance(cell, dict) and cell.get("name"):
                        names.append(cell["name"])
        missing = [k for k in custom if k not in names]
        removed = [k for k in lc.get("removeFromLayout", []) if k in names]
        print(f"  [{lname}] 自定义字段齐全:", not missing, "| 缺失:", missing or "无")
        print(f"  [{lname}] 应移除字段已清除:", not removed, "| 残留:", removed or "无")


def cmd_layout_reset(a):
    """从备份恢复原布局（支持多个布局）。"""
    cli = admin()
    cfg = load_cfg(a.config)
    entity = cfg["entity"]
    for lname in layout_names(cfg.get("layout") or {}):
        bp = layout_backup_path(entity, lname)
        if not bp.exists():
            print(f"WARN 无备份文件 {bp.name}，跳过 {lname}")
            continue
        old = json.loads(bp.read_text(encoding="utf-8"))
        s, _ = req(cli, f"/api/v1/{entity}/layout/{lname}", "PUT", old)
        print(f"恢复 layout/{lname} -> HTTP {s}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=str(CFG),
                   help="字段配置 JSON 路径；默认 config/guest_contact_fields.json")
    p.add_argument("action", choices=["create", "list", "rebuild", "sync-wf",
                                      "layout", "layout-reset"])
    a = p.parse_args()
    {"create": cmd_create, "list": cmd_list,
     "rebuild": cmd_rebuild, "sync-wf": cmd_sync_wf,
     "layout": cmd_layout, "layout-reset": cmd_layout_reset}[a.action](a)


if __name__ == "__main__":
    main()
