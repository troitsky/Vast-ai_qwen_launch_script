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
apt-get update && apt-get install -y git wget curl aria2 python3-pip net-tools tmux psmisc
apt-get clean && rm -rf /var/lib/apt/lists/*

echo "Установка зависимостей..."
pip install -U pip openai "huggingface_hub[cli]<1.0" hf_transfer

# Создаем скрипт управления vLLM
cat << 'EOF' > /workspace/manage_vllm.sh
{{MANAGE_VLLM_CONTENT}}
EOF

chmod +x /workspace/manage_vllm.sh

# Запускаем мониторинг логов vLLM в основной поток для видимости в лаунчере
touch /var/log/vllm.log
tail -f /var/log/vllm.log &

# Первоначальный запуск
/workspace/manage_vllm.sh "$MODEL_REPO" "$GGUF_FILE" "$HF_TOKEN"

# Держим скрипт живым
wait