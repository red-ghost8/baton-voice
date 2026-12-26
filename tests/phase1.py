"""Phase 1 test: Jarvis stays loaded while the workers swap.

    python3 tests/phase1.py

Starts and stops the models itself. Writes the measured numbers to measured.json.
"""
import json
import os
import signal
import sys
import threading
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import models

JARVIS_FILE = "Qwen3.5-4B-Q4_K_M.gguf"
WORKERS = {
    "qwen": "Qwen3.5-9B-Q4_K_M.gguf",
    "gemma": "gemma-4-abliterated-12b.gguf",
    "deephat": "DeepHat-V1-7B-Q4_K_M.gguf",
    "cisco": "foundation-sec-1.1-8b-instruct-q4_k_m.gguf",
}
failures = []


def result(name, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {name}  {detail}", flush=True)
    if not passed:
        failures.append(name)


def forget_cached(file):
    """Drop the RAM copy of a file, so the load time includes the drive."""
    fd = os.open(models.MODELS / file, os.O_RDONLY)
    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    os.close(fd)


def timed(function, *args):
    start = time.time()
    answer = function(*args)
    return round(time.time() - start, 2), answer


def jarvis_seconds():
    return timed(models.ask, "jarvis", "Say hello in five words.", 20)[0]


models.stop()
forget_cached(JARVIS_FILE)
load, _ = timed(models.start)
jarvis_pid = models.model_pids()[JARVIS_FILE]
jarvis_seconds()                                  # first call warms it up
idle = [jarvis_seconds() for _ in range(5)]
table = {"jarvis": {"load_s": load, "mib": models.gpu_memory().get(jarvis_pid)}}

for key, label in (("", "no key"), ("wrong", "wrong key")):
    try:
        models.call("/v1/chat/completions", {"model": "jarvis", "messages": []}, key=key)
        result(f"refused with {label}", False, "it was accepted")
    except urllib.error.HTTPError as error:
        result(f"refused with {label}", error.code == 401, f"HTTP {error.code}")

for name, file in WORKERS.items():
    forget_cached(file)
    try:
        load, _ = timed(models.ask, name, "Say hi.", 1)
    except OSError as error:
        result(f"{name} loads", False, f"{error} (see log/llama-swap.log)")
        continue
    # Jarvis answers while this worker writes a long text
    long_answer = {}
    writer = threading.Thread(target=lambda: long_answer.update(
        models.ask(name, "Explain how TCP works in detail.", 250)))
    writer.start()
    time.sleep(0.5)
    busy = []
    while writer.is_alive():
        seconds = jarvis_seconds()
        if writer.is_alive():                     # count it only if they really overlapped
            busy.append(seconds)
    writer.join()
    pids, memory = models.model_pids(), models.gpu_memory()
    text = (long_answer.get("choices") or [{}])[0].get("message", {})
    text = (text.get("content") or "") + (text.get("reasoning_content") or "")
    table[name] = {
        "load_s": load, "mib": memory.get(pids.get(file)),
        "tokens_per_s": round(long_answer.get("timings", {}).get("predicted_per_second", 0), 1),
        "jarvis_busy_s": max(busy, default=None)}
    result(f"{name} loads and writes", len(text) > 200, repr(text[:90]))
    result(f"Jarvis kept its process with {name}", pids.get(JARVIS_FILE) == jarvis_pid, f"pid {jarvis_pid}")
    result(f"only one worker with {name}", set(pids) == {JARVIS_FILE, file})

# crash: llama-swap dies hard, the model servers stay behind
swap_pid = next(p for p, cmd in models.our_processes().items() if "--model" not in cmd)
os.kill(swap_pid, signal.SIGKILL)
time.sleep(1)
orphans = set(models.our_processes())
print(f"after kill -9: {len(orphans)} model server(s) left behind")
models.start()
now = set(models.our_processes())
result("next start cleans up after a crash", bool(orphans) and not orphans & now)

pids = set(models.our_processes())
models.stop()
result("nothing on the GPU after stop", not pids & set(models.gpu_memory()) and not models.our_processes())

table["jarvis"]["idle_s"] = max(idle)
(models.APP / "measured.json").write_text(json.dumps(table, indent=2) + "\n")
print(json.dumps(table, indent=2))
print("FAILED: " + ", ".join(failures) if failures else "ALL PASSED")
sys.exit(bool(failures))
