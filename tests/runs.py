"""Runs with a fake training script, in the real box and the real service manager. About a minute; Jarvis's model must be loaded.

    /srv/jarvis/venv/bin/python tests/runs.py            all parts at the same time
    /srv/jarvis/venv/bin/python tests/runs.py PART       one: life freeze bad guard survive

Each part has its own folders and unit names, so nothing here touches a real run.
"""
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

APP = Path(__file__).parent.parent
sys.path.insert(0, str(APP))
import brain
import models
import runs
import workers

signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped from outside"))      # so the clean-up at the end still runs

PARTS = ["life", "freeze", "bad", "guard", "survive"]
part = sys.argv[1] if len(sys.argv) > 1 else ""
if not part:
    started = [(name, subprocess.Popen([sys.executable, __file__, name], stdout=subprocess.PIPE, text=True)) for name in PARTS]
    failed = []
    for name, process in started:
        print(f"--- {name}\n{process.communicate()[0]}", flush=True)
        failed += [name] if process.returncode else []
    sys.exit("FAILED PARTS: " + ", ".join(failed) if failed else print("ALL PARTS PASSED"))

T = Path(tempfile.mkdtemp())
brain.PROJECTS, brain.TRASH, brain.WISHES, workers.ANSWERS = T / "projects", T / "trash", T / "wishes.md", T / "answers.json"
runs.JOBS, runs.UNIT, brain.CODER_FILES = T / "jobs", f"jarvis-test-{os.getpid()}-", T / "coder-files.json"
config = yaml.safe_load((models.APP / "config.yaml").read_text())
failures = []


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def project(name, command="/usr/bin/python3 fake_train.py --steps 100 --pause 0.05 --seed 7", **task):
    folder = T / "projects" / name
    folder.mkdir(parents=True)
    for file in ("tests/fake_train.py", "jarvis_run.py"):
        shutil.copy(APP / file, folder)
    (folder / "task.yaml").write_text(yaml.safe_dump({"goal": "test", "command": command, "targets": ["127.0.10.1"], "done_when": [{"exit_code": 0}], **task}))
    return folder


def new_brain():
    b = brain.Brain(config)
    b.desk.ask = lambda *a: None
    return b


def say(text, **more):
    reply = b.turn({"text": text, **more})
    print(f"      You: {text}\n      Jarvis: {reply['say']}", flush=True)
    return reply["say"]


def news(b):
    found = []
    while "id" in (reply := b.news()):
        b.told(reply["id"])
        found.append(reply["say"])
    return found


def state(number):
    return runs.facts(number)["state"]


def wait(condition, seconds=40):
    assert runs.wait(condition, seconds), "it took too long"


def step(number):
    progress = runs.facts(number)["progress"]
    return progress["step"] if progress else 0


