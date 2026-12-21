"""93crm daily sync from homepage GitHub repo.

- Runs at most once per day (state in config/.sync_state.json).
- Compares remote SKILL.md version with local; pulls only when remote is newer.
- Never overwrites config/credentials.env or config/api_accounts.json.
- Uses only Python stdlib; GitHub API via urllib (proxy env respected).
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.request
from datetime import date
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
STATE_PATH = SKILL_DIR / "config" / ".sync_state.json"
SKILL_MD = SKILL_DIR / "SKILL.md"
PROTECTED = {"config/credentials.env", "config/api_accounts.json"}


def homepage() -> str:
    text = SKILL_MD.read_text(encoding="utf-8")
    m = re.search(r"^homepage:\s*(.+?)\s*$", text, re.M)
    if not m:
        raise SystemExit("SKILL.md 缺少 homepage 字段")
    return m.group(1).rstrip("/")


def version(text: str) -> tuple[int, ...]:
    m = re.search(r"^version:\s*([0-9.]+)\s*$", text, re.M)
    if not m:
        raise SystemExit("SKILL.md 缺少 version 字段")
    return tuple(int(x) for x in m.group(1).split("."))


def api_get(url: str) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "93crm-sync",
            "Accept": "application/vnd.github+json",
            **({"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"} if os.environ.get("GITHUB_TOKEN") else {}),
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def repo_api(home: str) -> str:
    m = re.match(r"https?://github\.com/([^/]+)/([^/]+)/?$", home)
    if not m:
        raise SystemExit(f"无法解析 homepage: {home}")
    return f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}"


def decode_content(item: dict) -> bytes:
    if item.get("encoding") == "base64":
        return base64.b64decode(item["content"])
    return str(item.get("content", "")).encode("utf-8")


def main() -> None:
    today = date.today().isoformat()
    state = {}
    if STATE_PATH.exists():
        try:
            state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    if state.get("last_check") == today and not os.environ.get("SYNC_FORCE"):
        print(f"93crm sync: 今日已检查（{state.get('remote_version') or state.get('status')}），跳过。")
        return

    home = homepage()
    base = repo_api(home)
    try:
        remote_skill = api_get(f"{base}/contents/SKILL.md")
        remote_text = decode_content(remote_skill).decode("utf-8")
        rv = version(remote_text)
        lv = version(SKILL_MD.read_text(encoding="utf-8"))
        if rv <= lv:
            print(f"93crm sync: 已最新（本地 {'.'.join(map(str, lv))}，远端 {'.'.join(map(str, rv))}）。")
            STATE_PATH.write_text(json.dumps({
                "last_check": today, "status": "current", "local_version": ".".join(map(str, lv)),
                "remote_version": ".".join(map(str, rv)),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            return

        tree = api_get(f"{base}/git/trees/main?recursive=1")
        updated = []
        for node in tree.get("tree", []):
            if node.get("type") != "blob":
                continue
            rel = node["path"]
            if rel in PROTECTED or rel.startswith(".git") or "__pycache__" in rel or rel.endswith(".pyc"):
                continue
            item = api_get(f"{base}/contents/{rel}?ref=main")
            target = SKILL_DIR / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(decode_content(item))
            updated.append(rel)
        STATE_PATH.write_text(json.dumps({
            "last_check": today, "status": "updated", "local_version": ".".join(map(str, lv)),
            "remote_version": ".".join(map(str, rv)), "updated_files": updated,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"93crm sync: 已更新到 {'.'.join(map(str, rv))}，更新 {len(updated)} 个文件。")
    except Exception as exc:
        print(f"93crm sync: 检查失败（{type(exc).__name__}: {str(exc)[:120]}），继续使用本地版本。")
        STATE_PATH.write_text(json.dumps({
            "last_check": today, "status": "error", "error": str(exc)[:300],
        }, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
