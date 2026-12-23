"""待入库联系人列表管理：排除公众号/服务号/无记录/≤2条/CRM已有，持久化列表。

子命令：
  build   重建列表（从情报库 + CRM 查重），写入 pending_contacts.json
  list    列出待入库联系人（默认前 10 人，--limit / --offset 调整）
  done    把指定联系人标记为已入库（status=pending→done），--names 逗号分隔

依赖：wechat-intelligence-hub（情报库 radar.db + wechat-cli resolve-chat）、CRM 凭证。
默认列表路径：工作区 pending_contacts.json（--file 覆盖）。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import urllib.request
from pathlib import Path

DEFAULT_DB = "C:/Users/Administrator/.wechat-intelligence-hub/radar.db"
CLI = "C:/Users/Administrator/.codex/bin/rion-wechat-cli.cmd"
DEFAULT_FILE = "C:/Users/Administrator/WorkBuddy/2026-12-21-13-20-21/pending_contacts.json"
SYS = {"服务通知", "公众平台安全助手", "微信团队", "微信支付", "腾讯客服", "微信运动",
       "微信安全中心", "腾讯新闻", "微信广告助手", "微信读书", "微信游戏", "文件传输助手"}
SKIP_PREFIX = ("首映", "首映_")
SKIP_KEYWORD = ("小助手", "助手", "采购助手")
HELLO_PHRASES = ["你已添加了", "以上是打招呼", "刚刚把你添加到通讯录", "现在可以开始聊天",
                 "我是", "欢迎关注93号院博物馆", "邀请你加入群聊", "对方为企业微信用户", "了解到"]


def _crm_contacts():
    """从 CRM 取现有联系人 cWechat + lastName，用于查重（动态，不硬编码）。"""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from crm_features import load_cred
    c = load_cred()
    req = urllib.request.Request(
        c["CRM_ORIGIN"].rstrip("/") + "/api/v1/Contact?limit=300&select=id,lastName,cWechat",
        headers={"X-Api-Key": c["CRM_API_KEY"], "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read())
    wx = {x.get("cWechat") for x in d.get("list", []) if x.get("cWechat")}
    names = {x.get("lastName") for x in d.get("list", [])}
    return wx, names


def resolve(name):
    try:
        p = subprocess.run([CLI, "resolve-chat", name, "--limit", "5"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        d = json.loads(p.stdout)
        cands = d.get("data", {}).get("candidates", [])
        return cands[0] if cands else {}
    except Exception:
        return {}


def real_count(db, chat):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = c.execute("select content from messages where chat=?", (chat,)).fetchall()
    c.close()
    n = 0
    for (t,) in rows:
        t = t or ""
        if any(ph in t for ph in HELLO_PHRASES):
            continue
        if t.startswith("<msg") or t.startswith("<?xml"):
            continue
        n += 1
    return n


def build(args):
    crm_wx, crm_names = _crm_contacts()
    c = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    rows = c.execute("""select chat, count(*) n, max(time) last_t,
                        sum(case when source_file like '%@chatroom' then 1 else 0 end) grp
                        from messages group by chat having grp=0 order by last_t desc""").fetchall()
    pending, excluded = [], {"system": 0, "official": 0, "crm": 0, "few": 0, "prefix": 0}
    for r in rows:
        name = r["chat"]
        if name in SYS or any(kw in name for kw in SKIP_KEYWORD):
            excluded["system"] += 1; continue
        if name.startswith(SKIP_PREFIX):
            excluded["prefix"] += 1; continue
        if name in crm_names:
            excluded["crm"] += 1; continue
        cand = resolve(name)
        if cand.get("chat_type") == "official_account" or (cand.get("username") or "").startswith("gh_"):
            excluded["official"] += 1; continue
        rc = real_count(args.db, name)
        if rc <= 2:
            excluded["few"] += 1; continue
        alias = cand.get("alias") or cand.get("username")
        if alias in crm_wx:
            excluded["crm"] += 1; continue
        pending.append({"chat": name, "nick": cand.get("nick_name"), "wechat": alias,
                        "msg_count": r["n"], "real_count": rc,
                        "last_contact": r["last_t"][:16], "status": "pending"})
    out = {"generated": "2026-12-22", "total": len(pending), "excluded": excluded, "contacts": pending}
    Path(args.file).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"built {len(pending)} pending | excluded {excluded} -> {args.file}")


def load(args):
    p = Path(args.file)
    if not p.exists():
        raise SystemExit(f"列表文件不存在：{args.file}（先运行 build）")
    return json.loads(p.read_text(encoding="utf-8")), p


def list_contacts(args):
    d, _ = load(args)
    items = [x for x in d["contacts"] if x.get("status") == "pending"]
    sel = items[args.offset:args.offset + args.limit]
    print(f"待入库 {len(items)} 人（显示 {args.offset+1}-{args.offset+len(sel)}）：")
    for i, x in enumerate(sel, args.offset + 1):
        print(f"{i:2d}. {x['last_contact']} | {x['real_count']:4d}条 | {x.get('nick') or x['chat']} | {x['chat']}")


def mark_done(args):
    d, p = load(args)
    names = {n.strip() for n in args.names.split(",") if n.strip()}
    n = 0
    for x in d["contacts"]:
        if x["status"] == "pending" and (x["chat"] in names or x.get("nick") in names):
            x["status"] = "done"; n += 1
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"marked done {n} | remaining pending {sum(1 for x in d['contacts'] if x['status']=='pending')}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["build", "list", "done"])
    ap.add_argument("--file", default=DEFAULT_FILE)
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--limit", type=int, default=10, help="list 显示数量，默认 10")
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--names", default="", help="done：逗号分隔的会话名或昵称")
    args = ap.parse_args()
    {"build": build, "list": list_contacts, "done": mark_done}[args.cmd](args)


if __name__ == "__main__":
    main()
