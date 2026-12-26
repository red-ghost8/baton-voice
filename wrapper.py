"""One of these runs around every run, outside the box: it builds the box, passes signals on, and writes down how it ended.

    wrapper.py JOB_FOLDER        (started by runs.py, in its own systemd unit)

A job folder:  task.yaml     what to run (runs.py)          box.json      did the box pass its check?
               pid.json      process ids, start time        exit.json     exit code, end time
               history.jsonl progress over time             output.log    all that the script printed
               told, tell    the owner knows how it ended / wants to hear it     closed   he stopped it to start another one
               work/         the only part the run itself can see: progress.json and checkpoint/
SIGTERM: save and freeze. SIGUSR1: save and go on. SIGINT: kill it without saving.
"""
import json
import math
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import yaml

CHECK = Path(__file__).parent / "box_check.py"
PYTHON = Path("/srv/jarvis/models/box-python")             # the shared Python for projects without their own .venv (box-python.sh)
READ_ONLY = (".git", ".venv", "task.yaml", "NOTES.md")     # in the project: a run may use these, but not change them
FULL = 2e9                       # bytes: with less free space on the drive, a run must save and stop. With less than half of it, it is killed
AGAIN = 2                        # seconds until SIGTERM is sent again: a script that is still loading can miss the first


# --- the box ------------------------------------------------------------------------

def box(project, work, info_fd):
    """The closed box. Nobody can add a network or a folder here from outside; only the owner can, by editing this function."""
    project, work = str(project), str(work)
    shared = [str(PYTHON)] if (PYTHON / "bin/python").exists() and not (Path(project) / ".venv").exists() else []
    command = ["bwrap", "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "--new-session", "--as-pid-1", "--clearenv",
               "--setenv", "PATH", ":".join([*(f"{path}/bin" for path in shared), "/usr/bin"]), "--setenv", "HOME", project, "--setenv", "JARVIS_JOB", work,
               "--setenv", "PYTHONUNBUFFERED", "1", "--setenv", "MPLCONFIGDIR", "/tmp/matplotlib", "--setenv", "XDG_CACHE_HOME", "/tmp/cache",      # or they fill the project
               "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
               "--symlink", "usr/bin", "/bin", "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache",
               "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
               "--bind", project, project, "--bind", work, work, "--ro-bind", str(CHECK), "/box_check.py"]
    for path in shared:                          # to read, never to write
        command += ["--ro-bind", path, path]
    for name in READ_ONLY:
        path = Path(project) / name
        if path.is_symlink():                    # a run could have made it, to look at its target from the next box
            raise OSError(f"{name} in the project is a link, so I don't open it")
        if path.exists():
            command += ["--ro-bind", str(path), str(path)]
    return [*command, "--chdir", project, "--info-fd", str(info_fd)]


def router():
    """The home router's address, or "-" without a network."""
    for line in Path("/proc/net/route").read_text().splitlines()[1:]:
        _, target, gateway, *_ = line.split()
        if target == "00000000" and gateway != "00000000":
            return socket.inet_ntoa(bytes.fromhex(gateway)[::-1])
    return "-"


# --- progress ------------------------------------------------------------------------

def read_progress(work):
    """The script's progress.json: only numbers and a short unit, or None. A run is not trusted, so no links and no big files."""
    try:
        fd = os.open(Path(work) / "progress.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with open(fd) as file:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            data = json.loads(file.read(65536))
        number = lambda value: float(value) if type(value) in (int, float) else None
        unit = str(data.get("unit", "step"))
        nan = data.get("nan") if isinstance(data.get("nan"), list) else []
        metrics = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
        found = {"step": number(data["step"]), "total": number(data.get("total")), "time": number(data["time"]),
                 "saved": number(data.get("saved")), "unit": unit if unit.isalpha() and len(unit) < 20 else "step",
                 "nan": [str(name)[:40] for name in nan[:20]],
                 "metrics": {re.sub(r"[^\w-]+", " ", str(name))[:40]: float(value) for name, value in list(metrics.items())[:20] if type(value) in (int, float)}}
        for name in ("step", "total", "time", "saved"):
            if found[name] is not None and not 0 <= found[name] < 1e15:         # also NaN
                return None
        return found if found["step"] is not None and found["time"] is not None else None
    except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError, OverflowError):
        return None


