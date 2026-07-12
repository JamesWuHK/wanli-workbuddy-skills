#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成【最终版】会议纪要（可复用版）
==============================
读取已纠错 + 已加标点的数据 (records_fixed.punc.json 或任意 *.punc.json)，
对 ct-punc 在英文复合词中间误插的逗号做"重新合并"，再按统一版式输出 md。

用法: finalize_md.py [<input.punc.json>] [<output.md>]
"""
import sys, json, re
from collections import defaultdict

IN = sys.argv[1] if len(sys.argv) > 1 else "records_fixed.punc.json"
OUT = sys.argv[2] if len(sys.argv) > 2 else "real_meeting_minutes_最终版.md"
LANG_MAP = {"yue": "粤语", "zh": "普通话", "en": "英文", "ja": "日文", "ko": "韩文", "auto": "自动", "unk": "未知"}

# ct-punc 会在这些英文复合词中间误插逗号/空格，重新合并
REJOIN = [
    (r"trouble[,， ]+shooting", "trouble shooting"),
    (r"health[,， ]+check", "health check"),
    (r"auto[,， ]+scaling[,， ]+group", "auto scaling group"),
    (r"mobile[,， ]+API", "mobile API"),
    (r"lock[,， ]+in", "lock in"),
    (r"h[,， ]?top", "htop"),
    (r"e[,， ]?c[,， ]?two", "EC2"),
    (r"(\d)\s*:\s*(\d)", r"\1:\2"),   # 时间戳被插空格：00 : 44 -> 00:44
]
def rejoin(t):
    for pat, rep in REJOIN:
        t = re.sub(pat, rep, t, flags=re.I)
    return t

d = json.load(open(IN, encoding="utf-8"))
recs = d["records"]
n_fix = 0
for r in recs:
    new = rejoin(r["text"])
    if new != r["text"]:
        n_fix += 1
    r["text"] = new
print(f"[rejoin] 重新合并被逗号拆开的复合词：{n_fix} 段")

by_spk = defaultdict(list); sdur = defaultdict(float); slang = defaultdict(lambda: defaultdict(int))
for r in recs:
    by_spk[r["speaker"]].append(r)
    sdur[r["speaker"]] += (r["end_ms"] - r["start_ms"]) / 1000.0
    slang[r["speaker"]][r["lang"]] += 1
total = sum((r["end_ms"] - r["start_ms"]) for r in recs) / 1000.0
n_spk = len(by_spk)

md = []
md.append("# 会议录音转写纪要【最终版 · 已纠错 + 已加标点】\n")
md.append(f"> 来源：会议录音（约 {total/60:.1f} 分钟，自动识别语种）")
md.append("> 引擎：SenseVoiceSmall + fsmn-vad + ECAPA-TDNN + ct-punc @ Apple Silicon，全程离线")
md.append("> 版本说明：原始离线转写 → 高置信修正（缩写规范化 + 同音/术语错读修正，均经独立重解码佐证）→ 机器标点 → 复合词合并。")
md.append("> 中低置信疑似错误需人工听音确认，未自动改写。\n")

md.append("## 一、基本信息\n")
md.append(f"- 总时长：约 {total/60:.1f} 分钟（{total:.0f} 秒）")
md.append(f"- 转写话语数：{len(recs)} 段")
md.append(f"- 识别说话人：{n_spk} 位")
md.append("- 说话人概览：")
for sp in sorted(by_spk):
    langs = "、".join(f"{LANG_MAP.get(l,l)}{c}段" for l, c in slang[sp].items())
    md.append(f"  - {sp}：{sdur[sp]/60:.1f} 分钟，{len(by_spk[sp])} 段（{langs}）")
md.append("")

md.append("## 二、对话实录（按时间顺序，标注说话人/语种）\n")
for r in sorted(recs, key=lambda x: x["start_ms"]):
    md.append(f"**【{r['speaker']}｜{LANG_MAP.get(r['lang'], r['lang'])}】** {r['text']}\n")

md.append("## 三、按说话人归类（便于精读 / 翻译）\n")
for sp in sorted(by_spk):
    md.append(f"### {sp}（{len(by_spk[sp])} 段）\n")
    md.append(" ".join(x["text"] for x in by_spk[sp]))
    md.append("")

open(OUT, "w", encoding="utf-8").write("\n".join(md))
npunc = len(re.findall(r"[，。、？！；：,.?!;:]", "\n".join(r["text"] for r in recs)))
print(f"[md] -> {OUT}  | 标点 {npunc} | 段数 {len(recs)}")
