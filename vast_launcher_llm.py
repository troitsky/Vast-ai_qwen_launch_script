import subprocess
import json
import time
import urllib.request
import os
import atexit
import signal
import sys
import threading

# ================= CONFIGURATION LOADER =================
def load_dotenv():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(env_path):
        with open(env_path, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"): continue
                if "=" in line:
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key.strip(), value.strip())

load_dotenv()

MAX_PRICE_PER_HOUR = float(os.getenv("MAX_PRICE_PER_HOUR", "1.00"))
DISK_SIZE_GB = int(os.getenv("DISK_SIZE_GB", "60"))
DOCKER_IMAGE = os.getenv("DOCKER_IMAGE", "vllm/vllm-openai:latest")
IDLE_TIMEOUT_SECONDS = int(os.getenv("IDLE_TIMEOUT_SECONDS", "7200"))
HF_TOKEN = os.getenv("HF_TOKEN", "")
MODEL_REPO = os.getenv("MODEL_REPO", "Qwen/Qwen3.5-35B-A3B-FP8")
GGUF_FILE = os.getenv("GGUF_FILE", "")
# ========================================================

instance_id = None
tunnel_proc = None
tail_proc = None
last_activity_time = time.time()
last_notification_time = 0
stop_watchdog = threading.Event()

def run_cmd(cmd):
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if result.returncode != 0 and not result.stdout.strip():
        return result.stderr.strip()
    return result.stdout.strip()

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__ if '__file__' in globals() else sys.argv[0]))

def cleanup():
    global instance_id, tunnel_proc, tail_proc
    log_path = os.path.join(SCRIPT_DIR, "destruction_log.txt")
    with open(log_path, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} - Cleanup triggered. Instance ID: {instance_id}\n")

    if instance_id:
        print("\n💣 Уничтожаем инстанс для остановки биллинга...")
        os.system(f"vastai destroy instance {instance_id}")
        instance_id = None
        print("✅ Инстанс успешно уничтожен!")

    if tunnel_proc: tunnel_proc.terminate()
    if tail_proc: tail_proc.terminate()

def handle_exit_signal(signum, frame):
    print(f"\n⚠️ Скрипт прерван (сигнал {signum})! Экстренное уничтожение...")
    stop_watchdog.set()
    sys.exit(0)

def watchdog_timer():
    global last_activity_time, last_notification_time
    while not stop_watchdog.is_set():
        now = time.time()
        elapsed = now - last_activity_time
        remaining = IDLE_TIMEOUT_SECONDS - elapsed

        if elapsed > IDLE_TIMEOUT_SECONDS:
            print(f"\n⏰ ТАЙМАУТ: Нет активности более {IDLE_TIMEOUT_SECONDS/3600:.1f} часов.")
            cleanup()
            os._exit(0)

        if remaining <= 3600 and (now - last_notification_time >= 600):
            print(f"\n⚠️ ВНИМАНИЕ: Нет активности. Инстанс будет уничтожен через {int(remaining/60)} минут.")
            last_notification_time = now

        time.sleep(30)

def monitor_logs(proc):
    global last_activity_time, last_notification_time
    for line in iter(proc.stdout.readline, ''):
        if not line: break
        print(line, end='', flush=True)

        # Паттерны активности сервера vLLM
        activity_indicators =["POST /v1/", "GET /v1/", "tokens/s", "Avg prompt throughput", "Downloading", "Loading safetensors"]
        if any(indicator in line for indicator in activity_indicators):
            last_activity_time = time.time()
            last_notification_time = 0

atexit.register(cleanup)
signal.signal(signal.SIGHUP, handle_exit_signal)
signal.signal(signal.SIGINT, handle_exit_signal)
signal.signal(signal.SIGTERM, handle_exit_signal)

