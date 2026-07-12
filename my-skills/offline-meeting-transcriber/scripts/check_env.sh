#!/bin/bash
# check_env.sh —— 离线会议转写管线 · 运行前环境检查与自动初始化
# ====================================================================
# 在 run_offline.sh 开头被调用；也可单独执行做 pre-flight 自检：
#   bash check_env.sh            # 检查并在缺失时自动安装/补齐
#   bash check_env.sh --check-only   # 只报告不改动（CI / 预检）
#   bash check_env.sh --offline      # 不尝试下载模型权重（仅装软件环境）
#   bash check_env.sh --help
#
# 检查项：
#   1. Python venv：优先复用 $PY / 脚本同级 .venv / 已装 funasr 的 venv；
#      都不可用则创建 <脚本>/.venv 并按 requirements.txt 安装依赖。
#   2. ffmpeg：缺失则尝试 brew(macOS) / apt / yum(Linux) 安装。
#   3. 模型权重：sensevoice / fsmn-vad / ecapa 必需，punc 可选。
#      缺失且联网 → 自动调用 provision_models.py 下载补齐；
#      缺失且离线 → 打印明确修复命令后退出。
#
# 成功时把可用 python 路径写入 <脚本>/.resolved_python，供 run_offline.sh 读取。
# 设计原则：全部离线优先；联网仅用于一次性补齐，补齐后断网可跑。
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REQ="$SCRIPT_DIR/requirements.txt"
VENV_DIR="$SCRIPT_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"
PROVISION="$SCRIPT_DIR/provision_models.py"
RESOLVED_FILE="$SCRIPT_DIR/.resolved_python"

CHECK_ONLY=0
FORCE_OFFLINE=0
for a in "$@"; do
  case "$a" in
    --check-only) CHECK_ONLY=1 ;;
    --offline)    FORCE_OFFLINE=1 ;;
    --help|-h)    sed -n '2,20p' "$0"; exit 0 ;;
  esac
done

USABLE_PY=""

log()  { echo "[env] $*"; }
ok()   { echo "[env] ✓ $*"; }
warn() { echo "[env] ⚠ $*"; }
err()  { echo "[env] ✗ $*"; }

