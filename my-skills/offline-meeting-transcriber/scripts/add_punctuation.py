#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
标点恢复后处理
==============
SenseVoice 只出文字不带标点。本脚本用 FunASR ct-punc 标点恢复模型，
对已有 diarization.json 的每段文本补标点，并重新生成带标点的会议纪要。
—— 不重跑 VAD/ASR/声纹，只做文本级后处理，几秒完成。

离线：ct-punc 权重固化在 models/punc；设置 OFFLINE 环境变量，断网可跑。
用法：add_punctuation.py <diarization.json> [输出md]
"""
import os, sys, json, re, time, warnings
from collections import defaultdict
warnings.filterwarnings("ignore")
os.environ.setdefault("MODELSCOPE_OFFLINE", "1")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
from funasr import AutoModel

BASE = os.path.dirname(os.path.abspath(__file__))
PUNC_DIR = os.path.join(BASE, "models", "punc")
LANG_MAP = {"yue": "粤语", "zh": "普通话", "en": "英文", "ja": "日文", "ko": "韩文", "auto": "自动", "unk": "未知"}


def load_punc():
    # 优先本地固化路径；缺失则回退缓存 id（首次联网）
    src = PUNC_DIR if os.path.isdir(PUNC_DIR) else "ct-punc"
    return AutoModel(model=src, disable_update=True), src


def punctuate(punc, texts):
    """逐段补标点。ct-punc 逐条 generate；空文本跳过。"""
    out = []
    for t in texts:
        t = (t or "").strip()
        if len(t) < 2:
            out.append(t); continue
        try:
            r = punc.generate(input=t)
            out.append(r[0]["text"].strip())
        except Exception:
            out.append(t)
    return out


def main():
    if len(sys.argv) < 2:
        print("用法: add_punctuation.py <diarization.json> [输出md]"); sys.exit(1)
    in_json = sys.argv[1]
    data = json.load(open(in_json, encoding="utf-8"))
    recs = data["records"]
    out_md = sys.argv[2] if len(sys.argv) > 2 else os.path.join(BASE, "real_meeting_minutes_标点版.md")
    out_json = in_json.replace(".json", ".punc.json")

    t0 = time.time()
    punc, src = load_punc()
    print(f"[load] ct-punc from {src}  {time.time()-t0:.1f}s", flush=True)

    t1 = time.time()
    texts = [r["text"] for r in recs]
    punced = punctuate(punc, texts)
    for r, p in zip(recs, punced):
        r["text_raw"] = r["text"]
        r["text"] = p
    print(f"[punc] {len(recs)} 段补标点 {time.time()-t1:.1f}s", flush=True)

    json.dump(data, open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    # ---- 重新生成纪要（沿用 offline_transcribe.py 的版式）----
    by_spk = defaultdict(list)
    sdur = defaultdict(float); slang = defaultdict(lambda: defaultdict(int))
    for r in recs:
        by_spk[r["speaker"]].append(r)
        sdur[r["speaker"]] += (r["end_ms"] - r["start_ms"]) / 1000.0
        slang[r["speaker"]][r["lang"]] += 1
    total = sum((r["end_ms"] - r["start_ms"]) for r in recs) / 1000.0
    n_spk = len(by_spk)

    md = []
    md.append("# 会议录音转写纪要（离线生成 · 已加标点）\n")
    md.append(f"> 来源：`香港大學.m4a`（约 {total/60:.1f} 分钟，自动识别语种）")
    md.append("> 引擎：SenseVoiceSmall + fsmn-vad + ECAPA-TDNN + ct-punc 标点恢复 @ Apple M1，全程离线")
    md.append("> 说明：ASR 自动稿 + 机器标点，未人工校对；标点由 ct-punc 中英标点模型恢复，粤语口语处可能不完全准确。\n")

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

    open(out_md, "w", encoding="utf-8").write("\n".join(md))
    print(f"[md] -> {out_md}", flush=True)
    print(f"[done] 总耗时 {time.time()-t0:.1f}s", flush=True)
    # 预览
    print("\n=== 预览（前 4 段）===")
    for r in sorted(recs, key=lambda x: x["start_ms"])[:4]:
        print(f"[{r['speaker']}|{r['lang']}] {r['text'][:90]}")


if __name__ == "__main__":
    main()
