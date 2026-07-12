#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
优化版独立重解码交叉验证（可复用版）
==================================
高效校对的关键：先范围剪枝到"嫌疑段"，再批量重解码，绝不重跑全量。

  A. 候选命中：只重解码扫描器 flags.json 标记的嫌疑段（重复结巴/语种误配/缩写变体）
  B. 批量推理：候选段音频切片收集成列表，一次 asr.generate(input=[...])
  C. 单次加载：音频与模型各加载一次，内存切片（无逐段 ffmpeg）
  D. 结果缓存：redecode.json 较 flags.json 新则跳过

用法: proofread_redecode.py <diarization.json> <16k_mono_wav>
依赖: 同目录 models/sensevoice；flags.json（由 proofread_scan.py 产出）
"""
import os, sys, json, re, time, wave, warnings, subprocess
import numpy as np
warnings.filterwarnings("ignore")
os.environ.setdefault("MODELSCOPE_OFFLINE", "1")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ["OMP_NUM_THREADS"] = "4"
from funasr import AutoModel

BASE = os.path.dirname(os.path.abspath(__file__))
SV = os.path.join(BASE, "models", "sensevoice")
SR = 16000; B = 16

if len(sys.argv) < 3:
    print("用法: proofread_redecode.py <diarization.json> <16k_mono_wav>"); sys.exit(1)
JSON = sys.argv[1]; WAV = sys.argv[2]
recs = json.load(open(JSON, encoding="utf-8"))["records"]

if not os.path.exists("flags.json"):
    print("[scan] flags.json 缺失，先跑扫描器...", flush=True)
    subprocess.run([sys.executable, os.path.join(BASE, "proofread_scan.py"), JSON], check=True)
f = json.load(open("flags.json", encoding="utf-8"))
seen, cand = set(), []
for x in f["flags"]:
    i = x["idx"]
    if i not in seen:
        seen.add(i); cand.append(i)
cand = sorted(cand)
print(f"[cand] 待重解码嫌疑段 = {len(cand)} / {len(recs)}  (跳过 {len(recs)-len(cand)} 段干净文本，省 {100*(len(recs)-len(cand))/len(recs):.0f}%)", flush=True)

if os.path.exists("redecode.json") and os.path.getmtime("redecode.json") >= os.path.getmtime("flags.json"):
    print("[cache] redecode.json 较新，直接复用，跳过推理。", flush=True)
    sys.exit(0)

with wave.open(WAV, "rb") as wf:
    sr = wf.getframerate(); n = wf.getnframes(); raw = wf.readframes(n)
samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
assert sr == SR, sr
def cut(s_ms, e_ms):
    return samples[int(s_ms/1000*SR):int(e_ms/1000*SR)]

asr = AutoModel(model=SV, device="mps", disable_update=True)
LANG = re.compile(r"<\|(yue|zh|en|ja|ko|auto)\|>")
def clean(t): return re.sub(r"<\|[^>]+\|>", "", t).strip()
def norm(t): return re.sub(r"\s+", "", t).lower()

batch_segs, batch_idx = [], []
for i in cand:
    seg = cut(recs[i]["start_ms"], recs[i]["end_ms"])
    if len(seg) >= SR * 0.3:
        batch_segs.append(seg); batch_idx.append(i)
iso_map = {i: "" for i in cand}

t0 = time.time()
if batch_segs:
    flat = []
    for i in range(0, len(batch_segs), B):
        for o in asr.generate(input=batch_segs[i:i+B]):
            flat.append(clean(o["text"]))
    for idx, iso in zip(batch_idx, flat):
        iso_map[idx] = iso
print(f"[decode] 批量重解码 {len(batch_segs)} 段 -> {time.time()-t0:.1f}s", flush=True)

results = []
for i, r in enumerate(recs):
    iso = iso_map.get(i, "")
    diff = bool(iso) and norm(iso) != norm(r["text"])
    results.append({"idx": i, "speaker": r["speaker"], "lang": r["lang"],
                    "start_ms": r["start_ms"], "stored": r["text"], "isolated": iso, "diff": diff})
json.dump(results, open("redecode.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
n_diff = sum(1 for x in results if x["diff"])
print(f"[done] 候选 {len(cand)} 段中 {n_diff} 段孤立解码不同（干净段未重解码），总耗时 {time.time()-t0:.1f}s", flush=True)
