---
name: offline-meeting-transcriber
description: "Turn a meeting recording (esp. Cantonese / Mandarin / English mixed, or any long meeting) into a readable, speaker-labeled, punctuated minutes document that runs fully OFFLINE (intranet, air-gapped, or on-the-go MacBook). Covers ASR transcription to speaker diarization to ASR-error proofreading to punctuation restoration to Mandarin translation, plus the non-obvious offline-hardening and performance gotchas learned from real Apple Silicon (M1, 8GB) deployment."
---

# Offline Meeting Transcriber

## Overview

Turn a meeting recording into a clean, speaker-labeled, punctuated minutes document — fully
offline. The pipeline was battle-tested on a 38.8-minute Cantonese+English mixed meeting
(`香港大學.m4a`) on an Apple M1 MacBook Pro (8GB), producing 5-speaker diarized minutes in
~77 seconds at ~30× realtime with **zero network calls**. Output is auto-normalized: acronyms are
glossary-corrected and numbers/dates run through ITN. The whole thing is self-initializing — running
`run_offline.sh` checks the environment and installs anything missing before transcribing.

This skill is the accumulated reflection of that end-to-end build. It is not just "call a model" —
it captures the model-selection reasoning, the offline-hardening traps, the diarization substitute,
the proofreading strategy, and the punctuation post-processing that the raw toolkits do not give you
for free.

When to reach for it:
- A user drops a recording and asks for "会议记录 / minutes / transcript / 转写".
- The audio is Cantonese / Mandarin / English mixed (or any multi-lingual meeting).
- There is (or may be) an **offline** requirement — intranet, air-gapped, or "将来要离线运行".
- The user asks to "校对 / 加标点 / 翻译成普通话 / 离线部署" an existing transcript.

When NOT to use it:
- A single short clip on a machine with reliable internet and a GPU — `funasr`/`sensevoice` directly is fine.
- Non-Chinese / non-English languages the chosen models don't cover.

## Architecture at a glance

```
recording.(m4a/mp3/wav)
      │  ffmpeg → 16k mono wav
      ▼
[fsmn-vad]  ── speech segments ──▶  [SenseVoiceSmall] ── per-segment text + lang tag
      │                                                        │
      │                                            [ECAPA-TDNN] speaker embedding
      │                                                        │
      └──────────────── Agglomerative clustering (avg linkage) ┘
                                  │
                          diarization.json  (records: start/end/speaker/lang/text)
                                  │
              ┌───────────────────┼────────────────────┐
        [proofread]           [ct-punc]             [translate]
        scan+re-decode         punctuation          Cantonese→Mandarin
              │                   │
        records_fixed.json   *.punc.json
              └─────────┬─────────┘
                  finalize_md.py  →  最终版.md (纠错+标点, 复合词合并)
```

## Model choices (the reasoning — do not skip)

| Need | Chosen | Rejected | Why |
|---|---|---|---|
| ASR (multi-lang, mixed) | **SenseVoiceSmall** | Fun-ASR-Nano-2512 | Nano locks to one language and **OOMs on 8GB M1 for long audio** (needs ~22 GB buffer). SenseVoice tags `<|yue|>`/`<|zh|>`/`<|en|>` per segment and handles code-switching. |
| VAD | **fsmn-vad** | — | FunASR-native, tiny, fast. |
| Speaker embedding | **SpeechBrain ECAPA-TDNN** (`spkrec-ecapa-voxceleb`) | FunASR **CAM++** | CAM++'s embeddings **degenerate in funasr 1.3.14** (cosine sim ≈ 0.99 across different speakers → cannot separate anyone). ECAPA gives correct 192-dim vectors. This is a critical trap. |
| Punctuation | **ct-punc** (`punc_ct-transformer_cn-en-common-vocab471067-large`) | — | SenseVoice outputs **no punctuation by design**. ct-punc is a separate restorer; append it as a post-step. |

Key realization: **ASR + diarization + punctuation are three separate models.** SenseVoice alone
gives unpunctuated text and no speaker labels. Earning a usable minutes doc means chaining all three
plus clustering.

## Step 0 — One-shot install / provisioning (new machine)

`scripts/provision_models.py` does the whole "setup" in one go so a fresh machine deploys without
detours. It creates a venv, installs the pinned deps, downloads the 4 models via
`modelscope/huggingface snapshot_download` (NOT `AutoModel`, to avoid the `snapshots/<hash>/`
nesting), `cp -RL` + flattens them into `models/`, rewrites ECAPA's `pretrained_path` to the local
absolute path, and finally runs an **offline** load+forward verification.

