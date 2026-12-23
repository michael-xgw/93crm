#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一凭证加载：环境变量 > 技能根目录 .env。

所有脚本统一 import load_cred；禁止打印键值。
.env 已列入 .gitignore，绝不 push。
"""
import os
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
ENV_FILE = SKILL / ".env"


def load_cred() -> dict:
    vals = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    for k in list(vals) + [
        "CRM_ORIGIN", "CRM_MCP_PATH", "CRM_API_KEY",
        "CRM_ADMIN_USER", "CRM_ADMIN_PASS", "CRM_MCP_ENDPOINT", "CRM_API_ROLE_ID",
        "CRM_SHARED_PASSWORD",
    ]:
        if k in os.environ:
            vals[k] = os.environ[k]
    return vals
