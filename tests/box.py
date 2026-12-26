"""The closed box, with a pretend attacker inside. A few seconds, no models needed.

    /srv/jarvis/venv/bin/python tests/box.py
"""
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import yaml

APP = Path(__file__).parent.parent
sys.path.insert(0, str(APP))
import wrapper

T = Path(tempfile.mkdtemp())
failures = []
owner = yaml.safe_load((APP / "config.yaml").read_text())["owner"]


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def job(name, command, box=None):
    """Run a command in the box, the way systemd would start the wrapper. Returns (job folder, process)."""
    folder, project = T / "jobs" / name, T / "projects" / name
    (folder / "work").mkdir(parents=True)
    (project / ".git").mkdir(parents=True)
    (project / ".git/config").write_text("")
    (project / "task.yaml").write_text("")
    shutil.copy(APP / "tests/attacker.py", project)
    (folder / "task.yaml").write_text(yaml.safe_dump({"folder": str(project), "command": command}))
    code = f"import sys; sys.path.insert(0, {str(APP)!r}); import wrapper; from pathlib import Path\n{box or ''}\nwrapper.main(Path({str(folder)!r}))"
    return folder, subprocess.Popen([sys.executable, "-c", code])


def wait_for(path, text="", seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        if path.exists() and text in path.read_text():
            return True
        time.sleep(0.05)
    return False


# a server on this PC's localhost that would answer
server = socket.create_server(("127.0.0.1", 0))
def serve():
    while True:
        connection, _ = server.accept()
        connection.sendall(b"HOST!")
        connection.close()
threading.Thread(target=serve, daemon=True).start()
(T / "projects/other").mkdir(parents=True)
(T / "projects/other/secret.txt").write_text("secret")

arguments = [wrapper.router(), str(server.getsockname()[1]), str(T / "projects/other"), owner]
result("outside the box, that server answers", socket.create_connection(server.getsockname()).recv(9) == b"HOST!")
folder, process = job("attacker", ["/usr/bin/python3", "attacker.py", *arguments])
wait_for(folder / "output.log", "waiting for signals")
process.send_signal(signal.SIGUSR1)
time.sleep(0.5)
process.send_signal(signal.SIGTERM)
process.wait(20)
print((folder / "output.log").read_text())
log, ended = (folder / "output.log").read_text(), yaml.safe_load((folder / "exit.json").read_text())
result("nothing got out", "wrong: 0" in log)
result("both signals arrived, exit code 75", ended["code"] == 75, ended)

# take one protection away on purpose: the check inside must stop the run
ALTER = "real = wrapper.box\nwrapper.box = lambda *a: "
for what, change, wanted in (
        ("with a network", "[p for p in real(*a) if p != '--unshare-all'] + ['--unshare-pid', '--unshare-ipc']", "more than the loopback network"),
        ("with /home", "[*real(*a), '--ro-bind', '/home', '/home']", "your home folder"),
        ("with my program", f"[*real(*a), '--ro-bind', '/srv/jarvis/app', '/srv/jarvis/app']", "my own program")):
    folder, process = job(what.replace(" ", "-").replace("/", ""), ["/usr/bin/python3", "-c", "open('it-ran', 'w')"], ALTER + change)
    process.wait(20)
    said = yaml.safe_load((folder / "box.json").read_text()).get("failed", "NOT CAUGHT")
    ran = list((T / "projects").glob("*/it-ran"))
    result(f"a box {what} is stopped", wanted in said and not ran, said)

folder, process = job("no-bwrap", ["/usr/bin/true"], "import os; os.environ['PATH'] = '/nowhere'")
process.wait(20)
said = yaml.safe_load((folder / "box.json").read_text()).get("failed", "NOT CAUGHT")
result("without bwrap there is no run", "could not build the box" in said, said)
venv = T / "projects/own-venv"
(venv / ".venv").mkdir(parents=True)
result("a project with its own .venv doesn't get the shared one", str(wrapper.PYTHON) not in " ".join(wrapper.box(venv, T, 3)) and str(wrapper.PYTHON) in " ".join(wrapper.box(T / "projects/other", T, 3)))
folder, project = T / "jobs/link", T / "projects/link"
project.mkdir()
(project / ".venv").symlink_to("/srv/jarvis/app")
try:
    wrapper.box(project, folder, 3)
    result("a link in the project is not opened", False)
except OSError as error:
    result("a link in the project is not opened", True, error)
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
