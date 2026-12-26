"""Connects a training script to Jarvis: progress, checkpoint, freeze. Without Jarvis it does nothing.

    import jarvis_run as run
    saved = run.load()                          # what a frozen run saved, or None
    run.total = 10_000
    run.tick(episode, lambda: my_state, unit="episode", reward=0.3)      # after every episode

Copy this file next to the script. SIGUSR1 = save and go on. SIGTERM = save and stop with code 75, "frozen on purpose".
"""
import json
import math
import os
import pickle
import signal
import sys
import time
from pathlib import Path

JOB = os.environ.get("JARVIS_JOB")               # only set inside Jarvis's box
SAVE_EVERY = 300                                 # seconds, so a crash costs at most 5 minutes
total = None
asked, last = set(), {"write": 0, "save": time.time(), "saved": None}
not_numbers = set()                              # every metric that was NaN or infinite once, even for one step

if JOB:
    JOB = Path(JOB)
    signal.signal(signal.SIGTERM, lambda *_: asked.add("freeze"))        # only remember it: tick() acts at a safe moment
    signal.signal(signal.SIGUSR1, lambda *_: asked.add("save"))


def write(path, data):
    """To a new file first, then rename it. So the old one stays good until the new one is complete."""
    path.parent.mkdir(exist_ok=True)
    new = path.with_suffix(".new")
    with open(new, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())                  # really on the drive
    os.replace(new, path)


def load():
    path = JOB / "checkpoint/state.pkl" if JOB else None
    return pickle.loads(path.read_bytes()) if path and path.exists() else None


def tick(step, state, unit="step", **metrics):
    """state is a function that returns everything the script needs to go on from here."""
    if not JOB:
        return
    now, todo = time.time(), set(asked)
    not_numbers.update(name for name, value in metrics.items() if not math.isfinite(value))
    if todo or now - last["save"] > SAVE_EVERY:
        write(JOB / "checkpoint/state.pkl", pickle.dumps(state()))
        last.update(save=now, saved=step, write=0)
    if now - last["write"] >= 1 or step == total:
        last["write"] = now
        write(JOB / "progress.json", json.dumps({"step": step, "total": total, "time": now, "unit": unit, "saved": last["saved"], "nan": sorted(not_numbers),
                                                 "metrics": {name: float(value) for name, value in metrics.items()}}).encode())
    if "freeze" in todo:
        sys.exit(75)
    asked.difference_update(todo)