def main():
    global instance_id, tunnel_proc, tail_proc

    print(f"🔍 Ищем дата-центровую видеокарту L40/L40S (48GB VRAM) до ${MAX_PRICE_PER_HOUR}/ч...")
    search_cmd = f"vastai search offers 'gpu_name in [L40,L40S] verified=True dph<={MAX_PRICE_PER_HOUR} inet_down>=500 reliability>=0.99' -o 'dph' --raw"
    offers_json = run_cmd(search_cmd)

    offers =[]
    try:
        if offers_json:
            offers_parsed = json.loads(offers_json)
            if isinstance(offers_parsed, list): offers.extend(offers_parsed)
    except Exception:
        print("❌ Ошибка парсинга. Проверь API-ключ vastai.")
        return

    if not offers:
        print("❌ Не найдено подходящих серверов L40S в этом бюджете. Попробуй поднять цену.")
        return

    offers.sort(key=lambda x: x.get('dph_total', float('inf')))
    best_offer = offers[0]
    offer_id = best_offer['id']

    print(f"✅ Найдена {best_offer['gpu_name']} за ${best_offer['dph_total']:.3f}/hr. (ID: {offer_id})")

    api_key_path = os.path.expanduser("~/.config/vastai/vast_api_key")
    if not os.path.exists(api_key_path):
        api_key_path = os.path.expanduser("~/.vast_api_key")

    try:
        with open(api_key_path, 'r') as f: api_key = f.read().strip()
    except Exception:
        print("❌ Ошибка чтения ключа Vast.ai.")
        return

    dms_script_content = f"""import time, subprocess, urllib.request, json
API_KEY = "{api_key}"
INSTANCE_ID = {{instance_id}}
TIMEOUT_MINUTES = 15

print(f"Dead Man's Switch activated for instance {{INSTANCE_ID}}")
while True:
    time.sleep(60)
    try:
        # Check for active SSH connections (including tunnels without tty)
        res = subprocess.run("ps aux | grep 'sshd: ' | grep '@' | grep -v grep", shell=True, capture_output=True, text=True)
        if res.stdout.strip(): continue # Someone is connected
    except Exception: pass

    time.sleep(TIMEOUT_MINUTES * 60)
    try:
        res = subprocess.run("ps aux | grep 'sshd: ' | grep '@' | grep -v grep", shell=True, capture_output=True, text=True)
        if res.stdout.strip(): continue # Someone is connected
    except Exception: pass

    req_url = f"https://console.vast.ai/api/v0/instances/{{INSTANCE_ID}}/"
    req = urllib.request.Request(req_url, method="DELETE", headers={{"Authorization": f"Bearer {{API_KEY}}"}})
    try: urllib.request.urlopen(req)
    except Exception: pass
    break
"""

    script_dir = os.path.dirname(os.path.abspath(__file__))
    local_script = os.path.join(script_dir, "startup_llm.sh")
    tmp_onstart = "/tmp/onstart_script.sh"
    tmp_dms = "/tmp/dms.py"

    try:
        with open(local_script, 'r') as f_in: content = f_in.read()

        # Inject environment variables into the script
        remote_mgr_path = os.path.join(script_dir, "manage_vllm_remote.sh")
        with open(remote_mgr_path, 'r') as f_mgr: manage_vllm_content = f_mgr.read()

        replacements = {
            "{{HF_TOKEN}}": HF_TOKEN,
            "{{MODEL_REPO}}": MODEL_REPO,
            "{{GGUF_FILE}}": GGUF_FILE,
            "{{MANAGE_VLLM_CONTENT}}": manage_vllm_content
        }
        for placeholder, value in replacements.items():
            content = content.replace(placeholder, value)

        with open(tmp_onstart, 'w') as f_out: f_out.write(content)
        os.chmod(tmp_onstart, 0o755)
    except Exception as e:
        print(f"❌ Ошибка подготовки onstart-скрипта: {e}")
        return

    create_cmd = f"vastai create instance {offer_id} --image {DOCKER_IMAGE} --disk {DISK_SIZE_GB} --onstart \"{tmp_onstart}\" --ssh --direct --raw"
    create_res = json.loads(run_cmd(create_cmd))
    instance_id = create_res.get('new_contract')

    print(f"✅ Инстанс {instance_id} создается! Ожидаем загрузку...")

    ssh_host, ssh_port = None, None
    while True:
        try:
            instances = json.loads(run_cmd("vastai show instances --raw"))
            inst = next((i for i in instances if i['id'] == instance_id), None)
            if inst and inst.get('actual_status') == 'running' and inst.get('ssh_host'):
                ssh_host, ssh_port = inst['ssh_host'], inst['ssh_port']
                break
        except Exception: pass
        time.sleep(5)

    ssh_base_flags = "-q -o BatchMode=yes -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -o ServerAliveCountMax=3"

    attempts = 0
    while True:
        res = subprocess.run(f"ssh {ssh_base_flags} -p {ssh_port} root@{ssh_host} 'echo ready'", shell=True, capture_output=True, text=True)
        if "ready" in res.stdout: break
        time.sleep(5)
        attempts += 1

    print("☁️ Устанавливаем Cloud-Side Dead Man's Switch...")
    final_dms_content = dms_script_content.replace("{instance_id}", str(instance_id))
    with open(tmp_dms, 'w') as f_out: f_out.write(final_dms_content)
    subprocess.run(f"scp {ssh_base_flags} -P {ssh_port} {tmp_dms} root@{ssh_host}:/root/dms.py", shell=True)
    subprocess.run(f"ssh {ssh_base_flags} -p {ssh_port} root@{ssh_host} 'nohup python3 -u /root/dms.py > /root/dms.log 2>&1 &'", shell=True)

    print("🚇 Поднимаем SSH-туннель для порта 8001...")
    ssh_tunnel_cmd = f"ssh {ssh_base_flags} -N -p {ssh_port} root@{ssh_host} -L 8001:localhost:8001"
    tunnel_proc = subprocess.Popen(ssh_tunnel_cmd, shell=True)

    print("📜 Запуск стрима логов и мониторинга активности...")
    tail_proc = subprocess.Popen(f"ssh {ssh_base_flags} -p {ssh_port} root@{ssh_host} 'tail -f /var/log/startup.log'", shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    threading.Thread(target=monitor_logs, args=(tail_proc,), daemon=True).start()
    threading.Thread(target=watchdog_timer, daemon=True).start()

    print("⏳ Сервер скачивает модель... (vLLM уже установлен, около 1-3 минут)")
    vllm_url = "http://localhost:8001/v1/models"
    while True:
        try:
            req = urllib.request.Request(vllm_url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req) as response:
                if response.status == 200: break
        except Exception: pass
        time.sleep(5)

    print("\n" + "="*55)
    print("🟢 vLLM СЕРВЕР АКТИВЕН НА http://localhost:8001/v1")
    print("⚠️ ДЛЯ УНИЧТОЖЕНИЯ ИНСТАНСА ЗАКРОЙ ТЕРМИНАЛ ИЛИ НАЖМИ ENTER ⚠️")
    print("="*55 + "\n")

    os.system("osascript -e 'display notification \"vLLM Server готов к работе!\" with title \"Vast.ai LLM\"'")
    input("🛑 Нажми ENTER когда полностью закончишь работу, чтобы УНИЧТОЖИТЬ сервер 🛑\n")

if __name__ == "__main__":
    main()