# ---------------------------------------------------------------------------
# 1. 解析 / 创建 Python 环境
# ---------------------------------------------------------------------------
resolve_python() {
  USABLE_PY=""
  local cands=()
  if [ -n "${PY:-}" ]; then cands+=("$PY"); fi
  if [ -x "$VENV_PY" ]; then cands+=("$VENV_PY"); fi
  # 扫描 managed workbuddy venv：若已有装好 funasr 的，直接复用，避免重复装 3GB
  for p in "$HOME"/.workbuddy/binaries/python/envs/*/bin/python; do
    [ -x "$p" ] && cands+=("$p")
  done
  local c
  if [ ${#cands[@]} -gt 0 ]; then
    for c in "${cands[@]}"; do
      if "$c" -c "import funasr, speechbrain, sklearn, numpy, torch, jieba" >/dev/null 2>&1; then
        USABLE_PY="$c"; return 0
      fi
    done
  fi
  return 1
}

ensure_venv() {
  if resolve_python; then
    ok "Python 环境就绪: $USABLE_PY"
    return 0
  fi
  if [ "$CHECK_ONLY" -eq 1 ]; then
    err "未找到可用 Python 环境（需要含 funasr/speechbrain 的 venv）"
    return 1
  fi
  local base_py="${PY:-$(command -v python3)}"
  if [ -z "$base_py" ]; then
    err "找不到 python3，无法创建 venv"; return 1
  fi
  log "创建 venv: $VENV_DIR (基解释器 $base_py)"
  "$base_py" -m venv "$VENV_DIR"
  VENV_PY="$VENV_DIR/bin/python"
  "$VENV_PY" -m pip install -U pip wheel setuptools
  log "按 requirements.txt 安装依赖（首次约需几分钟，取决于网络）…"
  "$VENV_PY" -m pip install -r "$REQ"
  USABLE_PY="$VENV_PY"
  ok "venv 创建并安装依赖完成: $USABLE_PY"
  return 0
}

# ---------------------------------------------------------------------------
# 2. ffmpeg
# ---------------------------------------------------------------------------
check_ffmpeg() {
  if command -v ffmpeg >/dev/null 2>&1; then
    ok "ffmpeg: $(command -v ffmpeg)"
    return 0
  fi
  warn "ffmpeg 缺失"
  if [ "$CHECK_ONLY" -eq 1 ]; then
    err "ffmpeg 未安装（macOS: brew install ffmpeg；Linux: apt-get install ffmpeg）"
    return 1
  fi
  log "尝试安装 ffmpeg…"
  local os="$(uname)"
  if [ "$os" = "Darwin" ]; then
    if command -v brew >/dev/null 2>&1; then brew install ffmpeg
    else err "macOS 无 Homebrew，请先安装 brew 或手动安装 ffmpeg"; return 1; fi
  elif [ "$os" = "Linux" ]; then
    if command -v apt-get >/dev/null 2>&1; then sudo apt-get update && sudo apt-get install -y ffmpeg
    elif command -v yum >/dev/null 2>&1; then sudo yum install -y ffmpeg
    else err "Linux 无 apt/yum，请手动安装 ffmpeg"; return 1; fi
  else
    err "未知系统，请手动安装 ffmpeg"; return 1
  fi
  if command -v ffmpeg >/dev/null 2>&1; then ok "ffmpeg 安装完成"; return 0
  else err "ffmpeg 安装后仍不可用，请手动安装"; return 1; fi
}

# ---------------------------------------------------------------------------
# 3. 模型权重
# ---------------------------------------------------------------------------
REQUIRED_MODELS="sensevoice fsmn-vad ecapa"

net_ok() {
  [ -z "$USABLE_PY" ] && return 1
  "$USABLE_PY" - <<'PY' >/dev/null 2>&1
import urllib.request, socket
socket.setdefaulttimeout(4)
for u in ("https://www.modelscope.cn", "https://huggingface.co"):
    try:
        urllib.request.urlopen(u, timeout=4)
        break
    except Exception:
        pass
PY
}

check_models() {
  if [ -z "$USABLE_PY" ]; then
    err "Python 环境缺失，无法准备模型权重"
    return 1
  fi
  # --- 必需模型：缺失则阻塞（联网自动下载 / 离线报明确指引） ---
  local m missing=""
  for m in $REQUIRED_MODELS; do
    if [ ! -d "$SCRIPT_DIR/models/$m" ]; then missing="$missing $m"; fi
  done
  if [ -n "$missing" ]; then
    warn "缺少必需模型权重:$missing"
    if [ "$CHECK_ONLY" -eq 1 ]; then
      err "请用联网环境运行: $USABLE_PY $PROVISION  以准备权重"; return 1
    fi
    if [ "$FORCE_OFFLINE" -eq 1 ] || ! net_ok; then
      err "离线环境无法下载模型权重。"
      err "请在联网机器执行: $USABLE_PY $PROVISION"
      err "或: provision_models.py --pack 打包后拷到本机，再跑 $USABLE_PY $PROVISION --skip-deps --skip-venv --no-download 校验"
      return 1
    fi
    log "检测到联网，自动下载缺失模型…"
    # provision 的 --models 要求逗号分隔；补齐「必需缺失项 + punc(标点，可选但推荐)」；
    # 加 --skip-deps --skip-venv --no-verify：依赖已在 venv 内，且避免严格 verify 因某项缺失而失败。
    local fetch="$missing"
    [ -d "$SCRIPT_DIR/models/punc" ] || fetch="$fetch punc"
    local mlist
    mlist="$(echo "$fetch" | tr -s ' ' ',' | sed 's/^,//; s/,$//')"
    "$USABLE_PY" "$PROVISION" --models "$mlist" --skip-deps --skip-venv --no-verify
    local m2 still=""
    for m2 in $REQUIRED_MODELS; do
      [ ! -d "$SCRIPT_DIR/models/$m2" ] && still="$still $m2"
    done
    if [ -n "$still" ]; then err "模型下载后仍缺失:$still"; return 1; fi
    ok "必需模型权重已准备: sensevoice / fsmn-vad / ecapa"
  else
    ok "必需模型权重齐全: sensevoice / fsmn-vad / ecapa"
  fi

  # --- 可选 punc 标点模型：缺失不阻塞，但联网时顺手补齐 ---
  if [ -d "$SCRIPT_DIR/models/punc" ]; then
    ok "punc 标点模型存在"
    return 0
  fi
  warn "punc 标点模型缺失（纪要退化为无标点，可运行 provision_models.py 补）"
  if [ "$CHECK_ONLY" -eq 1 ]; then
    warn "可运行: $USABLE_PY $PROVISION --models punc 补齐"
    return 0
  fi
  if [ "$FORCE_OFFLINE" -eq 1 ] || ! net_ok; then
    warn "离线环境未拉取 punc；联网后重跑 check_env.sh 可自动补齐"
    return 0
  fi
  log "检测到联网，自动下载 punc 标点模型…"
  "$USABLE_PY" "$PROVISION" --models "punc" --skip-deps --skip-venv --no-verify
  if [ -d "$SCRIPT_DIR/models/punc" ]; then ok "punc 标点模型已补齐"
  else warn "punc 下载失败，纪要退化为无标点（可稍后重跑补齐）"; fi
  return 0
}

# ---------------------------------------------------------------------------
main() {
  log "== 检查运行环境 == 脚本目录: $SCRIPT_DIR"
  local rc=0
  ensure_venv  || rc=1
  check_ffmpeg || rc=1
  check_models || rc=1
  if [ "$rc" -ne 0 ]; then
    err "环境检查未通过，请按上方提示修复后重试。"
    exit 1
  fi
  ok "环境检查通过，可以运行转写。"
  if [ "$CHECK_ONLY" -eq 0 ]; then
    echo "$USABLE_PY" > "$RESOLVED_FILE"
  fi
}

main "$@"
