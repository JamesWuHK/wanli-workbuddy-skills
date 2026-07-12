#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
会议术语表（glossary）后处理
===========================
针对粤语+英文会议里 ASR 把缩写逐字母读出 / 稳定听错的"高置信、低风险"模式，
做离线文本级校正。不改变声学识别结果，只规整已知术语写法，提升可读性。

- 数据源：glossary.json（用户可编辑，新增领域术语直接往里加）。
- 若 glossary.json 缺失，回退到脚本内置 BUILTIN 列表。
- 全部小写敏感（不 IGNORECASE），避免误伤正常英文词。
- 仅匹配拉丁字母拼写模式，不影响中文内容。

用法：
    from glossary import apply_glossary
    text, n = apply_glossary("we use p h p on the server")  # -> ("we use PHP on the server", 1)
"""
import os
import re
import json

BASE = os.path.dirname(os.path.abspath(__file__))
GLOSSARY_JSON = os.path.join(BASE, "glossary.json")

BUILTIN = [
    {"pattern": r"(?<![A-Za-z])p\s*h\s*h\s*p(?![A-Za-z])", "repl": "PHP", "desc": "PHP (ph h p)"},
    {"pattern": r"(?<![A-Za-z])p\s*h\s*p(?![A-Za-z])", "repl": "PHP", "desc": "PHP (p h p / php)"},
    {"pattern": r"(?<![A-Za-z])b\s*h\s*p(?![A-Za-z])", "repl": "PHP", "desc": "PHP (b h p)"},
    {"pattern": r"(?<![A-Za-z])p\s*h\s*b(?![A-Za-z])", "repl": "PHP", "desc": "PHP (p h b)"},
    {"pattern": r"(?<![A-Za-z])e\s*c\s*(two|2|to)(?![A-Za-z])", "repl": "EC2", "desc": "EC2"},
    {"pattern": r"(?<![A-Za-z])a\s*p\s*(i|l|e)(?![A-Za-z])", "repl": "API", "desc": "API"},
    {"pattern": r"(?<![A-Za-z])o\s*o\s*m(?![A-Za-z])", "repl": "OOM", "desc": "OOM (o o m)"},
    {"pattern": r"(?<![A-Za-z])oom(?![A-Za-z])", "repl": "OOM", "desc": "OOM (小写连写)"},
    {"pattern": r"(?<![A-Za-z])i\s*p(?![A-Za-z])", "repl": "IP", "desc": "IP"},
    {"pattern": r"(?<![A-Za-z])s\s*s\s*h(?![A-Za-z])", "repl": "SSH", "desc": "SSH"},
    {"pattern": r"(?<![A-Za-z])ssh(?![A-Za-z])", "repl": "SSH", "desc": "SSH (小写连写)"},
    {"pattern": r"(?<![A-Za-z])c\s*p\s*u(?![A-Za-z])", "repl": "CPU", "desc": "CPU"},
    {"pattern": r"(?<![A-Za-z])m\s*b(?![A-Za-z])", "repl": "MB", "desc": "MB"},
    {"pattern": r"(?<![A-Za-z])g\s*b(?![A-Za-z])", "repl": "GB", "desc": "GB"},
    {"pattern": r"(?<![A-Za-z])h\s*t\s*o\s*p(?![A-Za-z])", "repl": "htop", "desc": "htop"},
    {"pattern": r"(?<![A-Za-z])8\s*top(?![A-Za-z])", "repl": "htop", "desc": "htop (8 top)"},
    {"pattern": r"(?<![A-Za-z])eight\s*top(?![A-Za-z])", "repl": "htop", "desc": "htop (eight top)"},
    {"pattern": r"(?<![A-Za-z])a\s*t\s*o\s*p(?![A-Za-z])", "repl": "atop", "desc": "atop"},
    {"pattern": r"(?<![A-Za-z])a\s*talk\s+a\s*p\s*o\s*p(?![A-Za-z])", "repl": "atop", "desc": "atop (a talk a p o p)"},
    {"pattern": r"(?<![A-Za-z])ad\s*me(?![A-Za-z])", "repl": "admin", "desc": "admin (ad me)"},
    {"pattern": r"(?<![A-Za-z])a\s*d\s*m\s*e(?![A-Za-z])", "repl": "admin", "desc": "admin (a d m e)"},
    {"pattern": r"(?<![A-Za-z])at\s*面", "repl": "admin", "desc": "admin (at 面)"},
    {"pattern": r"(?<![A-Za-z])local\s+hole\s*s?(?![A-Za-z])", "repl": "localhost", "desc": "localhost (local holes)"},
    {"pattern": r"(?<![A-Za-z])mobile\s+a\s*(i|p\s*i)(?![A-Za-z])", "repl": "mobile API", "desc": "mobile API"},
    {"pattern": r"(?<![A-Za-z])auto\s+skin\s+group(?![A-Za-z])", "repl": "auto scaling group", "desc": "ASG (auto skin group)"},
    {"pattern": r"(?<![A-Za-z])auto\s+group(?![A-Za-z])", "repl": "auto scaling group", "desc": "ASG (auto group)"},
    {"pattern": r"(?<![A-Za-z])trouble\s*,\s*shooting(?![A-Za-z])", "repl": "troubleshooting", "desc": "合并 trouble, shooting"},
    {"pattern": r"(?<![A-Za-z])trouble\s+shooting(?![A-Za-z])", "repl": "troubleshooting", "desc": "合并 trouble shooting"},
]


def _load_rules():
    if os.path.isfile(GLOSSARY_JSON):
        try:
            data = json.load(open(GLOSSARY_JSON, encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except Exception:
            pass
    return BUILTIN


# 编译为正则（小写敏感，不用 IGNORECASE，避免误伤）
_RULES = []
for _d in _load_rules():
    _RULES.append((re.compile(_d["pattern"]), _d["repl"], _d.get("desc", "")))


def apply_glossary(text):
    """对文本应用术语表校正，返回 (校正后文本, 命中次数)。命中 0 时返回原文本。"""
    if not text:
        return text, 0
    n = 0
    for rx, repl, desc in _RULES:
        new, c = rx.subn(repl, text)
        if c:
            n += c
            text = new
    return text, n


if __name__ == "__main__":
    samples = [
        "我哋用 p h p 同 e c two 上面嘅 o o m",
        "嗰個 auto skin group 同 local holes 有問題",
        "用 mobile a i 查 admin 先",
        "h t o p 同 atop 都唔得",
        "PHP 同 API 已經啱咗",  # 已正确，不应被改
        "我喺 bloom 度見到 oom",  # bloom 不应被改；oom->OOM 应只改单词
    ]
    for s in samples:
        out, c = apply_glossary(s)
        print(f"[{c}] {s!r}\n    -> {out!r}")
