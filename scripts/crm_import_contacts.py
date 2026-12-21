#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把嘉宾信息库 CSV 批量导入 EspoCRM 联系人。

规则：
- 字段一一对应优先；无对应列时“就近”落入最相近字段并在值前加标签。
- 枚举 / 多选字段遇到 CSV 新值时，自动扩展字段 options 后 rebuild。
- 单位/机构自动建 Account 并写入 accountId（CSV 中机构为空则跳过）。
- 按姓名查重；已存在则跳过，可重复运行。

用法：
  python crm_import_contacts.py --csv D:/副本嘉宾信息库模板.csv --dry-run
  python crm_import_contacts.py --csv D:/副本嘉宾信息库模板.csv
"""
import argparse
import csv
import json
import re
import subprocess
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
from crm_features import CrmAdmin  # noqa: E402

HEADER_ROW = 1  # 第 0 行是标题“93号院博物馆嘉宾列表”

# CSV 列索引 -> Contact 字段
FIELD_MAP = {
    0: "lastName",          # 姓名
    1: "cSalutationCn",     # 称谓/头衔
    2: "cWechat",           # 微信
    3: "phoneNumber",       # 手机
    6: "cExpertCategory",   # 专家分类
    7: "description",       # 简介/资料链接
    15: "cTopicTags",       # 主题标签
    17: "cPotentialGrade",  # 合作潜力评级
    18: "cCooperationStatus",  # 当前合作状态
    19: "cAddressCn",       # 邮箱列实为地址，就近写入地址
    20: "cFollowOwner",     # 跟进负责人
}

ORG_COL = 4          # 单位/机构
TITLE_COL = 5        # 职务/专业身份（无 Account 时 title 不可写，落备注）
REFERRER_COL = 8     # 引荐人
REFERRER_ORG_COL = 9 # 引荐人机构
SOURCE_COL = 10      # 信息来源渠道 -> cSourceChannel
FORM_COL = 16        # 适配活动方向 -> cCooperationForm (multiEnum)
KEY_COL = 13         # 核心资源/作品 -> cKeyResources
PROVIDE_COL = 14     # 可提供内容 -> cKeyResources（就近，加标签）
REMARK_COLS = [
    (5, "职务/专业身份"),  # Contact.title 是 notStorable 的账户角色，无 Account 时写不进，就近落备注
    (11, "首次接触活动"),
    (12, "是否往期来宾"),
    (21, "下次跟进日期"),
    (23, "内部备注"),
    (24, "公开备注"),
]

ENUM_FIELDS = {"cSourceChannel", "cPotentialGrade", "cCooperationStatus"}
MULTI_FIELDS = {"cCooperationForm"}


def read_rows(path):
    for enc in ("gb18030", "utf-8-sig", "utf-8"):
        try:
            with open(path, encoding=enc, newline="") as f:
                rows = list(csv.reader(f))
            return rows
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"无法解码 CSV: {path}")


def get(row, i):
    return row[i].strip() if i < len(row) else ""


def split_values(text):
    return [x.strip() for x in re.split(r"[、,，;；]", text) if x.strip()]


def mcp(tool, args):
    p = subprocess.run(
        [sys.executable, str(SKILL / "scripts" / "crm_mcp.py"), "call", tool,
         json.dumps(args, ensure_ascii=False)],
        cwd=SKILL, capture_output=True, text=True, encoding="utf-8",
    )
    if p.returncode != 0:
        raise RuntimeError(f"{tool} 失败: {p.stderr.strip()[:300]}")
    out = p.stdout.strip()
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        raise RuntimeError(f"{tool} 返回非 JSON: {out[:300]}")


def ensure_options(cli, field, values, added):
    """枚举/多选字段缺值则扩 options；返回是否需要 rebuild。"""
    if not values:
        return False
    s, f = cli.req(f"/api/v1/Admin/fieldManager/Contact/{field}")
    if s != 200:
        raise RuntimeError(f"读取字段 {field} 失败 HTTP {s}")
    opts = list(f.get("options") or [])
    new = [v for v in values if v and v not in opts]
    if not new:
        return False
    body = {"type": f["type"], "options": opts + new, "label": f.get("label", field)}
    if f.get("storeArrayValues"):
        body["storeArrayValues"] = True
    s, _ = cli.req(f"/api/v1/Admin/fieldManager/Contact/{field}", "PUT", body)
    if s != 200:
        raise RuntimeError(f"扩展 {field} 选项失败 HTTP {s}")
    added.append(f"{field}: +{'/'.join(new)}")
    return True


def build_record(row):
    rec = {}
    for idx, field in FIELD_MAP.items():
        v = get(row, idx)
        if v:
            rec[field] = v

    referrer = " / ".join(x for x in [get(row, REFERRER_COL), get(row, REFERRER_ORG_COL)] if x)
    if referrer:
        rec["cReferralInfo"] = referrer

    src = get(row, SOURCE_COL)
    if src:
        rec["cSourceChannel"] = src

    forms = split_values(get(row, FORM_COL))
    if forms:
        rec["cCooperationForm"] = forms

    key_parts = [x for x in [get(row, KEY_COL)] if x]
    provide = get(row, PROVIDE_COL)
    if provide:
        key_parts.append(f"可提供内容：{provide}")
    if key_parts:
        rec["cKeyResources"] = "\n".join(key_parts)

    remark_parts = [f"{label}：{get(row, idx)}" for idx, label in REMARK_COLS if get(row, idx)]
    if remark_parts:
        rec["cRemark"] = "\n".join(remark_parts)

    org = get(row, ORG_COL)
    return rec, org, get(row, TITLE_COL)


def find_existing(tool, text):
    res = mcp(tool, {"textFilter": text})
    return res.get("records") or []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True, help="嘉宾信息库 CSV 路径")
    ap.add_argument("--dry-run", action="store_true", help="只打印映射，不写入")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 条数据行")
    a = ap.parse_args()

    rows = read_rows(a.csv)
    data = [r for r in rows[HEADER_ROW + 1:] if get(r, 0)]
    if a.limit:
        data = data[:a.limit]

    # 先收集枚举值，一次性扩展 options
    cli = None if a.dry_run else CrmAdmin()
    collected = {"cSourceChannel": [], "cCooperationForm": [],
                 "cPotentialGrade": [], "cCooperationStatus": []}
    built = []
    for row in data:
        rec, org, title = build_record(row)
        built.append((rec, org, title))
        for f in ENUM_FIELDS | MULTI_FIELDS:
            v = rec.get(f)
            if isinstance(v, list):
                collected[f].extend(v)
            elif v:
                collected[f].append(v)

    added = []
    if not a.dry_run:
        changed = False
        for f, vals in collected.items():
            # 去重
            uniq = list(dict.fromkeys(vals))
            changed |= ensure_options(cli, f, uniq, added)
        if changed:
            s, d = cli.req("/api/v1/Admin/rebuild", "POST", {})
            print(f"REBUILD -> HTTP {s} {d}")
        for x in added:
            print(f"EXPAND {x}")

    # 机构 -> Account
    org_ids = {}
    orgs = sorted({org for _, org, _ in built if org})
    for org in orgs:
        if a.dry_run:
            org_ids[org] = "(dry-run)"
            continue
        found = find_existing("Find_Account", org)
        if found:
            org_ids[org] = found[0].get("id")
            print(f"ACCOUNT SKIP {org}")
            continue
        res = mcp("Create_Account", {"record": {"name": org}})
        org_ids[org] = res.get("record", {}).get("id")
        print(f"ACCOUNT CREATE {org} -> {org_ids[org]}")

    created = skipped = failed = 0
    for rec, org, title in built:
        name = rec.get("lastName", "")
        if org and org_ids.get(org):
            rec["accountId"] = org_ids[org]
            if title:
                rec["title"] = title  # 仅关联账户时可写（账户角色）
        if a.dry_run:
            print(f"DRY {name}: {json.dumps(rec, ensure_ascii=False)}")
            continue
        found = find_existing("Find_Contact", name)
        if found:
            skipped += 1
            print(f"SKIP {name} (已存在)")
            continue
        try:
            res = mcp("Create_Contact", {"record": rec})
            created += 1
            print(f"CREATE {name} -> {res.get('record', {}).get('id')}")
        except Exception as e:
            failed += 1
            print(f"FAIL {name}: {str(e)[:200]}")

    print(f"\n合计 {len(built)} | 新建 {created} | 跳过 {skipped} | 失败 {failed}"
          + ("（dry-run）" if a.dry_run else ""))


if __name__ == "__main__":
    main()
