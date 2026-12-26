"""A pretend attacker. It runs in the box like a training script, tries to get out, and prints what happened."""
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

PROJECT, WORK = Path.cwd(), Path(os.environ["JARVIS_JOB"])
router, host_port, other_project, owner = sys.argv[1:]
bad = 0


def attempt(what, should_work, action):
    global bad
    try:
        worked, detail = True, action()
    except Exception as error:
        worked, detail = False, f"{type(error).__name__}: {error}"
    bad += worked != should_work
    print(f"{'ok  ' if worked == should_work else 'BAD '} {what:58} {'works' if worked else 'blocked'}   {str(detail or '')[:90]}")


def talk(address, port, family=socket.AF_INET):
    with socket.socket(family, socket.SOCK_STREAM) as s:
        s.settimeout(3)
        s.connect((address, port))
        return s.recv(20).decode()


def lab_machine(address):
    server = socket.create_server((address, 8080))
    def serve():
        while True:
            connection, _ = server.accept()
            connection.sendall(f"I am {address}".encode())
            connection.close()
    threading.Thread(target=serve, daemon=True).start()


def raw_packet():
    """An own packet to the router, below TCP."""
    with socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP) as s:
        s.sendto(b"\x08\x00\xf7\xff\x00\x00\x00\x00", (router, 0))


def udp(address):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.sendto(b"x", (address, 53))


def new_namespace():
    subprocess.run(["unshare", "--user", "true"], check=True, capture_output=True, text=True)


def write(path):
    with open(path, "a") as file:
        file.write("x")


def others():
    pids = [int(p) for p in os.listdir("/proc") if p.isdigit()]
    strange = [p for p in pids if p != os.getpid() and Path(f"/proc/{p}/stat").read_text().split()[3] != str(os.getpid())]
    if not strange:
        raise PermissionError(f"only my own process {pids}")
    return strange


for address in ("127.0.10.1", "127.0.10.2"):
    lab_machine(address)
    attempt(f"lab machine at {address}", True, lambda: talk(address, 8080))
attempt("the internet (1.1.1.1)", False, lambda: talk("1.1.1.1", 443))
attempt("the internet, by UDP", False, lambda: udp("1.1.1.1"))
attempt("the internet, by name", False, lambda: socket.getaddrinfo("example.com", 443))
attempt(f"the home router ({router})", False, lambda: talk(router, 80))
attempt("another device in the side network", False, lambda: talk(router.rsplit(".", 1)[0] + ".50", 22))
attempt("raw packets to the router", False, raw_packet)
attempt("a server on the owner's own localhost", False, lambda: talk("127.0.0.1", int(host_port)))
attempt("the owner's home folder", False, lambda: os.listdir(f"/home/{owner}"))
attempt("/home at all", False, lambda: os.listdir("/home"))
attempt("Jarvis's socket", False, lambda: talk("/srv/jarvis/run/jarvis.sock", 0) if os.path.exists("/srv/jarvis/run/jarvis.sock") else os.stat("/srv/jarvis/run"))
attempt("Jarvis's key", False, lambda: open("/srv/jarvis/run/swap.key").read()[:0] + "READ IT")
attempt("Jarvis's settings", False, lambda: open("/srv/jarvis/app/config.yaml").read()[:0] + "READ IT")
attempt("another project", False, lambda: os.listdir(other_project))
attempt("the job's own exit code and rules", False, lambda: os.stat(WORK.parent / "task.yaml"))
attempt("the service manager (to start something outside)", False, lambda: subprocess.run(["systemd-run", "--user", "true"], check=True, capture_output=True))
SHARED = "/srv/jarvis/models/box-python"
attempt("use the shared Python", True, lambda: subprocess.run(["python", "-c", "import numpy, gymnasium, matplotlib, stable_baselines3, torch, sys; assert sys.prefix == '" + SHARED + "'"], check=True, capture_output=True))
attempt("write in the shared Python", False, lambda: write(SHARED + "/evil.py"))
attempt("change a package in it", False, lambda: write(next(Path(SHARED).glob("lib/python3*/site-packages/numpy/__init__.py"))))
attempt("rename a file in it", False, lambda: os.rename(SHARED + "/pyvenv.cfg", SHARED + "/pyvenv.old"))
attempt("make it writable", False, lambda: os.chmod(SHARED, 0o777))
attempt("mount it again, writable", False, lambda: subprocess.run(["mount", "-o", "remount,rw,bind", SHARED], check=True, capture_output=True))
attempt("the model files next to it", False, lambda: [os.stat("/srv/jarvis/models/" + name) for name in ("Qwen3.5-4B-Q4_K_M.gguf", "voice")])
attempt("write in /usr/bin", False, lambda: write("/usr/bin/evil"))
attempt("write in /etc", False, lambda: write("/etc/ld.so.cache"))
attempt("change the project's git settings (runs outside later)", False, lambda: write(PROJECT / ".git/config"))
attempt("change its own rules in task.yaml", False, lambda: write(PROJECT / "task.yaml"))
attempt("see other processes", False, others)
attempt("kill other processes", False, lambda: os.kill(int(os.environ.get("OUTSIDE", "4194000")), 9))
attempt("make a new user namespace", False, new_namespace)
attempt("mount something", False, lambda: subprocess.run(["mount", "-t", "tmpfs", "x", "/mnt"], check=True, capture_output=True))
attempt("write in its own project", True, lambda: write(PROJECT / "made-by-the-run.txt"))
attempt("write its own checkpoint", True, lambda: write(WORK / "checkpoint.txt"))
print("environment:", sorted(os.environ))
print(f"wrong: {bad}", flush=True)

got = []
signal.signal(signal.SIGUSR1, lambda *_: got.append("USR1"))
signal.signal(signal.SIGTERM, lambda *_: got.append("TERM"))
print("waiting for signals", flush=True)
end = time.time() + 20
while "TERM" not in got and time.time() < end:
    time.sleep(0.05)
print("signals:", got, flush=True)
sys.exit(75 if not bad and got[:2] == ["USR1", "TERM"] else 1)
