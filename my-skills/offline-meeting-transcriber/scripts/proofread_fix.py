#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
应用高置信度校对修正（可复用版）
==============================
仅应用【高置信度】修正 + 缩写规范化；中等/低置信度的疑似错误只写入报告，不自动改，避免误改。
FIXES 字典是"云运维会议"的起手 cookbook（均经独立重解码佐证 / 领域确定性高）。
遇到新会议，先跑 proofread_scan.py + proofread_redecode.py，按 redecode.json 的对照证据
增删 FIXES，再运行本脚本。

用法: proofread_fix.py [<input.json>] [<output.json>]
  缺省: input=首个 *.diarization.json，output=records_fixed.json
"""
import sys, json, re, glob
from collections import defaultdict

if len(sys.argv) > 1:
    IN = sys.argv[1]
else:
    c = sorted(glob.glob("*.diarization.json"))
    IN = c[0] if c else "real_meeting.wav.diarization.json"
OUT = sys.argv[2] if len(sys.argv) > 2 else "records_fixed.json"

d = json.load(open(IN, encoding="utf-8"))
recs = d["records"]
LANG_MAP = {"yue": "粤语", "zh": "普通话", "en": "英文", "ja": "日文", "ko": "韩文", "auto": "自动", "unk": "未知"}

# 缩写逐字母读出 -> 规范大写
def collapse_acro(t):
    t = re.sub(r"\bp\s*h\s*p\b", "PHP", t, flags=re.I)
    t = re.sub(r"\bph\s*h\s*p\b", "PHP", t, flags=re.I)
    t = re.sub(r"\bb\s*h\s*p\b", "PHP", t, flags=re.I)
    t = re.sub(r"\bp\s*h\s*b\b", "PHP", t, flags=re.I)
    t = re.sub(r"\bp\s*hp\b", "PHP", t, flags=re.I)
    t = re.sub(r"\bph\s*p\b", "PHP", t, flags=re.I)
    t = re.sub(r"\be\s*c\s*two\b", "EC2", t, flags=re.I)
    t = re.sub(r"\be\s*c\s*诶\s*two\b", "EC2", t, flags=re.I)
    t = re.sub(r"\be\s*c\s*2\b", "EC2", t, flags=re.I)
    t = re.sub(r"\bo\s*m\b", "OOM", t, flags=re.I)
    t = re.sub(r"\bom\b", "OOM", t, flags=re.I)
    t = re.sub(r"\ba\s*p\s*i\b", "API", t, flags=re.I)
    t = re.sub(r"\bi\s*p\b", "IP", t, flags=re.I)
    t = re.sub(r"\bs\s*s\b", "SSH", t, flags=re.I)
    t = re.sub(r"\bc\s*c\s*p\b", "GCP", t, flags=re.I)   # 注：可能 CCP，报告标注
    t = re.sub(r"\bi\s*t\b", "IT", t, flags=re.I)
    t = re.sub(r"\be\s*p\b", "EP", t, flags=re.I)
    return t

# 高置信度逐词修正（按新会议增删；务必有重解码佐证或领域确定性高）
FIXES = [
    ("auto skin group", "auto scaling group"),
    ("auto group", "auto scaling group"),
    ("发身", "發生"),            # 孤立解码直接给出"发生"
    ("商发", "server"),
    ("即上商", "server"),        # 孤立解码给出 server
    ("ad me", "admin"),          # 孤立解码给出 admin
    ("at面", "admin"),
    ("op时", "ops"),
    ("铺柜", "process"),
    ("巴士人", "baseline"),
    ("佳line", "timeline"),
    ("local holes", "localhost"),
    ("list time", "last time"),
    (" era", " error"),
    (" a r ", " error "),
    ("ava", "average"),
    ("extent check", "health check"),
    ("a talk a p o p", "atop"),
    ("eight top", "htop"),
    (" four", " for"),           # 孤立解码证实为 for（非 top）
    ("check步 shooting", "trouble shooting"),
    ("lock烟", "lock in"),
    ("carryary", "carry"),
    ("mobile a i", "mobile API"),
    ("零零零零", "00:00"),
    ("六六六点半", "六点半"),
    ("一为垂垂垂垂垂上落去", "因为一路上落去"),
]

def apply_fixes(t):
    for a, b in FIXES:
        if a in t:
            t = t.replace(a, b)
    return t

new_recs = []
for r in recs:
    t = collapse_acro(r["text"]); t = apply_fixes(t)
    new_recs.append({**r, "text": t})

changed = sum(1 for a, b in zip(recs, new_recs) if a["text"] != b["text"])
out = dict(d); out["records"] = new_recs
json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"应用高置信修正 + 缩写规范，共改动 {changed}/{len(recs)} 段 -> {OUT}")
