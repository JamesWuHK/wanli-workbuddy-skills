#!/bin/bash
# 离线语音转写 + 说话人区分 一键运行（可复用版）
# 用法: bash run_offline.sh <音频文件.m4a/wav/mp3> [输出md]
# 全程强制离线，断网也可运行。
# 运行前先做环境检查与自动初始化（缺 venv/依赖/ffmpeg/模型则自动补齐）。
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# 0) 运行前环境检查 + 自动初始化（缺什么装什么）
bash "$SCRIPT_DIR/check_env.sh"
PY="$(cat "$SCRIPT_DIR/.resolved_python" 2>/dev/null || true)"
if [ -z "$PY" ] || [ ! -x "$PY" ]; then
  echo "环境检查失败：未解析到可用 python，请查看上方 [env] 日志" >&2
  exit 1
fi

# 强制离线：任何库都不允许联网
export MODELSCOPE_OFFLINE=1
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export PYTORCH_ENABLE_MPS_FALLBACK=1

if [ -z "$1" ]; then
  echo "用法: bash run_offline.sh <音频文件> [输出md]"
  echo "提示: 首次运行会自动检查并安装环境（venv / 依赖 / ffmpeg / 模型权重）。"
  exit 1
fi

"$PY" "$SCRIPT_DIR/offline_transcribe.py" "$1" "${2:-}"
echo "=== 完成 ==="
