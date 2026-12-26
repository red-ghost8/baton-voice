""" "jarvis stop" while a run is going: the owner's real client code and a real jarvisd, on their own socket. About 30 seconds.

    /srv/jarvis/venv/bin/python tests/stop.py
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

APP = Path(__file__).parent.parent
sys.path[:0] = [str(APP), str(APP / "client")]
import runs

signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped from outside"))      # so the clean-up at the end still runs

T = Path(tempfile.mkdtemp())
runs.JOBS, runs.UNIT = T / "jobs", f"jarvis-test-{os.getpid()}-"
SERVER = f"""
import sys; sys.path.insert(0, {str(APP)!r})
from pathlib import Path
import brain, jarvisd, models, runs, workers
T = Path({str(T)!r})
models.RUN = models.LOG = T
jarvisd.SOCKET, workers.ANSWERS, brain.WISHES, brain.CODER_FILES, brain.PROJECTS = T / "jarvis.sock", T / "answers.json", T / "wishes.md", T / "coder.json", T / "projects"
runs.JOBS, runs.UNIT = T / "jobs", {runs.UNIT!r}
jarvisd.serve()
"""
import jarvis as client
client.SOCKET = str(T / "jarvis.sock")
failures, server = [], None


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def start_server():
    global server
    server = subprocess.Popen([sys.executable, "-c", SERVER])
    assert runs.wait(lambda: Path(client.SOCKET).exists(), 10)
    time.sleep(0.3)


def stop_like_the_real_one(command):
    """jarvisd stop: ends the server with SIGTERM. (The real one also unloads the models.)"""
    server.terminate()
    server.wait(5)
    Path(client.SOCKET).unlink(missing_ok=True)
    return 0


def jarvis_stop(*lines):
    """Type these lines at the questions, one per second."""
    read, write = os.pipe()
    sys.stdin = open(read)
    def type_():
        for line in lines:
            time.sleep(1)
            os.write(write, (line + "\n").encode())
    threading.Thread(target=type_).start()
    try:
        client.stop()
    except SystemExit:
        pass


client.jarvisd = stop_like_the_real_one
real_typed = client.typed
client.typed = lambda prompt, seconds=3: real_typed(prompt, seconds)
lab = T / "projects/fake-lab"
lab.mkdir(parents=True)
for file in ("tests/fake_train.py", "jarvis_run.py"):
    shutil.copy(APP / file, lab)
(lab / "task.yaml").write_text("command: /usr/bin/python3 fake_train.py --steps 100000 --pause 0.05 --seed 7\n")
state = lambda: runs.facts(1)["state"]
try:
    start_server()
    print("     ", client.ask({"text": "Start a run of fake lab."})["say"])
    assert runs.wait(lambda: (runs.facts(1)["progress"] or {"step": 0})["step"] > 20, 10)
    for what, lines, wanted in (("no answer: it goes on", [], "running"), ("Enter: it goes on", [""], "running"),
                                ("kill without yes stop: it goes on", ["kill", "yes"], "running"), ("freeze", ["freeze"], "frozen"),
                                ("kill with yes stop", ["kill", "yes stop"], "killed")):
        if wanted == "killed":
            print("     ", client.ask({"text": "Resume run 1."})["say"])
        jarvis_stop(*lines)
        result(what, state() == wanted and server.poll() is not None, state())
        start_server()
    jarvis_stop()
    result("no run: it just stops", server.poll() is not None)
    (lab / "task.yaml").write_text("command: /usr/bin/python3 fake_train.py --steps 60 --pause 0.05 --seed 7\n")
    start_server()
    print("     ", client.ask({"text": "Start a run of fake lab."})["say"])
    jarvis_stop("run")
    assert runs.wait(lambda: runs.facts(2)["state"] == "finished", 15)
    start_server()
    told = client.ask({"news": True})
    result("ended while Jarvis was off: first thing at the next start", "Run 2 of fake-lab finished" in told.get("say", ""), told.get("say"))
    client.ask({"told": told["id"]})
    result("and only once", "id" not in client.ask({"news": True}))
finally:
    server.kill()
    for fact in runs.going():
        runs.kill(fact["number"])
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
