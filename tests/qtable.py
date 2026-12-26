"""Does the owner's agent still learn exactly the same? Same seeds, same Q-tables: before the change, after it, and with two freezes.

    /srv/jarvis/venv/bin/python tests/qtable.py        about a minute, everything in the box, on copies of rl-lab

It also prints two exact numbers from the owner's own retest.py: a random agent, and the best possible one.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy

APP = Path(__file__).parent.parent
sys.path.insert(0, str(APP))
import runs

LAB, FIRST = runs.PROJECTS / "rl-lab", "75d46e4"          # the commit with his original script
SETTINGS = ["--seeds", "3", "--episodes", "10000", "--first-seed", "7"]
DRIVER = f"""
import sys, numpy, frozenlake as fl
real = fl.train
def train(seed, *more):
    q, exams = real(seed, *more)
    numpy.savez(f"agent{{seed}}.npz", q=q, exams=exams)
    return q, exams
fl.train = train
sys.argv = ["frozenlake.py", *{SETTINGS}]
fl.main()
"""
EXACT = "import retest, numpy; print(retest.exact_score(numpy.zeros((16, 4))), retest.exact_score())"
PARTS = ["before", "after", "frozen"]


def one(part, folder):
    runs.JOBS, runs.UNIT = folder / "jobs", f"jarvis-test-{os.getpid()}-"
    lab = folder / "rl-lab"
    python = str(lab / ".venv/bin/python")
    start = lambda code: runs.start(lab, {"command": [python, "-c", code]})
    try:
        start(DRIVER)
        if part == "frozen":
            for at in (13_000, 24_000):                  # in the middle of the second and the third agent
                assert runs.wait(lambda: (runs.facts(1)["progress"] or {"step": 0})["step"] > at), "too slow"
                print(runs.freeze(1), "|", runs.resume(1), flush=True)
        assert runs.wait(lambda: not runs.going(), 100), "too slow"
        assert runs.facts(1)["state"] == "finished", runs.last_output(1)
        if part == "before":
            start(EXACT)
            assert runs.wait(lambda: not runs.going(), 30)
            print("random agent and best possible:", runs.last_output(2))
    finally:
        for fact in runs.going():
            runs.kill(fact["number"])


if len(sys.argv) > 1:
    sys.exit(one(sys.argv[1], Path(sys.argv[2])))
T, wrong = Path(tempfile.mkdtemp()), 0
for part in PARTS:
    shutil.copytree(LAB, T / part / "rl-lab", symlinks=True)
original = subprocess.run(["git", "-C", LAB, "show", f"{FIRST}:frozenlake.py"], check=True, capture_output=True).stdout
(T / "before/rl-lab/frozenlake.py").write_bytes(original)
started = [subprocess.Popen([sys.executable, __file__, part, str(T / part)]) for part in PARTS]
wrong += sum(process.wait() != 0 for process in started)
tables = {part: [numpy.load(T / part / f"rl-lab/agent{seed}.npz") for seed in (7, 8, 9)] for part in PARTS}
for part in PARTS[1:]:
    for seed, a, b in zip((7, 8, 9), tables["before"], tables[part]):
        same = numpy.array_equal(a["q"], b["q"]) and numpy.array_equal(a["exams"], b["exams"])
        wrong += not same
        print(f"{'PASS' if same else 'FAIL'}  agent {seed}: Q-table and exam scores, before the change and {part}: {'exactly the same' if same else 'DIFFERENT'}")
output = {part: (T / part / "jobs/1/output.log").read_text() for part in PARTS}
same = output["before"] == output["after"]
wrong += not same
print(f"{'PASS' if same else 'FAIL'}  the script prints exactly the same text as before")
print("Q-table of agent 7, first rows:\n", tables["before"][0]["q"][:2], "\n", tables["frozen"][0]["q"][:2])
shutil.rmtree(T)
print("FAILED" if wrong else "ALL PASSED")
sys.exit(bool(wrong))
