import subprocess
import json
import sys
import os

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

def run_cmd(cmd):
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if result.returncode != 0:
        return None
    return result.stdout.strip()

def main():
    load_dotenv()
    hf_token = os.getenv("HF_TOKEN", "")

    if len(sys.argv) < 2:
        print("Использование: python3 change_model.py <ModelRepo> [GGUF_Filename]")
        print("Примеры:")
        print("  python3 change_model.py Qwen/Qwen3.5-27B-FP8")
        print("  python3 change_model.py bartowski/Llama-3.1-8B-Instruct-GGUF Llama-3.1-8B-Instruct-Q4_K_M.gguf")
        return

    model_repo = sys.argv[1]
    gguf_file = sys.argv[2] if len(sys.argv) > 2 else ""

    print(f"🔍 Ищем активный инстанс Vast.ai...")
    instances_json = run_cmd("vastai show instances --raw")
    if not instances_json:
        print("❌ Не удалось получить список инстансов. Проверь vastai CLI.")
        return

    try:
        instances = json.loads(instances_json)
    except:
        print("❌ Ошибка парсинга вывода vastai.")
        return

    # Ищем инстанс, который сейчас запущен
    active_inst = None
    for inst in instances:
        if inst.get('actual_status') == 'running' and inst.get('ssh_host'):
            active_inst = inst
            break

    if not active_inst:
        print("❌ Активных инстансов не найдено. Сначала запусти vast_launcher_llm.py.")
        return

    instance_id = active_inst['id']
    ssh_host = active_inst['ssh_host']
    ssh_port = active_inst['ssh_port']

    print(f"✅ Найдена активная машина {instance_id} ({ssh_host}:{ssh_port})")

    ssh_flags = "-o BatchMode=yes -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no"

    # Проверяем наличие скрипта управления на сервере
    check_cmd = f"ssh -p {ssh_port} {ssh_flags} root@{ssh_host} '[ -f /workspace/manage_vllm.sh ]'"
    check_res = subprocess.run(check_cmd, shell=True)

    if check_res.returncode != 0:
        print("⚠️ Скрипт управления не найден на сервере. Устанавливаем...")
        local_mgr = os.path.join(os.path.dirname(os.path.abspath(__file__)), "manage_vllm_remote.sh")
        if not os.path.exists(local_mgr):
            print(f"❌ Локальный файл {local_mgr} не найден!")
            return

        upload_cmd = f"scp -P {ssh_port} {ssh_flags} {local_mgr} root@{ssh_host}:/workspace/manage_vllm.sh"
        if subprocess.run(upload_cmd, shell=True).returncode == 0:
            subprocess.run(f"ssh -p {ssh_port} {ssh_flags} root@{ssh_host} 'chmod +x /workspace/manage_vllm.sh'", shell=True)
            print("✅ Скрипт успешно установлен.")
        else:
            print("❌ Не удалось загрузить скрипт на сервер.")
            return

    print(f"🚀 Даем команду на смену модели на {model_repo} {gguf_file}...")
    change_cmd = f"ssh -p {ssh_port} {ssh_flags} root@{ssh_host} '/workspace/manage_vllm.sh \"{model_repo}\" \"{gguf_file}\" \"{hf_token}\"'"

    # Запускаем команду и стримим вывод
    process = subprocess.Popen(change_cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    for line in iter(process.stdout.readline, ''):
        print(f"{line}", end='')

    process.wait()

    if process.returncode == 0:
        print("\n" + "="*50)
        print("✅ Команда на переключение модели успешно отправлена!")
        print("📈 Проверь логи в основном окне лаунчера.")
        print("="*50)
    else:
        print(f"\n❌ Ошибка при выполнении команды по SSH (код {process.returncode})")

if __name__ == "__main__":
    main()
