#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ASR 校对扫描器（可复用版）
=======================
对 offline_transcribe.py 产出的 diarization.json 做客观缺陷扫描：
  1. 单字重复结巴 (同一汉字连续 >=3 次) —— 典型 ASR 重复伪影
  2. 语种标签 / 内容文字不匹配 (标签 en 但实际是中文；或反之)
  3. 英文缩写拼写不一致 (PHP / EC2 / OOM / API / IP / SSH / auto scaling group 等的多种错误拼法)
输出 flags.json + 控制台摘要。

用法: proofread_scan.py [<diarization.json>]   (缺省自动找 cwd 下 *.diarization.json)
注: ACRONYM_VARIANTS 是"云运维会议"的起手模板，遇到其他领域请自行增删。
"""
import sys, json, re, glob
from collections import defaultdict, Counter

SRC = sys.argv[1] if len(sys.argv) > 1 else None
if not SRC:
    cands = sorted(glob.glob("*.diarization.json"))
    if not cands:
        print("用法: proofread_scan.py <diarization.json>"); sys.exit(1)
    SRC = cands[0]
    print(f"[info] 未指定输入，自动选用 {SRC}")

d = json.load(open(SRC, encoding="utf-8"))
recs = d["records"]

CJK = re.compile(r"[\u3400-\u9fff]")
KANA = re.compile(r"[\u3040-\u30ff]")
LATIN = re.compile(r"[A-Za-z]")
CJK_RUN = re.compile(r"([\u3400-\u9fff])\1{2,}")   # 同字连续>=3
SPACED = re.compile(r"([A-Za-z])\s+([A-Za-z])\s+([A-Za-z])")

# 缩写变体 -> 规范（起手模板，按领域增删）
ACRONYM_VARIANTS = {
    "PHP": [r"p\s*h\s*p", r"ph\s*h\s*p", r"b\s*h\s*p", r"p\s*h\s*b", r"p\s*hp", r"ph\s*p\b", r"\bp\s*h\s*p\b"],
    "EC2": [r"e\s*c\s*two", r"e\s*c\s*诶\s*two", r"e\s*c\s*2"],
    "OOM": [r"o\s*m\b"],
    "API": [r"a\s*p\s*i\b"],
    "IP":  [r"\bi\s*p\b"],
    "SSH": [r"\bs\s*s\b"],
    "ASG": [r"auto\s*skin\s*group", r"auto\s*group"],
    "GCP": [r"c\s*c\s*p\b"],
    "IT":  [r"\bi\s*t\b"],
    "EP":  [r"\be\s*p\b"],
}
for k, pats in ACRONYM_VARIANTS.items():
    ACRONYM_VARIANTS[k] = [re.compile(p, re.IGNORECASE) for p in pats]

flags = []
def flag(seg, cat, detail, ctx=""):
    flags.append({"idx": seg["_i"], "start_ms": seg["start_ms"], "end_ms": seg["end_ms"],
                  "speaker": seg["speaker"], "lang": seg["lang"], "cat": cat,
                  "detail": detail, "text": seg["text"], "ctx": ctx})

for i, r in enumerate(recs):
    r["_i"] = i

# 1. 重复结巴
stutter_count = 0
for r in recs:
    runs = CJK_RUN.findall(r["text"])
    if runs:
        stutter_count += 1
        flag(r, "repetition_stutter", "连续重复汉字: " + "、".join(f"「{c*3}…」" for c in set(runs)), ctx=r["text"][:120])

# 2. 语种 / 文字不匹配
mismatch_en_under_cjk = mismatch_cjk_under_en = 0
for r in recs:
    cjk = len(CJK.findall(r["text"])); kana = len(KANA.findall(r["text"])); lat = len(LATIN.findall(r["text"]))
    script_cjk = cjk + kana
    if r["lang"] == "en":
        if script_cjk > lat and script_cjk >= 4:
            mismatch_cjk_under_en += 1
            flag(r, "lang_mismatch", f"标签=英文 但内容以中文为主 (中{script_cjk}/英{lat})，疑似语种误判/粤语被错读", ctx=r["text"][:120])
    else:
        if lat > 3 * max(script_cjk, 1) and lat >= 12:
            mismatch_en_under_cjk += 1
            flag(r, "lang_mismatch", f"标签={r['lang']} 但内容以英文为主 (中{script_cjk}/英{lat})，重度代码切换/标签偏差", ctx=r["text"][:160])

# 3. 缩写拼写不一致（仅统计，不强制替换）
acro_seen = defaultdict(list)
for r in recs:
    for canon, pats in ACRONYM_VARIANTS.items():
        for p in pats:
            for m in p.finditer(r["text"]):
                raw = m.group(0); norm = re.sub(r"\s+", "", raw).replace("诶", "")
                acro_seen[canon].append((r["_i"], raw.strip(), canon.lower() if norm.lower() == canon.lower() else norm.lower()))
acro_summary = {c: {"total": len(v), "variants": dict(Counter(x[1] for x in v))} for c, v in acro_seen.items()}

out = {"source": SRC, "n_records": len(recs),
       "stutter_segments": stutter_count,
       "lang_mismatch_en_under_cjk": mismatch_cjk_under_en,
       "lang_mismatch_cjk_under_en": mismatch_cjk_under_en,
       "acronym_variant_summary": acro_summary, "flags": flags}
json.dump(out, open("flags.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

print(f"源: {SRC}  总话语数: {len(recs)}")
print(f"[1] 重复结巴片段: {stutter_count}")
print(f"[2] 语种误配(标en实中): {mismatch_cjk_under_en}  (标中实英): {mismatch_en_under_cjk}")
print(f"[3] 缩写拼法种类:")
for canon, info in acro_summary.items():
    print(f"    {canon}: 共{info['total']}次, 拼法={info['variants']}")
print(f"\nflags 总数: {len(flags)} -> flags.json")