def write_json(path, data):
    new = path.with_suffix(".new")
    new.write_text(json.dumps(data))
    new.replace(path)                            # never half written


# --- one run ---------------------------------------------------------------------------

def read_all(fd, line=False):
    """Everything until the other side closes it, or only one line. bwrap itself keeps the check's pipe open."""
    with open(fd, "rb") as file:
        return file.readline() if line else file.read()


def main(job):
    asked = set()
    for number in (signal.SIGTERM, signal.SIGUSR1, signal.SIGINT):
        signal.signal(number, lambda number, _: asked.add(number))
    task = yaml.safe_load((job / "task.yaml").read_text())
    made = make_missing(Path(task["folder"]))
    try:
        run_it(job, task, asked)
    finally:
        for path in made:
            if path.exists() and not path.stat().st_size:
                path.unlink()


def make_missing(project):
    """Read-only is only possible for a file that is there. An empty one counts as missing (runs.load_task), so a run can't make its own."""
    made = []
    for name in ("task.yaml", "NOTES.md"):
        try:
            open(project / name, "x").close()
            made.append(project / name)
        except OSError:                                  # it is there. Without the project, box() will say so
            pass
    return made


def run_it(job, task, asked):
    work = job / "work"
    started = time.time()
    info_r, info_w = os.pipe()
    check_r, check_w = os.pipe()
    with open(job / "output.log", "ab") as log, socket.create_server(("127.0.0.1", 0)) as outside:
        try:
            command = [*box(task["folder"], work, info_w), "/usr/bin/python3", "-I", "/box_check.py",
                       str(check_w), router(), str(outside.getsockname()[1]), *task["command"]]
            process = subprocess.Popen(command, pass_fds=[info_w, check_w], stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        except OSError as error:                 # no bwrap, no run
            write_json(job / "box.json", {"failed": f"I could not build the box: {error.strerror or error}"})
            write_json(job / "exit.json", {"code": None, "time": time.time(), "box": True})
            return
        os.close(info_w), os.close(check_w)
        info, answer = read_all(info_r), read_all(check_r, line=True).decode().strip()
    if answer != "ok":
        process.wait()
        write_json(job / "box.json", {"failed": answer or "bwrap could not build the box. The reason is in the output log"})
        write_json(job / "exit.json", {"code": process.returncode, "time": time.time(), "box": True})
        return
    child = json.loads(info)["child-pid"]
    write_json(job / "pid.json", {"wrapper": os.getpid(), "run": child, "started": started})
    write_json(job / "box.json", {"ok": True})

    killed, full, sent_at, sampled_at, last = False, False, 0, 0, None
    while process.poll() is None:
        now, free = time.time(), shutil.disk_usage(job).free
        if free < FULL and not killed:
            full = True
            asked.add(signal.SIGTERM if free > FULL / 2 else signal.SIGINT)
        if signal.SIGINT in asked and not killed:
            killed = True
            os.kill(child, signal.SIGKILL)
        elif signal.SIGTERM in asked and now - sent_at >= AGAIN:
            sent_at = now
            os.kill(child, signal.SIGTERM)
        elif signal.SIGUSR1 in asked:
            asked.discard(signal.SIGUSR1)
            os.kill(child, signal.SIGUSR1)
        if now - sampled_at >= (1 if now - started < 600 else 10):
            sampled_at = now
            last = remember(job, last)
        time.sleep(0.1)
    remember(job, last)
    write_json(job / "exit.json", {"code": process.returncode, "time": time.time(), "killed": killed, "full": full})


def remember(job, last):
    """Add the progress to the history, if there is anything new."""
    progress = read_progress(job / "work")
    if progress and progress != last:
        with open(job / "history.jsonl", "a") as file:
            file.write(json.dumps(progress) + "\n")
    return progress or last


if __name__ == "__main__":
    main(Path(sys.argv[1]))