try:
    if part == "life":
        project("fake-lab", good_when=[{"better_than": {"metric": "eval_reward", "baseline": 0.42}}], warn_if=[{"single_seed": True}],
                done_when=[{"exit_code": 0}, {"steps_at_least": 300}, {"no_nan": ["eval_reward"]}, {"file_exists": "result.txt"}])
        b = new_brain()
        result("a job that doesn't exist", "I don't know that job" in say("How is run 12 doing?"))
        said = say("Start the new RL run with 1 million steps.")
        result("1 million steps, from the real command", said == "Starting run 1 of fake-lab: 1,000,000 steps, pause 0.05, seed 7.", said)
        said = say("Kill the run.")
        result("killing needs a yes", "Say yes stop" in said and state(1) == "running")
        say("Okay.")
        result("okay is not that yes", state(1) == "running")
        say("Kill the run."), say("Yes, stop.")
        result("yes stop kills it", state(1) == "killed")
        began = time.time()
        said = say("Start a run of fake lab with 300 steps, pause 0.1, seed 7.")
        result("300 after 1 million, but near the usual number: no question, his numbers are used", said == "Starting run 2 of fake-lab: 300 steps, pause 0.1, seed 7.", said)
        for text, wanted in (("Stop.", "Stop what?"), ("stop.", "Stop what?"), ("Cancel.", "Cancel what?"), ("start.", "Start what?"), ("Stop it.", "Stop what?")):
            said = say(text)
            result(f"a lone {text}", said == wanted and state(2) == "running", said)
        say("Stop the run when it reaches 5,000."), say("Should I stop the run?"), say("Don't stop the run."), say("The run is fine.")
        result("these are no orders either", state(2) == "running")
        wait(lambda: step(2) > 100)
        fact, asked_at = runs.facts(2), time.time()
        said = say("How long does the run still need?")
        result("the status has the time", "It needs about" in said and "percent done" in said and "of 300" in b.screen)
        wait(lambda: state(2) != "running")
        real = runs.read(runs.JOBS / "2/exit.json")["time"] - asked_at
        result("time left within 20%", abs(fact["left"] - real) <= 0.2 * real, f"said {fact['left']:.1f} s, really {real:.1f} s")
        result("not told by itself", news(b) == [])
        b.last_turn -= 100                               # the owner was away; now a new talk begins
        said = say("Good evening.")
        result("a finished run comes with the next greeting", "Run 2 of fake-lab finished. It beat the baseline: eval reward 1 against 0.42." in said and "worth checking" in said)
        b.last_turn -= 100
        result("and only once", "Run 2" not in say("Good evening."))
        dice, total = random.Random(7), 0.0
        for _ in range(300):
            total += dice.random()
        result("its result is right", (T / "projects/fake-lab/result.txt").read_text() == f"{total!r}\n")

    if part == "freeze":
        folder = project("fake-lab", "/usr/bin/python3 fake_train.py --steps 400 --pause 0.05 --seed 7")
        b = new_brain()
        say("Start a run of fake lab.")
        wait(lambda: step(1) > 40)
        said = say("Save everything, I'll be back later.")
        at = runs.saved_at(runs.facts(1))
        result("save everything", said == f"I wrote down where we are: fake-lab. Everything is saved at step {at:,.0f}. You can close me now." and state(1) == "running" and runs.has_checkpoint(1), said)
        notes = (folder / "NOTES.md").read_text()
        result("and it is in the notes", f"run 1 is saved at step {at:,.0f}" in notes, notes.strip())
        said = say("Stop the run.")
        frozen = step(1)
        result("stop means save and freeze", "saved and frozen at" in said and f"step {frozen:,.0f} of 400" in b.screen and state(1) == "frozen" and runs.saved_at(runs.facts(1)) == frozen)
        result("nothing of it is left running", not runs.is_active(1))
        said = say("Save everything, I'll be back later.")
        result("save everything with a frozen run", "already saved at step" in said)
        said = say("Resume the run in fake lab.")
        result("resume says the same step", said == f"Run 1 of fake-lab goes on from {int(frozen / 4)} percent." and f"step {frozen:,.0f} of 400" in b.screen, said)
        wait(lambda: step(1) > frozen)
        log = (runs.JOBS / "1/output.log").read_text()
        result("and really goes on from there", f"starting at step {frozen + 1:.0f}" in log)
        say("Please freeze run 1."), say("Resume run 1.")
        wait(lambda: state(1) == "finished")
        dice, total = random.Random(7), 0.0
        for _ in range(400):
            total += dice.random()
        result("after two freezes: exactly the same result as without", (folder / "result.txt").read_text() == f"{total!r}\n")
        result("resume a finished run", "already ended" in say("Resume run 1."))
        # what the PC's shutdown does: SIGTERM to the unit
        say("Start a run of fake lab.")
        wait(lambda: step(2) > 10)
        runs.manager("systemctl", "--user", "stop", f"{runs.UNIT}2.service")
        result("a shutdown freezes a run", state(2) == "frozen" and runs.has_checkpoint(2))
        result("and Jarvis says so at the next start", "Run 2 of fake-lab is frozen" in " ".join(news(new_brain())))

    if part == "bad":
        folder = project("fake-lab", done_when=[{"exit_code": 0}, {"no_nan": ["eval_reward"]}, {"file_exists": "made/{id}.txt"}])
        base = "/usr/bin/python3 fake_train.py --steps 40 --pause 0.05 --seed 7 --mode "
        def start_with(mode):
            task = yaml.safe_load((folder / "task.yaml").read_text())
            (folder / "task.yaml").write_text(yaml.safe_dump({**task, "command": base + mode}))
            say("Start a run of fake lab.")
        b = new_brain()
        start_with("crash")
        wait(lambda: state(1) != "running")
        start_with("nan")
        wait(lambda: state(2) != "running")
        result("a NaN is caught", "the eval reward was not a number" in runs.facts(2)["failed"], runs.facts(2)["failed"])
        start_with("fine")
        wait(lambda: step(3) > 5)
        runs.manager("systemctl", "--user", "kill", "-s", "KILL", f"{runs.UNIT}3.service")         # as if the PC lost power
        wait(lambda: state(3) != "running")
        b = new_brain()                                  # jarvis stop, jarvis start
        said = news(b)
        print("     ", "\n      ".join(said))
        result("crashed is crashed", any("Run 1 of fake-lab crashed at" in s and "exit code 1" in s for s in said))
        result("failed a check", any("Run 2 of fake-lab ended, but it failed a check" in s and "made/2.txt is missing" in s for s in said))
        result("no exit code is unknown", any("I don't know how run 3 of fake-lab ended" in s for s in said))
        result("each is announced once", len(said) == 3 and news(b) == [] and news(new_brain()) == [])
        reply = b.turn({"text": "What happened to run 1?"})
        result("the end of the output is on the screen", "pretend crash" in reply.get("full", ""), reply["say"])
        runs.STUCK_AFTER = 4
        start_with("stuck")
        wait(lambda: state(4) == "may be stuck")
        result("a stuck run", "may be stuck" in say("How is the run doing?"))
        say("Kill the run."), say("Yes stop.")
        result("and it can be killed", state(4) == "killed")

    if part == "guard":
        folder = project("fake-lab", targets=["127.0.10.1", "192.168.1.1"])
        b = new_brain()
        said = say("Start a run of fake lab.")
        result("the router as a target is refused", "192.168.1.1 is not inside the box" in said and runs.numbers() == [])
        for target in ("10.0.0.0/8", "0.0.0.0/0", "example.com", "::/0", "127.0.0.0/7"):
            try:
                runs.check_targets({"targets": [target]})
                result(f"{target} is refused", False)
            except runs.Refused:
                result(f"{target} is refused", True)
        shutil.rmtree(folder)
        folder = project("fake-lab", "/usr/bin/python3 fake_train.py --config config.yaml")
        (folder / "config.yaml").write_text("train:\n  steps: 100000\n  seed: 1\n")
        said = say("Start the new RL run with 1 million steps.")
        result("a config with another number is caught", "You said 1,000,000 steps, but config.yaml says 100,000." in said and runs.numbers() == [])
        result("a number that fits nothing", "I can't set 12 workers" in say("Start a run of fake lab with 12 workers."))
        result("a project that doesn't exist", "don't know a project called maze" in say("Launch the training for the maze project.") and runs.numbers() == [])
        (folder / ".venv").symlink_to("/srv/jarvis/app")
        said = say("Start a run of fake lab.")
        result("a box that can't be closed: no run, and he says why", "did not start the run" in said and ".venv" in said and not runs.going())
        (folder / ".venv").unlink()
        path = folder / "coder-plot-rewards.py"
        path.write_text("print('hello from the coder')\n")
        brain.remember_code(path, "It prints one line. More text.")
        before = len(runs.numbers())
        said = say("Run the script plot rewards.")
        result("model code needs a yes", "This runs coder-plot-rewards.py, which a model wrote" in said and "It prints one line. Say yes or no." in said and len(runs.numbers()) == before)
        say("No.")
        result("no means no", len(runs.numbers()) == before)
        say("Run the script plot rewards."), say("Yes, run.")
        wait(lambda: not runs.going())
        last = runs.numbers()[-1]
        result("yes runs it, in the box", state(last) == "finished" and "hello from the coder" in runs.last_output(last))
        result("the second time without a yes", say("Run the script plot rewards.").startswith("Starting run"))
        wait(lambda: not runs.going())
        path.write_text("print('changed')\n")
        result("a changed file needs a new yes", "Say yes or no." in say("Run the script plot rewards."))
        say("No.")
        manager, runs.RUNTIME = runs.RUNTIME, "/nowhere"
        said = say("Start a run of fake lab.")
        result("no service manager: no run, and he says why", "service manager is not there" in said)
        runs.RUNTIME = manager

    if part == "survive":
        project("fake-lab", "/usr/bin/python3 fake_train.py --steps 150 --pause 0.1 --seed 7")
        # a shell in its own control group starts a Python that starts the run; then everything in that group is killed
        code = (f"import sys, time; sys.path.insert(0, {str(APP)!r}); import runs; from pathlib import Path; runs.JOBS, runs.UNIT = Path({str(runs.JOBS)!r}), {runs.UNIT!r}\n"
                f"f = Path({str(T / 'projects/fake-lab')!r}); print(runs.start(f, runs.plan(f, [])[0])); time.sleep(100)")
        (T / "start.py").write_text(code)
        shell = f"{runs.UNIT}shell.service"
        runs.manager("systemd-run", "--user", "--collect", f"--unit={shell}", "/usr/bin/bash", "-c", f"{sys.executable} {T / 'start.py'}; true", check=True)
        wait(lambda: runs.numbers() and runs.going() and step(1) > 5)
        group = Path("/sys/fs/cgroup" + runs.manager("systemctl", "--user", "show", "-P", "ControlGroup", shell).stdout.strip())
        pids = group.joinpath("cgroup.procs").read_text().split()
        runs.manager("systemctl", "--user", "kill", "-s", "KILL", shell, check=True)
        wait(lambda: not any(Path(f"/proc/{pid}").exists() for pid in pids))
        at = step(1)
        time.sleep(2)
        result("the shell and its whole control group are dead, the run goes on", state(1) == "running" and step(1) > at, f"killed {len(pids)} processes")
        limits = runs.manager("systemctl", "--user", "show", "-p", "MemoryMax,TasksMax,Nice", f"{runs.UNIT}1.service").stdout.split()
        nice = os.getpriority(os.PRIO_PROCESS, runs.read(runs.JOBS / "1/pid.json")["run"])
        result("with its limits", "MemoryMax=12884901888" in limits and "TasksMax=512" in limits and nice == 10, f"{limits} nice {nice}")
        wait(lambda: state(1) != "running")
        result("and its result is there afterwards", state(1) == "finished" and "Run 1 of fake-lab finished." in " ".join(news(new_brain())))
except Exception as error:
    result(f"part {part} stopped early", False, f"{type(error).__name__}: {error}")
finally:
    for number in runs.numbers():                        # never leave a test run behind
        if runs.is_active(number):
            runs.manager("systemctl", "--user", "kill", "-s", "KILL", f"{runs.UNIT}{number}.service")
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
