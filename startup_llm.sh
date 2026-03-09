#!/bin/bash
exec > >(tee -a /var/log/startup.log) 2>&1

# ================= ВЫБОР МОДЕЛИ =================
# Эти значения будут заменены из .env файла (launcher)
export MODEL_REPO="{{MODEL_REPO}}"
export GGUF_FILE="{{GGUF_FILE}}"
# =====================================================

export HF_HOME="/workspace/.cache/huggingface"
export HF_TOKEN="{{HF_TOKEN}}"

echo "Обновление системы..."
export DEBIAN_FRONTEND=noninteractive
apt-get update && apt-get install -y git wget curl aria2 python3-pip net-tools tmux
apt-get clean && rm -rf /var/lib/apt/lists/*

echo "Установка зависимостей..."
pip install -U pip openai "huggingface_hub<1.0" hf_transfer

# Логика скачивания
mkdir -p /workspace/model
if [ -n "$GGUF_FILE" ]; then
    echo "Скачивание GGUF файла: $GGUF_FILE из $MODEL_REPO..."
    HF_HUB_ENABLE_HF_TRANSFER=1 hf download $MODEL_REPO $GGUF_FILE --token $HF_TOKEN --local-dir /workspace/model
    VLLM_MODEL="/workspace/model/$GGUF_FILE"
    VLLM_ARGS="--tokenizer $MODEL_REPO"
else
    echo "Скачивание стандартной модели: $MODEL_REPO..."
    HF_HUB_ENABLE_HF_TRANSFER=1 hf download $MODEL_REPO --token $HF_TOKEN
    VLLM_MODEL="$MODEL_REPO"
    VLLM_ARGS="--quantization fp8"
fi

echo "========================================================================"
echo "ЗАПУСК vLLM СЕРВЕРА..."
echo "========================================================================"

python3 -u -m vllm.entrypoints.openai.api_server \
    --model $VLLM_MODEL \
    $VLLM_ARGS \
    --max-model-len 131072 \
    --gpu-memory-utilization 0.95 \
    --kv-cache-dtype fp8 \
    --enable-prefix-caching \
    --max-cudagraph-capture-size 64 \
    --max-num-batched-tokens 4096 \
    --host 0.0.0.0 --port 8001