```bash
# networked provisioning machine → builds .venv + models/, then copy the dir to the offline target
python3 provision_models.py --workdir /opt/meeting
# server without GPU, save bandwidth with CPU-only torch:
python3 provision_models.py --workdir /opt/meeting --cpu-torch
# pack only the weights for offline transfer (venv is platform-specific, rebuild on target):
python3 provision_models.py --pack models.tar.gz
# target machine that already has models/: just rebuild ECAPA path + offline-verify
python3 provision_models.py --skip-deps --skip-venv --no-download
```

Device is auto-selected (mps on macOS, else cpu; override with `ASR_DEVICE`). Pinned versions live
in `scripts/requirements.txt` (and are embedded in the script).

### Lightweight pre-flight: `check_env.sh`

`run_offline.sh` now calls `scripts/check_env.sh` **before transcribing**. It checks the three
environment pillars — Python venv (reuses an existing funasr-capable venv, or creates `.venv` and
installs `requirements.txt`), `ffmpeg`, and the 4 model dirs — and **installs whatever is missing**
(auto-downloads models only when online; prints an exact remediation command when offline). Idempotent.

```bash
bash check_env.sh                 # check + auto-install missing pieces
bash check_env.sh --check-only    # report only, change nothing (CI / pre-flight)
bash check_env.sh --offline       # never attempt to download models
```

So on a fresh machine you do NOT need to run `provision_models.py` by hand first — just
`bash run_offline.sh recording.m4a` and it self-initializes. `provision_models.py` remains the
power-user tool for CPU-only torch, packing weights for offline transfer, or one-shot setup.

## Step 1 — Offline transcription + diarization

Use `scripts/offline_transcribe.py` (the unified pipeline). It already:
- transcode any audio to 16k mono wav via `ffmpeg`,
- loads models from **local dirs** (never `iic/...` ids — see pitfalls),
- does VAD → SenseVoice ASR → ECAPA embedding → agglomerative clustering,
- enables **ITN** (`use_itn=True`) so digits/dates normalize (`廿三`→`23`, `00 : 44`→`00:44`),
- runs **term-glossary correction** (`glossary.py` + `glossary.json`) after punctuation — turns
  letter-spelled acronyms into clean form (`p h p`→`PHP`, `e c two`→`EC2`, `o m`→`OOM`),
- **auto-restores punctuation** if `models/punc` exists (degrades gracefully if not),
- sets offline env vars *before* importing model libs.

Run it via `scripts/run_offline.sh <audio> [out.md]` (it first runs `check_env.sh` to auto-install any
missing venv/ffmpeg/models, then exports the offline env vars and picks the right venv). Output:
`<audio>.minutes.md` + `<audio>.diarization.json`.

**Diarization clustering note (learned the hard way):** do NOT use greedy/centroid-based clustering
— it over-segments (we saw 315 "speakers"). Use `AgglomerativeClustering` with
`linkage="average"`, `metric="precomputed"`, sweep `distance_threshold` ∈ [0.3, 0.7], pick the first
threshold yielding 2–10 clusters, then merge tiny clusters (duration < 60 s AND count < 3) into the
nearest major speaker. This reliably recovered 5 real speakers.

## Step 1.5 — Built-in term glossary + ITN (zero-cost accuracy bump)

SenseVoice reads English acronyms letter-by-letter and speaks numbers/percentages aloud. The pipeline
fixes both **without any acoustic re-decode, extra model, or network call** — purely text-level:

- **ITN** is on at ASR time (`asr.generate(..., use_itn=True)`): digits/dates normalize
  (`廿三`→`23`, `four`→`4`, `00 : 44`→`00:44`, spoken percentages → `25%`).
- **Term glossary** runs after punctuation: `apply_glossary(text)` applies 27 CJK-safe regex rules
  from `glossary.json` (cloud-ops terms: PHP/EC2/API/OOM/CPU/IP/SSH/MB/GB/htop/atop/admin/localhost/
  `mobile API`/`auto scaling group`/`troubleshooting`…). Letter-spelled acronyms
  (`p h p`, `e c two`, `o m`) become clean `PHP`/`EC2`/`OOM`.

In the validated 38-min run this corrected **33** spots (vs 3 before a CJK-boundary bug was fixed).

**To customize:** edit `glossary.json` (one rule per entry: a regex + replacement). If the file is
missing, `glossary.py` falls back to a built-in `BUILTIN` list. **Rules MUST use ASCII-letter negative
lookarounds** `(?<![A-Za-z])…(?![A-Za-z])` instead of `\b` — see pitfalls #13 — so acronyms embedded
in Chinese still match while real words (`bloom`, `xphp`) stay untouched.

## Step 2 — Proofreading ASR errors (the efficient way)

SenseVoice makes systematic errors on mixed Cantonese+English. The **built-in glossary** (Step 1.5)
already auto-normalizes the most common letter-spelled acronyms and spoken numbers — treat that as the
baseline. For higher fidelity, this optional proofreading pass catches remaining homophone mis-reads
(`商发`/`即上商` → server, `ad me`/`at面` → admin, `发身` → 發生) and rare acronyms not in the glossary.

