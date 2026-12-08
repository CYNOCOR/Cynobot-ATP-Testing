#!/usr/bin/env bash
# Start Cynobot's local Qwen2.5-3B LLM server (llama.cpp) optimized for Debian 13 & macOS.
# Automatically pins to physical CPU cores (e.g., 6 threads on i7 9th Gen 6c/12t)
# and keeps context at 2048 tokens so total RAM stays around ~2.6 GB.
set -euo pipefail
cd "$(dirname "$0")"

MODEL="${1:-${LOCAL_LLM_GGUF:-models/qwen2.5-3b-instruct-q4_k_m.gguf}}"
PORT="${LOCAL_LLM_PORT:-8081}"
CTX="${LOCAL_LLM_CTX:-2048}"

if ! command -v llama-server >/dev/null 2>&1; then
  echo "llama-server not found in PATH."
  echo "Install llama.cpp (e.g. build from https://github.com/ggml-org/llama.cpp or 'brew install llama.cpp')."
  exit 1
fi

if [ ! -f "$MODEL" ]; then
  echo "GGUF model not found at: $MODEL"
  echo "Download Qwen2.5-3B-Instruct Q4_K_M GGUF into models/qwen2.5-3b-instruct-q4_k_m.gguf"
  exit 1
fi

# Detect physical CPU cores (hyperthreading slows down CPU LLM generation on 9th-gen Intel).
if command -v lscpu >/dev/null 2>&1; then
  PHYS_CORES="$(lscpu -p=Core,Socket | grep -v '^#' | sort -u | wc -l)"
elif command -v sysctl >/dev/null 2>&1; then
  PHYS_CORES="$(sysctl -n hw.physicalcpu 2>/dev/null || echo 4)"
else
  PHYS_CORES=4
fi
THREADS="${LOCAL_LLM_THREADS:-$PHYS_CORES}"

export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-2}"

echo "Starting local Cynobot LLM ($MODEL) on 127.0.0.1:$PORT with $THREADS physical-core threads (ctx=$CTX)..."
exec llama-server \
  -m "$MODEL" \
  --host 127.0.0.1 \
  --port "$PORT" \
  --threads "$THREADS" \
  --ctx-size "$CTX" \
  --parallel 1 \
  --batch-size 256
