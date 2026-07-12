# 完整工作流命令序列（已验证）

下列是「香港大學.m4a」(38.8min, 粤+英) 在 M1 8GB 上跑通的真实序列。
模型固化进 `models/` 后整机断网也可运行。

## A. 一次性：下载并固化模型（需联网）
```bash
# 在装有 funasr/speechbrain 的 venv 中
python - <<'PY'
from funasr import AutoModel
from speechbrain.pretrained import EncoderClassifier
AutoModel(model="iic/SenseVoiceSmall")                 # -> ~/.cache/modelscope/.../SenseVoiceSmall
AutoModel(model="iic/fsmn-vad")                        # -> fsmn-vad
AutoModel(model="ct-punc")                             # -> punc_ct-transformer_cn-en-common-vocab471067-large
EncoderClassifier.from_hparams(source="speechbrain/spkrec-ecapa-voxceleb")  # -> ~/.cache/huggingface/...
PY

# 固化到工作区（cp -RL 解软链！）；ECAPA 需扁平化 snapshots/<hash> 层
cp -RL ~/.cache/modelscope/models/iic--SenseVoiceSmall/models/sensevoice .
cp -RL ~/.cache/modelscope/models/iic--fsmn-vad/models/fsmn-vad .
cp -RL ~/.cache/modelscope/models/iic--punc_ct-transformer_cn-en-common-vocab471067-large models/punc
cp -RL ~/.cache/huggingface/hub/models--speechbrain--spkrec-ecapa-voxceleb models/ecapa
# 把 models/punc、models/ecapa 里的 snapshots/<hash>/* 提到 models/<name>/ 根目录
```

## A.5 运行前环境自检与自动初始化（推荐每次都做）
`run_offline.sh` 在转写前会先调用 `check_env.sh`，自动检查并补齐三件事：
**Python venv**（复用已装 funasr 的 venv，或新建 `.venv` 并按 `requirements.txt` 装依赖）、
**ffmpeg**、**4 个模型目录**。缺模型且联网时自动下载，离线则给出明确修复命令。幂等。
```bash
bash check_env.sh                 # 检查 + 缺了就装
bash check_env.sh --check-only    # 只报告不改动（CI / 预检）
bash check_env.sh --offline       # 不尝试下载模型
```

## B. 转写 + 说话人区分（离线，已含 ITN + 词表校正 + 环境自初始化）
```bash
bash run_offline.sh 香港大學.m4a
# run_offline.sh 会先跑 check_env.sh 自动补齐环境，再转写
# 产出：香港大學.minutes.md + 香港大學.diarization.json
# 已自动：标点（若 models/punc 存在）+ ITN 数字规整 + glossary 缩写规整
# 自定义领域术语：编辑 scripts/glossary.json（每条一条正则+替换），缺省回退 BUILTIN 列表
```

## C. 校对（高效：扫描 → 剪枝重解码 → 高置信修正）
```bash
# 1) 客观扫描
python proofread_scan.py 香港大學.diarization.json
# 2) 仅对嫌疑段批量重解码（交叉验证）
python proofread_redecode.py 香港大學.diarization.json 香港大學.wav   # wav = 16k 单声道版
# 3) 应用高置信修正 + 缩写规范化
python proofread_fix.py 香港大學.diarization.json records_fixed.json
```
> 若 B 步未跑标点（无 models/punc），先做标点再校对：
> `python add_punctuation.py records_fixed.json records_fixed.punc.json`

## D. 生成最终版（纠错 + 标点 + 复合词合并）
```bash
python finalize_md.py records_fixed.punc.json 香港大學_最终版.md
```

## E. 普通话翻译版（给不看粤语的人）
手工 / 让模型逐段翻译 `records_fixed.punc.json` 的 text 为普通话，技术英文词保留，
开头加会议概要。可另存 `香港大學_普通话版.md`。

## 时长参考（M1 8GB, MPS）
| 步骤 | 耗时 |
|---|---|
| 转写+区分（38.8min 音频） | ~77s（≈30× 实时） |
| 标点后处理（189 段，纯文本） | ~62s |
| 嫌疑段重解码（~16 段） | ~6s |
| 校对修正 + 最终版生成 | <5s |
