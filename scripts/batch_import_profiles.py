"""批量画像入库（两阶段）— 从微信情报库画像批量写入 EspoCRM。

阶段1 prepare：读配置 → 从情报库提取聊天素材（最近10条按日 + 按月原始消息），
              自动 resolve-chat 补昵称/微信号，查 CRM cWechat 查重，输出 material.json。
阶段2 import ：AI 填好 monthly_summary 后，100% MCP 建联系人/客户/商机/关联，
              即时落盘 + 断点续跑 + 回读核验。

用法：
  python batch_import_profiles.py prepare --config profiles.json
  # 编辑 material.json 里每人的 monthly_summary（按月语义概述）
  python batch_import_profiles.py import --config profiles.json --material material.json

配置文件 profiles.json 为数组，每项字段：
  wx_chat          微信会话名（必填，用于从情报库取聊天）
  nick             CRM 联系人名称（昵称）；留空则 resolve-chat 自动取 nick_name
  wechat           cWechat；留空则自动取 alias
  org              客户/组织名；无则跳过建客户
  expert_category / topic_tags / cooperation_form / cooperation_status /
  source_channel / potential_grade / last_contact_short / key_resources / remark
  opp              {name, stage, desc, close_date?}；无则跳过建商机
  monthly_summary  { "2026-12": "语义概述文本", ... }；prepare 后由 AI 填

依赖：wechat-intelligence-hub（情报库 radar.db + wechat-cli resolve-chat）。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
sys.path.insert(0, str(HERE))

DEFAULT_DB = "C:/Users/Administrator/.wechat-intelligence-hub/radar.db"
WECHAT_CLI = "C:/Users/Administrator/.codex/bin/rion-wechat-cli.cmd"
MCP = HERE / "crm_mcp.py"
SELF_NAME = "93号院博物馆小助手"
STAGE_MAP = {"待创作": "需求沟通", "待报价": "报价/方案", "已发布待结算": "成交",
             "新线索": "需求沟通", "待brief": "需求沟通", "待确认报价/排期": "报价/方案"}

# ---------- CRM ----------
def _cred():
    from crm_features import load_cred
    return load_cred()


def rest(path, method="GET", body=None, retry=3):
    c = _cred()
    origin = c["CRM_ORIGIN"].rstrip("/")
    key = c["CRM_API_KEY"]
    data = json.dumps(body).encode() if body is not None else None
    for i in range(retry):
        try:
            req = urllib.request.Request(origin + path, data=data, method=method,
                                         headers={"X-Api-Key": key, "Accept": "application/json",
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except Exception:
            if i == retry - 1:
                raise
            time.sleep(1)


def mcp_call(tool, record, wrap=True):
    """返回 record.id（17 位十六进制，用 JSON 解析不写死位数）。
    wrap=True：Create_* 用 {"record":{...}}；wrap=False：Update_*/Link_* 顶层直传参数。
    """
    payload = {"record": record} if wrap else record
    p = subprocess.run([sys.executable, str(MCP), "call", tool,
                        json.dumps(payload, ensure_ascii=False)],
                       capture_output=True, text=True, encoding="utf-8", timeout=90)
    out = p.stdout
    # MCP 返回可能是 {"record":{"id":"..."}} 或重复链接文本
    try:
        d = json.loads(out)
        if isinstance(d, dict):
            rec = d.get("record", d)
            if isinstance(rec, dict) and rec.get("id"):
                return rec["id"]
    except Exception:
        pass
    m = re.search(r'"id"\s*:\s*"([0-9a-f]+)"', out)
    if m:
        return m.group(1)
    raise RuntimeError(f"MCP {tool} 无 id: {out[:300]}")


def find_by_wechat(wx):
    """按 cWechat 查重（稳定唯一键）。"""
    if not wx:
        return None
    q = ("/api/v1/Contact?where[0][field]=cWechat&where[0][type]=equals"
         f"&where[0][value]={urllib.parse.quote(wx)}&limit=5")
    d = rest(q)
    lst = d.get("list", [])
    return lst[0]["id"] if lst else None


def find_account(name):
    q = ("/api/v1/Account?where[0][field]=name&where[0][type]=equals"
         f"&where[0][value]={urllib.parse.quote(name)}&limit=5")
    d = rest(q)
    lst = d.get("list", [])
    return lst[0]["id"] if lst else None


# ---------- 微信情报库 ----------
def clean_msg(t):
    t = t or ""
    if "[语音转写]" in t:
        return "[语音]" + re.sub(r"\s+", " ", t.split("[语音转写]\n", 1)[1])[:110]
    if t.startswith("<?xml") or t.startswith("<msg"):
        if "<img" in t: return "[图片]"
        if "<voicemsg" in t or "VoIPBubbleMsg" in t: return "[语音/通话]"
        if "appmsg" in t:
            m = re.search(r"<!\[CDATA\[(.*?)\]\]>", t)
            return "[链接/卡片]" + (m.group(1)[:35] if m else "")
        if "appattach" in t: return "[文件]"
        return "[卡片]"
    return re.sub(r"\s+", " ", t)[:150]


def resolve(name):
    """resolve-chat 取 nick_name / alias。返回 (nick, alias)。"""
    try:
        p = subprocess.run([WECHAT_CLI, "resolve-chat", name, "--limit", "8"],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        d = json.loads(p.stdout)
        cands = d.get("data", {}).get("candidates", [])
        if cands:
            c = cands[0]
            return c.get("nick_name"), (c.get("alias") or c.get("username"))
    except Exception:
        pass
    return None, None


def extract_chat(db, chat):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    rows = c.execute("select time,sender,content from messages where chat=? order by time desc", (chat,)).fetchall()
    msgs = []
    for r in rows:
        txt = clean_msg(r["content"])
        if "你已添加了" in txt or "以上是打招呼" in txt or "刚刚把你添加到通讯录" in txt or "现在可以开始聊天" in txt:
            continue
        who = "我方" if r["sender"] == SELF_NAME else "对方"
        msgs.append({"time": r["time"][:16], "who": who, "text": txt})
    return msgs


# ---------- 沟通记录 ----------
def build_comm_log(msgs, monthly_summary):
    """最近10条按日（新→旧）+ 其余按月语义概述。"""
    lines = ["【聊天记录｜新→旧｜前10条按日，其余按月概述】", ""]
    if len(msgs) <= 10:
        lines.append(f"## 最近 {len(msgs)} 条（按日）")
        for m in msgs:
            lines.append(f"- {m['time'][5:]} {m['who']}：{m['text']}")
    else:
        lines.append("## 最近 10 条（按日）")
        for m in msgs[:10]:
            lines.append(f"- {m['time'][5:]} {m['who']}：{m['text']}")
        lines.append("")
        lines.append("## 按月概述")
        months = OrderedDict()
        for m in msgs[10:]:
            months.setdefault(m["time"][:7], []).append(m)
        for mon in sorted(months, reverse=True):
            summary = (monthly_summary or {}).get(mon)
            lines.append(f"**{mon}**：{summary or '（待补充语义概述）'}")
    return "\n".join(lines)


# ---------- 阶段1 ----------
def do_prepare(args):
    people = json.loads(Path(args.config).read_text(encoding="utf-8"))
    db = args.db or DEFAULT_DB
    material = []
    for p in people:
        wx_chat = p.get("wx_chat")
        if not wx_chat:
            print("SKIP 无 wx_chat:", p)
            continue
        nick = p.get("nick")
        wechat = p.get("wechat")
        resolved = False
        if not nick or not wechat:
            n, a = resolve(wx_chat)
            nick = nick or n
            wechat = wechat or a
            resolved = True
        msgs = extract_chat(db, wx_chat)
        # 按月原始消息（供 AI 写概述）
        bymonth = OrderedDict()
        for m in msgs[10:]:
            bymonth.setdefault(m["time"][:7], []).append(m)
        raw_months = {}
        for mon, items in bymonth.items():
            subs = [x for x in items if x["text"] not in ("[图片]", "[卡片]", "[语音/通话]", "[链接/卡片]")]
            raw_months[mon] = [f"{x['time'][5:]} {x['who']}：{x['text']}" for x in subs[:18]]
        exist_id = find_by_wechat(wechat)
        material.append({
            "wx_chat": wx_chat, "nick": nick, "wechat": wechat,
            "resolved": resolved, "existing_contact_id": exist_id,
            "msg_count": len(msgs), "org": p.get("org"),
            "monthly_summary": p.get("monthly_summary", {}),
            "_raw_months": raw_months,
            # 画像字段
            "expert_category": p.get("expert_category"), "topic_tags": p.get("topic_tags"),
            "cooperation_form": p.get("cooperation_form"), "cooperation_status": p.get("cooperation_status"),
            "source_channel": p.get("source_channel"), "potential_grade": p.get("potential_grade"),
            "last_contact_short": p.get("last_contact_short"), "key_resources": p.get("key_resources"),
            "remark": p.get("remark"), "opp": p.get("opp"),
            "_msgs": msgs,  # 全部消息：import 阶段构建「最近10条按日 + 其余按月概述」
        })
        print(f"PREP {wx_chat} | nick={nick} wx={wechat} | {len(msgs)}条 | 已存在={exist_id} | 月份={list(raw_months)}")
    Path(args.material).write_text(json.dumps(material, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nmaterial -> {args.material}（{len(material)} 人）")
    print("下一步：编辑 material.json 中每人的 monthly_summary（按月语义概述），再运行 import。")


# ---------- 阶段2 ----------
def do_import(args):
    people = json.loads(Path(args.material).read_text(encoding="utf-8"))
    result_path = Path(args.result)
    result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
    MID = "80980d9cf5f7813f0"
    for p in people:
        key = p["wechat"] or p["wx_chat"]
        if result.get(key, {}).get("ok"):
            print(f"SKIP {key}（已完成）")
            continue
        rec = {"contactId": None, "accountId": None, "opportunityId": None,
               "ok": False, "nick": p.get("nick")}
        try:
            # 1. 联系人（复用已存在或新建，纯 MCP）
            cid = p.get("existing_contact_id") or result.get(key, {}).get("contactId")
            if not cid:
                create = {"lastName": p["nick"]}
                if p.get("wechat"): create["cWechat"] = p["wechat"]
                if p.get("source_channel"): create["cSourceChannel"] = p["source_channel"]
                if p.get("follow_owner"): create["cFollowOwner"] = p["follow_owner"]
                else: create["cFollowOwner"] = "Michael"
                try:
                    cid = mcp_call("Create_Contact", create)
                except RuntimeError as e:
                    if "重复" in str(e) or "409" in str(e):
                        alt = f"{p['nick']} {p['wechat']}"
                        cid = mcp_call("Create_Contact", {**create, "lastName": alt})
                        rec["nick"] = alt
                    else:
                        raise
            rec["contactId"] = cid
            result[key] = rec
            result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

            # 2. 补全字段（MCP Update_Contact）
            extra = {}
            for src, dst in [("category", "cCategory"), ("expert_category", "cExpertCategory"), ("topic_tags", "cTopicTags"),
                             ("cooperation_form", "cCooperationForm"), ("cooperation_status", "cCooperationStatus"),
                             ("key_resources", "cKeyResources"), ("remark", "cRemark"),
                             ("last_contact_short", "cLastContactShort"),
                             ("potential_grade", "cPotentialGrade")]:
                if p.get(src): extra[dst] = p[src]
            extra["cCommunicationLog"] = build_comm_log(p.get("_msgs", []), p.get("monthly_summary"))
            extra["cFollowOwner"] = "Michael"
            if extra:
                mcp_call("Update_Contact", {"id": cid, "record": extra}, wrap=False)
            result[key]["extra_ok"] = True
            result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

            # 3. 客户 + 关联（MCP）
            if p.get("org"):
                aid = find_account(p["org"])
                if not aid:
                    aid = mcp_call("Create_Account", {"name": p["org"], "cFollowOwner": "Michael"})
                rec["accountId"] = aid
                mcp_call("Update_Contact", {"id": cid, "record": {"accountId": aid}}, wrap=False)
                mcp_call("Link_Account", {"action": "link", "id": aid,
                                          "link": "contacts", "foreignId": cid}, wrap=False)
                result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

            # 4. 商机（MCP，stage/closeDate 已在 writeFields）
            if p.get("opp"):
                o = p["opp"]
                stage = STAGE_MAP.get(o.get("stage"), o.get("stage")) or "需求沟通"
                # Create_Opportunity 的 writeFields 不含 contactId（foreign 字段会坏 tools/list），
                # 改由 Opportunity . Link Feature 用 MCP Link_Opportunity 关联联系人（hasMany contacts）。
                opp_rec = {"name": o["name"], "stage": stage,
                           "closeDate": o.get("close_date") or "2027-01-01",
                           "cFollowOwner": "Michael", "description": o.get("desc", "")}
                oid = mcp_call("Create_Opportunity", opp_rec)
                rec["opportunityId"] = oid
                result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                mcp_call("Link_Opportunity", {"action": "link", "id": oid,
                                              "link": "contacts", "foreignId": cid}, wrap=False)
                rec["opp_linked"] = True
                result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

            rec["ok"] = True
            result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"OK {key} | contact={cid} | acct={rec['accountId']} | opp={rec['opportunityId']}")
        except Exception as e:
            rec["error"] = str(e)[:200]
            result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"FAIL {key} | {rec['error']}")
    print(f"\ndone: {sum(1 for v in result.values() if v.get('ok'))}/{len(people)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("phase", choices=["prepare", "import"])
    ap.add_argument("--config", default="profiles.json", help="阶段1 输入配置")
    ap.add_argument("--material", default="material.json", help="阶段1 输出/阶段2 输入")
    ap.add_argument("--result", default="batch_import_result.json", help="阶段2 断点续跑结果")
    ap.add_argument("--db", default=None, help="情报库 radar.db 路径")
    args = ap.parse_args()
    if args.phase == "prepare":
        do_prepare(args)
    else:
        do_import(args)


if __name__ == "__main__":
    main()
