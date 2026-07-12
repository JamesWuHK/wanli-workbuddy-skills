#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
离线语音转写 + 说话人区分 统一管线
==================================
输入: 任意音频 (m4a/mp3/wav/flac/ogg)，自动转 16k 单声道 wav
输出: 带说话人+语种的会议纪要 (.md) + 原始数据 (.json)

离线保证:
  1. 所有模型权重位于脚本同级 models/ 目录 (sensevoice / fsmn-vad / ecapa)，不依赖 ~/.cache
  2. ECAPA 的 hyperparams.yaml 中远程引用 pretrained_path 被动态改为本地绝对路径
  3. 调用方 (run_offline.sh) 已 export MODELSCOPE_OFFLINE=1 / HF_HUB_OFFLINE=1 / TRANSFORMERS_OFFLINE=1
  4. funasr AutoModel 均 disable_update=True
整机断网也可运行。
"""
import sys, os, json, time, warnings, re, subprocess, shutil
import numpy as np
import wave, torch
from collections import defaultdict
warnings.filterwarnings("ignore")
# 强制离线：在任何模型库 import 之前设置，断网也可运行
os.environ.setdefault("MODELSCOPE_OFFLINE", "1")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
from funasr import AutoModel
from funasr.utils.postprocess_utils import rich_transcription_postprocess
from speechbrain.pretrained import EncoderClassifier
from sklearn.cluster import AgglomerativeClustering
from glossary import apply_glossary

BASE = os.path.dirname(os.path.abspath(__file__))
SV_DIR = os.path.join(BASE, "models", "sensevoice")
VAD_DIR = os.path.join(BASE, "models", "fsmn-vad")
ECAPA_DIR = os.path.join(BASE, "models", "ecapa")
PUNC_DIR = os.path.join(BASE, "models", "punc")   # ct-punc 标点恢复（可选，存在即启用）
SR = 16000

# 设备自动选择：macOS 有 MPS 用 mps，其它平台回退 cpu；可用 ASR_DEVICE 环境变量强制覆盖
ASR_DEVICE = os.environ.get("ASR_DEVICE") or ("mps" if (hasattr(torch.backends, "mps") and torch.backends.mps.is_available()) else "cpu")
GAP_MS = 500      # 相邻 VAD 段合并阈值
THR_SWEEP = [0.7, 0.65, 0.6, 0.55, 0.5, 0.45, 0.4, 0.35, 0.3]

LANG_MAP = {"yue": "粤语", "zh": "普通话", "en": "英文", "ja": "日文", "ko": "韩文", "auto": "自动", "unk": "未知"}


def log(s):
    print(s, flush=True)


def transcode_to_wav(inp):
    """用 ffmpeg 把任意音频转成 16k 单声道 pcm wav；已是 wav 则跳过。"""
    if inp.lower().endswith(".wav"):
        return inp
    out = inp + ".16k.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-i", inp, "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", out],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
    )
    return out


def patch_ecapa_local():
    """把 ECAPA hyperparams.yaml 的远程 pretrained_path 改写为本地绝对路径 (幂等)。"""
    hp = os.path.join(ECAPA_DIR, "hyperparams.yaml")
    txt = open(hp, encoding="utf-8").read()
    txt2 = re.sub(r"pretrained_path:\s*\S+", f"pretrained_path: {ECAPA_DIR}", txt)
    if txt2 != txt:
        open(hp, "w", encoding="utf-8").write(txt2)
    return ECAPA_DIR


def preflight():
    """运行前自检（针对直接运行 offline_transcribe.py 的场景）。
    缺 ffmpeg 或必需模型权重时给出可执行指引并退出，避免中途崩溃。"""
    missing = []
    if shutil.which("ffmpeg") is None:
        missing.append("ffmpeg（音频转码依赖，macOS: brew install ffmpeg；Linux: apt-get install ffmpeg）")
    for name, d in (("SenseVoice ASR", SV_DIR), ("fsmn-vad", VAD_DIR), ("ECAPA 声纹", ECAPA_DIR)):
        if not os.path.isdir(d):
            missing.append(f"{name} 模型目录缺失: {d}（请先准备权重，例如 bash check_env.sh）")
    if missing:
        log("[preflight] 环境不完整，无法运行：")
        for m in missing:
            log("  ✗ " + m)
        log("最快修复：在脚本目录执行  bash check_env.sh  （自动检查并补齐环境）")
        sys.exit(2)


def load_models():
    preflight()
    # 使用本地路径作为 model，funasr 不再解析 modelscope id，彻底不联网
    vad = AutoModel(model=VAD_DIR, disable_update=True)
    asr = AutoModel(model=SV_DIR, device=ASR_DEVICE, disable_update=True)
    ecapa_src = patch_ecapa_local()
    spk = EncoderClassifier.from_hparams(source=ecapa_src, run_opts={"device": "cpu"})
    # 标点恢复模型：models/punc 存在即加载（缺失则跳过，纪要退化为无标点）
    punc = None
    if os.path.isdir(PUNC_DIR):
        try:
            punc = AutoModel(model=PUNC_DIR, disable_update=True)
        except Exception as e:
            log(f"[warn] 标点模型加载失败，跳过标点: {e}")
    return vad, asr, spk, punc


def restore_punc(punc, text):
    """对单段文本补标点；模型缺失或异常则原样返回。"""
    t = (text or "").strip()
    if punc is None or len(t) < 2:
        return t
    try:
        return punc.generate(input=t)[0]["text"].strip()
    except Exception:
        return t


def vad_segments(vad, wav):
    vr = vad.generate(input=wav, max_single_segment_time=30000)
    return vr[0]["value"]


def main():
    if len(sys.argv) < 2:
        log("用法: offline_transcribe.py <音频文件> [输出md路径]")
        sys.exit(1)
    inp = sys.argv[1]
    out_md = sys.argv[2] if len(sys.argv) > 2 else (inp + ".minutes.md")
    out_json = inp + ".diarization.json"

    t0 = time.time()
    log(f"[info] device={ASR_DEVICE} 输入={inp}")

    wav = transcode_to_wav(inp)
    log(f"[transcode] -> {wav}")

    vad, asr, spk, punc = load_models()
    log(f"[load] 模型加载 {time.time()-t0:.1f}s (标点={'启用' if punc else '未启用'})")

    # 读音频 (标准库 wave，避免 torchaudio/torchcodec 依赖)
    with wave.open(wav, "rb") as wf:
        sr = wf.getframerate(); n = wf.getnframes(); raw = wf.readframes(n)
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    assert sr == SR, f"采样率 {sr} != {SR}"

    # VAD 切段
    t1 = time.time()
    raw_segs = vad_segments(vad, wav)
    seg_waves, meta = [], []
    for (s_ms, e_ms) in raw_segs:
        s = int(s_ms / 1000 * SR); e = int(e_ms / 1000 * SR)
        seg = samples[s:e]
        if len(seg) < SR * 0.3:
            continue
        seg_waves.append(seg); meta.append((s_ms, e_ms))
    log(f"[vad] {len(seg_waves)} 段, {time.time()-t1:.1f}s")

    # ASR (带语种标签)
    t2 = time.time(); texts, B = [], 16
    for i in range(0, len(seg_waves), B):
        for r in asr.generate(input=seg_waves[i:i + B], use_itn=True):
            texts.append(r["text"])
    log(f"[asr] {len(texts)} 段, {time.time()-t2:.1f}s")

    # 合并相邻段为话语
    LANG_RE = re.compile(r"<\|(yue|zh|en|ja|ko|auto)\|>")
    def lang_of(t):
        m = LANG_RE.search(t); return m.group(1) if m else "unk"
    def clean(t):
        # 用 funasr 官方后处理：剥离语种/情绪/事件标签，并保留 ITN 数字规整结果
        return rich_transcription_postprocess(t).strip()

    recs = [{"start_ms": s_ms, "end_ms": e_ms, "lang": lang_of(t), "text": clean(t)}
            for (s_ms, e_ms), t in zip(meta, texts)]
    recs.sort(key=lambda x: x["start_ms"])

    utts = []
    cur = None
    for r in recs:
        if cur is None:
            cur = {"start_ms": r["start_ms"], "end_ms": r["end_ms"], "langs": [r["lang"]], "texts": [r["text"]]}
        else:
            gap = r["start_ms"] - cur["end_ms"]
            if gap <= GAP_MS:
                cur["end_ms"] = r["end_ms"]; cur["langs"].append(r["lang"]); cur["texts"].append(r["text"])
            else:
                utts.append(cur); cur = {"start_ms": r["start_ms"], "end_ms": r["end_ms"], "langs": [r["lang"]], "texts": [r["text"]]}
    if cur:
        utts.append(cur)
    utts = [u for u in utts if (u["end_ms"] - u["start_ms"]) >= 300]
    log(f"[merge] -> {len(utts)} 个话语")

    # ECAPA 声纹 (CPU)
    t3 = time.time(); embs = []
    for i, u in enumerate(utts):
        s = int(u["start_ms"] / 1000 * SR); e = int(u["end_ms"] / 1000 * SR)
        seg = samples[s:e]
        wav_t = torch.from_numpy(seg).float().unsqueeze(0)
        with torch.no_grad():
            evec = spk.encode_batch(wav_t, torch.tensor([1.0]))[0]
        embs.append(evec.cpu().numpy().reshape(-1).astype(np.float32))
        if (i + 1) % 50 == 0:
            log(f"  emb {i+1}/{len(utts)}")
    embs = np.array(embs)
    norms = embs / (np.linalg.norm(embs, axis=1, keepdims=True) + 1e-9)
    log(f"[emb] {embs.shape} {time.time()-t3:.1f}s")

    # 层次聚类 (平均连接) 阈值扫描
    n_utt = len(utts)
    if n_utt < 2:
        # 单话语录音（如极短视频/独白）无法聚类，直接归为 1 人
        log("[cluster] 仅 1 个话语，跳过聚类")
        labels = np.zeros(n_utt, dtype=int)
        chosen = 0.0
    else:
        dist = 1.0 - (norms @ norms.T)
        def nclusters(thr):
            ac = AgglomerativeClustering(n_clusters=None, metric="precomputed", linkage="average", distance_threshold=thr)
            return len(set(ac.fit_predict(dist)))
        chosen = None
        log("阈值扫描:")
        for thr in THR_SWEEP:
            k = nclusters(thr)
            log(f"  dist_thr={thr} -> {k} 人")
            if chosen is None and 2 <= k <= 10:
                chosen = thr
        if chosen is None:
            chosen = 0.5
        log(f"[cluster] 选用 dist_thr={chosen}")
        ac = AgglomerativeClustering(n_clusters=None, metric="precomputed", linkage="average", distance_threshold=chosen)
        labels = ac.fit_predict(dist)

        # 后处理：微小簇并入最相似主要说话人
        cent = np.array([norms[labels == k].mean(0) for k in range(labels.max() + 1)])
        cent_n = cent / (np.linalg.norm(cent, axis=1, keepdims=True) + 1e-9)
        dur = np.array([sum((utts[i]["end_ms"] - utts[i]["start_ms"]) for i in range(len(utts)) if labels[i] == k) for k in range(len(cent))])
        cnt = np.array([sum(labels == k) for k in range(len(cent))])
        MAJOR = (dur >= 60000) | (cnt >= 3)
        major_idx = [k for k in range(len(cent)) if MAJOR[k]]
        if len(major_idx) >= 1:
            for i in range(len(labels)):
                if not MAJOR[labels[i]]:
                    labels[i] = major_idx[int(np.argmax(cent_n[labels[i]] @ cent_n[major_idx].T))]
        uniq = {l: i for i, l in enumerate(sorted(set(labels)))}
        labels = np.array([uniq[l] for l in labels])

    # 组装输出
    slang = defaultdict(lambda: defaultdict(int)); sdur = defaultdict(float)
    out = []
    tp = time.time(); g_total = 0
    for u, lab in zip(utts, labels):
        lang = max(set(u["langs"]), key=u["langs"].count)
        d = (u["end_ms"] - u["start_ms"]) / 1000.0
        slang[lab][lang] += 1; sdur[lab] += d
        raw_text = " ".join(u["texts"])
        text = restore_punc(punc, raw_text)
        text, gn = apply_glossary(text)
        g_total += gn
        out.append({"start_ms": u["start_ms"], "end_ms": u["end_ms"],
                    "speaker": f"Speaker {lab+1}", "lang": lang,
                    "text": text, "text_raw": raw_text})
    out.sort(key=lambda x: x["start_ms"])
    if punc is not None:
        log(f"[punc] {len(out)} 段标点恢复 {time.time()-tp:.1f}s")
    if g_total:
        log(f"[glossary] 术语校正 {g_total} 处")

    summary = {f"Speaker {s+1}": {"utterances": sum(1 for x in out if x["speaker"] == f"Speaker {s+1}"),
                                  "duration_sec": round(sdur[s], 1), "langs": dict(slang[s])}
               for s in sorted(sdur)}
    json.dump({"model": "SenseVoiceSmall + fsmn-vad + ECAPA-TDNN + agglomerative(average)",
               "distance_threshold": chosen, "n_speakers": len(set(labels)),
               "n_utterances": len(out), "summary": summary, "records": out},
              open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    log(f"[done] {len(set(labels))} 人, {len(out)} 话语 -> {out_json} ({time.time()-t0:.1f}s)")

    # 生成纪要 md
    total_dur = sum((u["end_ms"] - u["start_ms"]) for u in utts) / 1000.0
    md = []
    md.append("# 会议录音转写纪要（离线生成）\n")
    md.append(f"> 来源：`{os.path.basename(inp)}`（约 {total_dur/60:.1f} 分钟，自动识别语种）")
    md.append("> 引擎：SenseVoiceSmall + fsmn-vad + ECAPA-TDNN @ Apple M1 (MPS/CPU)，全程离线")
    md.append("> 说明：本纪要由语音识别自动生成，未做人工校对；英文缩写（PHP/EC2/API/OOM/CPU 等）已由术语表自动规整，数字已做 ITN 规整。\n")

    md.append("## 一、基本信息\n")
    md.append(f"- 总时长：约 {total_dur/60:.1f} 分钟（{total_dur:.0f} 秒）")
    md.append(f"- 转写话语数：{len(out)} 段")
    md.append(f"- 识别说话人：{len(set(labels))} 位")
    md.append("- 说话人概览：")
    for sp, info in summary.items():
        langs = "、".join(f"{LANG_MAP.get(l,l)}{c}段" for l, c in info["langs"].items())
        md.append(f"  - {sp}：{info['duration_sec']/60:.1f} 分钟，{info['utterances']} 段（{langs}）")
    md.append("")

    md.append("## 二、对话实录（按时间顺序，标注说话人/语种）\n")
    for r in out:
        md.append(f"**【{r['speaker']}｜{LANG_MAP.get(r['lang'], r['lang'])}】** {r['text']}\n")

    md.append("## 三、按说话人归类（便于精读 / 翻译）\n")
    by_spk = defaultdict(list)
    for r in out:
        by_spk[r["speaker"]].append(r)
    for sp in sorted(by_spk):
        md.append(f"### {sp}（{len(by_spk[sp])} 段）\n")
        md.append(" ".join(x["text"] for x in by_spk[sp]))
        md.append("")

    md.append("## 四、内容概览（自动提取，仅供参考）\n")
    alltext = " ".join(x["text"] for x in out)
    terms = re.findall(r"[A-Za-z][A-Za-z\.\-]{1,}", alltext)
    from collections import Counter
    common = [w for w, c in Counter(terms).most_common(20) if c >= 3]
    md.append("- 高频英文 / 技术术语：" + ("、".join(common) if common else "（无明显英文术语）"))
    md.append("- 注：机器仅能分出\"有几个人、哪段是谁\"，给出匿名 Speaker 标签，不识别真实姓名；如需映射真名，需额外提供每人参考音频做声纹比对。")
    md.append("")

    open(out_md, "w", encoding="utf-8").write("\n".join(md))
    log(f"[md] 纪要 -> {out_md}")
    log("概要: " + json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
