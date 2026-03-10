#!/bin/bash
MODEL_REPO=$1
GGUF_FILE=$2
export HF_TOKEN=$3

echo "===================================================="
echo "УПРАВЛЕНИЕ vLLM: Модель=$MODEL_REPO GGUF=$GGUF_FILE"
echo "===================================================="

# 1. Останавливаем текущий vLLM если запущен
pkill -f vllm.entrypoints.openai.api_server
sleep 2

# 2. Очищаем папку с моделью и КЭШ Hugging Face
echo "Очистка диска (модели и кэша)..."
mkdir -p /workspace/model
rm -rf /workspace/model/*
rm -rf /workspace/.cache/huggingface/*
rm -rf /root/.cache/huggingface/*

# 3. Скачиваем новую модель
export HF_HUB_ENABLE_HF_TRANSFER=1
if [ -n "$GGUF_FILE" ]; then
    echo "Скачивание GGUF: $GGUF_FILE из $MODEL_REPO..."
    huggingface-cli download $MODEL_REPO $GGUF_FILE --local-dir /workspace/model --token $HF_TOKEN
    VLLM_MODEL="/workspace/model/$GGUF_FILE"
    VLLM_ARGS="--tokenizer $MODEL_REPO"
else
    echo "Скачивание стандартной модели: $MODEL_REPO..."
    huggingface-cli download $MODEL_REPO --local-dir /workspace/model --token $HF_TOKEN
    VLLM_MODEL="/workspace/model"
    VLLM_ARGS="--quantization fp8"
fi

# 4. Запускаем vLLM в фоновом режиме
echo "ЗАПУСК vLLM СЕРВЕРА..."
nohup python3 -u -m vllm.entrypoints.openai.api_server \
    --model $VLLM_MODEL \
    $VLLM_ARGS \
    --max-model-len 131072 \
    --gpu-memory-utilization 0.90 \
    --kv-cache-dtype fp8 \
    --enable-prefix-caching \
    --max-cudagraph-capture-size 64 \
    --max-num-batched-tokens 4096 \
    --host 0.0.0.0 --port 8001 > /var/log/vllm.log 2>&1 &

echo "vLLM запущен в фоновом режиме. Логи в /var/log/vllm.log"
