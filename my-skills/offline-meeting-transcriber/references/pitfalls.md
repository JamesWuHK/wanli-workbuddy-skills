# 踩坑记录（离线会议转写管线）

下列是每个坑的"现象 → 根因 → 解决"。部署到新机器前通读一遍，能省数小时。

## 1. Fun-ASR-Nano 在 8GB M1 上 OOM
- 现象：`RuntimeError: Invalid buffer size: 22.49 GiB` 跑长录音直接崩。
- 根因：Nano 是 800M 参数但长序列自注意力内存爆炸；8GB 统一内存不够。
- 解决：**只用 SenseVoiceSmall**。Nano 锁单语种、不支持粤英混说，本场景本就不合适。

## 2. CAM++ 说话人模型声纹退化
- 现象：不同说话人的 embedding 余弦相似度 ≈ 0.99，聚类分不开人（全并成一个）。
- 根因：funasr 1.3.14 自带 CAM++ 在本环境声纹退化。
- 解决：改用 **SpeechBrain ECAPA-TDNN**（`spkrec-ecapa-voxceleb`），192 维向量，区分正确。

## 3. HuggingFace 缓存是软链
- 现象：`cp -R models/...` 后目标文件断链、加载报 `FileNotFound`。
- 根因：HF snapshot 目录里模型文件是符号链接。
- 解决：用 **`cp -RL`**（跟随链接复制真实文件）。同样适用于 modelscope 缓存。

## 4. ECAPA 的 hyperparams.yaml 含远程引用
- 现象：`EncoderClassifier.from_hparams` 加载时尝试联网拉 `pretrained_path`。
- 解决：加载前把 `pretrained_path:` 改写为本地绝对路径（脚本 `patch_ecapa_local()` 幂等处理）。

## 5. funasr 不要用 `iic/...` 模型 id
- 现象：设了离线变量仍触发 `Check update` / 联网解析。
- 根因：带 `/` 的 id 会让 funasr 走 modelscope 解析。
- 解决：`AutoModel(model=本地目录路径, disable_update=True)`，funasr 从 `config.yaml` 判定模型类，完全不联网。

## 6. 离线环境变量必须在 import 之前设置
- 现象：晚设一拍仍联网。
- 解决：`MODELSCOPE_OFFLINE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1` 必须在 `import funasr`（及任何模型库）**之前**。脚本顶部 setdefault 双保险，`run_offline.sh` 也 export。

## 7. 聚类不能贪心/用 centroid
- 现象：greedy 聚类把 189 段切成 315 个"说话人"；`AgglomerativeClustering` 的 `centroids` 列表 `.T` 报错。
- 解决：`AgglomerativeClustering(n_clusters=None, metric="precomputed", linkage="average", distance_threshold=thr)`，
  扫 thr∈[0.3,0.7]，取首个得 2–10 簇的阈值；再把 tiny 簇（时长<60s 且段数<3）并入最近主要说话人。

## 8. 校对重解码要"先剪枝再批处理"
- 现象：对全部 189 段逐段 `asr.generate()`（189 次串行），慢且信噪比低（46% "不同"里大多是良性语码波动）。
- 解决：先跑扫描器取嫌疑段（最终仅 ~8%），内存切片后**一次** `generate(input=[...])` 批量解码。
  实测：同等 16 段量下批处理 ≈ 1.0× —— 真正的加速来自范围剪枝（省 92% 解码），非批处理本身。
  批处理对长段落 / 大 batch 才有显著收益。

## 9. ct-punc 在英文复合词中间误插逗号
- 现象：`trouble, shooting`、`mobile, API`、`health, check`、`auto, scaling, group`、`00 : 44`。
- 解决：标点后过一道 `finalize_md.py` 的 REJOIN 正则，重新合并复合词 + 时间戳。

## 10. SenseVoice 不输出标点
- 现象：纪要是一整段无标点裸文本。
- 解决：接 ct-punc 标点恢复模型（独立后处理步骤）。管线内置：models/punc 存在即自动启用，删掉则降级无标点。

## 11. 语种标签 3 字母被漏正则
- 现象：`<\|yue\|>`（3 字母）没被 `[a-z]{2}` 正则捕获，语种全标错。
- 解决：用语种白名单 `<|(yue|zh|en|ja|ko|auto)|>`。

## 12. tokio/torchaudio 接口变动
- 现象：`torchaudio.info()` 在 2.13 被移除导致取时长报错。
- 解决：用标准库 `wave` 或 `ffprobe` 读时长/采样率，不依赖 torchaudio。

## 13. glossary 的 `\b` 词边界在中文里失效
- 现象：词表规则用 `\b(p h p)\b` 之类，粤语里逐字母读出的缩写（`e c two`、`c p u`、`p h p`）几乎全漏匹配，只命中 3 处。
- 根因：Python 正则把 CJK 字符也当「单词字符」，`\b` 在「中文↔字母」边界不触发，acronym 被夹在中文中间时前后都不是非词字符。
- 解决：**全部改用 ASCII 字母负向环视** `(?<![A-Za-z]) … (?![A-Za-z])`，让中文/空格/标点都算边界，同时仍挡住真词内部误改（`bloom`、`xphp` 不被碰）。`glossary.py` 的 27 条规则与 `BUILTIN` 回退列表都用此写法。

## 14. OOM 被读成单 `o`（`o m`）漏匹配
- 现象：转写把 OOM 念成 `o m`（中间一个 o），规则 `o\s*o\s*m` 要求至少两个 o，匹配不到。
- 解决：规则放宽成 `o\s*o?\s*m`（接受 1~2 个 o）。单测：`o m`→`OOM` 生效，`bloom`/`xoom` 仍不动。
- 经验：ASR 对缩写字母常漏读/多读，词表规则对 o/m/p/h 这类短字母要容忍 1~2 个重复与空格。

## 15. `check_env.sh` 运行前环境与自动初始化
- 现象：直接 `bash run_offline.sh` 在「没 venv / 没 ffmpeg / 没模型」的机器上会直接崩（ cryptic 报错）。
- 解决：`run_offline.sh` 开头先跑 `scripts/check_env.sh`，自动补齐三类缺失：
  1. **venv**：优先复用 `$PY` / 脚本同级 `.venv` / 已装 funasr 的 venv（避免重复装 3GB）；都无则新建 `.venv` 并按 `requirements.txt` 安装依赖。
  2. **ffmpeg**：缺失则尝试 `brew install ffmpeg`(macOS) / `apt-get`/`yum`(Linux)；都不行报明确指引。
  3. **模型权重**：`sensevoice`/`fsmn-vad`/`ecapa` 必需，`punc` 可选。缺且**联网** → 自动调 `provision_models.py --models … --skip-deps --skip-venv --no-verify` 下载补齐；缺且**离线** → 报错并给出精确修复命令（联网机跑 provision 或 `--pack` 后拷来校验），不静默失败。
- 注意：`check_env.sh` 调 provision 时 `--models` 用**逗号**分隔（provision 解析用 split(",")），且必须带 `--skip-deps --skip-venv --no-verify`，否则会因「严格 verify 要求 punc 存在」而退出 1 把整个检查脚本打断。
- 自检用法：`bash check_env.sh --check-only`（只报告不改）、`bash check_env.sh --offline`（不下载模型）。离线目标机建议先 `--offline` 预检确认软件环境，再按指引补权重。
- `offline_transcribe.py` 也内置了 `preflight()`：直跑时若缺 ffmpeg 或必需模型目录，打印可执行指引后退出 2，不会中途崩。