Do NOT re-decode the whole file — that is the wasteful approach. The correct strategy (in
`scripts/proofread_scan.py` + `proofread_redecode.py` + `proofread_fix.py`):

1. **Scan** `diarization.json` for objective defects: single-char repetition stutters (≥3 repeats),
   language-tag vs script mismatch, acronym-spelling variants. → `flags.json`.
2. **Targeted re-decode** ONLY the flagged "suspect" segments (≈8% of all segments). Cut each from
   the wav in memory, batch them into ONE `asr.generate(input=[...])` call (never one call per
   segment). Compare isolated decode vs stored full-context text.
   - Isolated decode **reproduces the same garble** → it's a stable acoustic error (keep flagging).
   - Isolated decode **self-corrects to the right word** → strong evidence for the fix.
3. **Apply only high-confidence fixes + acronym normalization** in `proofread_fix.py`. Keep
   medium/low-confidence guesses (e.g. `f商`, `有辣机`, `c c p`) in a report for human listening —
   do NOT auto-edit them.

Performance lesson: at this audio scale, **batching 16 tiny segments ≈ 1.0× vs per-segment** — the
real speedup (≈92% fewer decodes) comes from *scope-pruning to suspect segments*, not from batching.
Scope first, then batch. Cache `redecode.json` when newer than `flags.json` so re-proofing is free.

## Step 3 — Punctuation (if not already in the pipeline)

If the pipeline ran without `models/punc`, restore punctuation afterward with
`scripts/add_punctuation.py <diarization.json> [out.md]` — text-level only, ~60 s, **no ASR re-run**.
It preserves `text_raw` (unpunctuated original) so nothing is lost.

ct-punc inserts commas *inside* English compounds. After punctuation, run `finalize_md.py`
(or fold its REJOIN list into your formatter) to re-merge `trouble, shooting`→`trouble shooting`,
`health, check`→`health check`, `mobile, API`→`mobile API`, `auto, scaling, group`→`auto scaling
group`, and `00 : 44`→`00:44`.

## Step 4 — Mandarin translation (for non-Cantonese readers)

For a Cantonese-heavy transcript, emit a parallel **普通话版** by translating each segment's text
into standard Mandarin while preserving speaker/time order and keeping technical English terms
(PHP, EC2, OOM, API, auto scaling group, htop, atop, localhost, SSH, dashboard…) verbatim. Prepend a
plain-language **meeting summary** so a non-speaker grasps the whole at a glance. Mark uncertain
ASR spots with `（？）` rather than guessing silently.

## Building the final single document

The authoritative final version = original transcript → high-confidence fixes → punctuation →
compound rejoin. Chain: `records_fixed.json` (from step 2) → `add_punctuation.py` → `finalize_md.py`
→ `最终版.md`. The three intermediate outputs (raw, proofread-only, punctuated-only) can be kept for
auditability.

## Deploying offline (the model hardening)

Models are ~2.1 GB and MUST be real files in `models/` (not `~/.cache` symlinks). To prepare a
portable offline workspace:

1. Download once online: `ct-punc` via `AutoModel(model="ct-punc")`, SenseVoice/fsmn-vad via
   `AutoModel(model="iic/SenseVoiceSmall")` etc., ECAPA via `EncoderClassifier.from_hparams(
   source="speechbrain/spkrec-ecapa-voxceleb")`.
2. Copy weights into the workspace with **`cp -RL`** (follow symlinks — plain `cp -R` copies broken
   links; HF caches are symlinked). Flatten any `snapshots/<hash>/` nesting so `models/<name>/`
   holds `model.pt`/`config.yaml` directly.
3. For ECAPA, rewrite `hyperparams.yaml`'s remote `pretrained_path` to the local absolute dir
   (the pipeline does this idempotently in `patch_ecapa_local()`).
4. Use local dir paths (not `iic/...`) in `AutoModel(model=LOCAL_DIR, disable_update=True)`.
5. Always set `MODELSCOPE_OFFLINE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1` **before importing
   funasr/speechbrain**.

See `references/pitfalls.md` for the full gotcha list and `references/workflow.md` for the exact
command sequence used in the validated run.

## Honest limitations to communicate to the user

- Speaker labels are anonymous (`Speaker 1–N`); real names need reference audio for voice-print match.
- Punctuation is machine-recovered; on Cantonese colloquial / code-switch points it may be slightly off.
- Medium/low-confidence ASR fixes are flagged, not auto-applied — human listening still recommended for
  anything mission-critical.
- Validated only on Apple Silicon (MPS). Linux/Windows needs backend changes (MPS → CUDA/CPU).
