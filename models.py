"""Start, stop and check the local models.

    python3 models.py start | stop | status | check

jarvisd will use these functions later.
"""
import hashlib
import json
import mmap
import os
import secrets
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path("/srv/jarvis")
APP, BIN, RUN, LOG, MODELS = (ROOT / n for n in ("app", "bin", "run", "log", "models"))
KEY_FILE = RUN / "swap.key"
PORT = 15800
URL = f"http://127.0.0.1:{PORT}"


# --- processes -------------------------------------------------------------

def our_processes():
    """{pid: command line} of our own llama-server and llama-swap processes.

    Two checks: the process belongs to this user, and its program file is in
    /srv/jarvis/bin. So we can never pick up someone else's process.
    """
    found = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            exe = Path(os.readlink(entry / "exe"))
            cmd = (entry / "cmdline").read_bytes().decode(errors="replace").split("\0")
        except OSError:          # it ended while we looked, or it is not ours
            continue
        if exe.is_relative_to(BIN) and exe.name in ("llama-server", "llama-swap"):
            found[int(entry.name)] = cmd
    return found


def model_pids():
    """{model file name: pid} for every running model server."""
    return {Path(cmd[cmd.index("--model") + 1]).name: pid
            for pid, cmd in our_processes().items() if "--model" in cmd}


def gpu_memory():
    """{pid: MiB} for every process that computes on the GPU."""
    out = subprocess.run(
        ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, check=True).stdout
    rows = [line.split(", ") for line in out.splitlines() if line.strip()]
    return {int(pid): int(mib) for pid, mib in rows if mib.isdigit()}


def end_processes(wait=10):
    """Ask our model processes to stop, then force the ones that don't."""
    before = our_processes()
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in our_processes():
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        deadline = time.time() + wait
        while our_processes() and time.time() < deadline:
            time.sleep(0.1)
        if not our_processes():
            break
    return len(before)


# --- talking to llama-swap ---------------------------------------------------

def call(path, body=None, key=None, timeout=180):
    """Send a request to llama-swap and return the JSON answer."""
    key = KEY_FILE.read_text() if key is None else key
    request = urllib.request.Request(URL + path, headers={"Content-Type": "application/json"})
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    if body is not None:
        request.data = json.dumps(body).encode()
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def ask(model, text, max_tokens=200):
    return call("/v1/chat/completions", {
        "model": model, "temperature": 0, "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": text}]})


def running():
    """{model name: state} as llama-swap sees it."""
    return {m["model"]: m["state"] for m in call("/running", timeout=5)["running"]}


def ollama_loaded():
    """Names of models that Ollama holds in memory now."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2) as reply:
            return [m["name"] for m in json.load(reply)["models"]]
    except OSError:              # Ollama is not running
        return []


# --- commands ----------------------------------------------------------------

def start():
    if not os.path.ismount(MODELS):
        sys.exit("The models drive is not mounted on /srv/jarvis/models.")
    left = end_processes()       # after a crash, old servers still hold GPU memory
    if left:
        print(f"Cleaned up {left} old process(es).")
    for name in ollama_loaded():
        print(f"Ollama is holding {name}. To unload it: ollama stop {name}")
    if not KEY_FILE.exists():
        # 0o600: only the jarvis user can read it
        with open(os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_hex(32))
    with open(LOG / "llama-swap.log", "ab") as log:
        process = subprocess.Popen(
            [BIN / "llama-swap", "-config", APP / "llama-swap.yaml",
             "-listen", f"127.0.0.1:{PORT}"],
            env={**os.environ, "JARVIS_SWAP_KEY": KEY_FILE.read_text()},
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True)      # closing the terminal doesn't end it
    deadline = time.time() + 120
    while time.time() < deadline:
        if process.poll() is not None:
            sys.exit(f"llama-swap stopped at once. See {LOG / 'llama-swap.log'}")
        try:
            if running().get("jarvis") == "ready":
                print("Jarvis is loaded.")
                return
        except OSError:          # not listening yet
            pass
        time.sleep(0.2)
    end_processes()
    sys.exit(f"Jarvis did not load in 120 seconds. See {LOG / 'llama-swap.log'}")


def stop():
    pids = set(our_processes())
    end_processes()
    held = pids & set(gpu_memory())
    if our_processes() or held:
        sys.exit(f"Still running or holding GPU memory: {set(our_processes()) | held}")
    print("Stopped. No GPU memory held by Jarvis.")


def status():
    names, memory = model_pids(), gpu_memory()
    if not names:
        print("No model is loaded.")
    for name, pid in names.items():
        print(f"{name}: process {pid}, {memory.get(pid, 'unknown')} MiB")


def sha256_from_disk(path):
    """Checksum of what is really on the drive.

    O_DIRECT skips the copy Linux keeps in RAM. Without it, a file we just
    used could look fine while the drive has damaged it.
    """
    fd = os.open(path, os.O_RDONLY | os.O_DIRECT)
    digest, buffer = hashlib.sha256(), mmap.mmap(-1, 16 * 1024 * 1024)
    try:
        while count := os.readv(fd, [buffer]):
            digest.update(memoryview(buffer)[:count])
    finally:
        os.close(fd)
    return digest.hexdigest()


def check():
    """Compare every model file with app/models.sha256. True if all are fine."""
    wanted = dict(reversed(line.split()) for line in (APP / "models.sha256").read_text().splitlines())

    def verdict(name):
        try:
            return "OK" if sha256_from_disk(MODELS / name) == wanted[name] else "DAMAGED"
        except OSError as error:
            return f"CAN'T READ ({error.strerror})"

    with ThreadPoolExecutor() as pool:
        results = dict(zip(wanted, pool.map(verdict, wanted)))
    for path in MODELS.glob("*.gguf"):
        results.setdefault(path.name, "NO CHECKSUM SAVED")
    for name, result in results.items():
        print(f"{result}: {name}")
    return all(result == "OK" for result in results.values())


if __name__ == "__main__":
    commands = {"start": start, "stop": stop, "status": status, "check": check}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    if commands[sys.argv[1]]() is False:
        sys.exit(1)
