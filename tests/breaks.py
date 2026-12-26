"""What if something breaks? Everything on copies in a test folder. About 40 seconds; Jarvis's model must be loaded.

    /srv/jarvis/venv/bin/python tests/breaks.py           all parts at the same time
    /srv/jarvis/venv/bin/python tests/breaks.py PART      damaged (every file he reads at the start) full (a full drive) killed (jarvisd in the middle of work) twice (two starts at once)
    /srv/jarvis/venv/bin/python tests/breaks.py swap      kills the real llama-swap, so only when nobody uses Jarvis
    /srv/jarvis/venv/bin/python tests/breaks.py many      200 things in a row, and how much memory he needs then (2 minutes)
"""
import contextlib
import io
import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import yaml

APP = Path(__file__).parent.parent
sys.path.insert(0, str(APP))
import brain
import claude
import jarvisd
import models
import runs
import workers
import wrapper

PARTS = ["damaged", "full", "killed", "twice"]
part = sys.argv[1] if len(sys.argv) > 1 else ""
if not part:
    started = [(name, subprocess.Popen([sys.executable, __file__, name], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)) for name in PARTS]
    failed = []
    for name, process in started:
        print(f"--- {name}\n{process.communicate()[0]}", flush=True)
        failed += [name] if process.returncode else []
    sys.exit("FAILED PARTS: " + ", ".join(failed) if failed else print("ALL PARTS PASSED"))
if part == "full" and len(sys.argv) == 2:                # again, with a drive of 1 megabyte in the test folder
    place = tempfile.mkdtemp()
    sys.exit(subprocess.run(["bwrap", "--dev-bind", "/", "/", "--size", "1000000", "--tmpfs", place, sys.executable, __file__, "full", place]).returncode)

T = Path(sys.argv[2] if part == "full" else tempfile.mkdtemp())
SETUP = f"""
import os, sys; sys.path.insert(0, {str(APP)!r})
from pathlib import Path
import brain, claude, jarvisd, models, runs, workers
T = Path({str(T)!r})
models.RUN = models.LOG = T
jarvisd.SOCKET, jarvisd.PID_FILE, workers.ANSWERS, brain.WISHES, brain.CODER_FILES = T / "jarvis.sock", T / "jarvisd.pid", T / "answers.json", T / "wishes.md", T / "coder.json"
brain.PROJECTS = runs.PROJECTS = T / "projects"
brain.TRASH, claude.COPIES, claude.EMPTY = T / "trash", T / "claude", T / "empty"
runs.JOBS, runs.UNIT = T / "jobs", "jarvis-test-{os.getpid()}-"
"""
exec(SETUP)
config = yaml.safe_load((APP / "config.yaml").read_text())
failures = []


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def fill():
    """One project and one frozen run, one finished one, and an answer that waits."""
    for path in T.iterdir():
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    lab = T / "projects/lab"
    lab.mkdir(parents=True)
    (lab / "task.yaml").write_text("command: /usr/bin/python3 fake_train.py --steps 100000 --pause 0.05 --seed 7\n")
    for file in ("tests/fake_train.py", "jarvis_run.py"):
        shutil.copy(APP / file, lab)
    (lab / "NOTES.md").write_text("# Notes\n")
    for number, code in ((1, 75), (2, 0)):
        job = T / f"jobs/{number}"
        (job / "work/checkpoint").mkdir(parents=True)
        progress = {"step": 50, "total": 100, "time": time.time(), "saved": 50, "unit": "step", "nan": [], "metrics": {"reward": 0.5}}
        for name, text in (("task.yaml", yaml.safe_dump({"project": "lab", "folder": str(lab), "command": ["true"], "numbers": {"seed": 7}})), ("pid.json", json.dumps({"started": time.time() - 100})), ("box.json", '{"ok": true}'),
                           ("exit.json", json.dumps({"code": code, "time": time.time() - 50, "killed": False})), ("history.jsonl", json.dumps(progress) + "\n"), ("output.log", "hello\n"),
                           ("work/progress.json", json.dumps(progress)), ("work/checkpoint/state.pkl", "x")):
            (job / name).write_text(text)
    (T / "answers.json").write_text(json.dumps([{"id": 1, "state": "ready", "names": "Qwen", "question": "x", "asked": 1.0, "project": None, "failed": False, "say": "Qwen says: x.", "full": "x"}]))
    (T / "where.json").write_text(json.dumps({"project": "lab", "runs": [1], "answer": None}))
    (T / "coder.json").write_text(json.dumps({"0" * 64: {"file": "x", "about": "x", "ok": False}}))
    (T / "wishes.md").write_text("- Don't say sir so often.\n")
    (T / "events.jsonl").write_text('{"time": "2026-12-26T10:00:00", "heard": "Hello.", "say": "Hi."}\n')


def serve():
    """A real jarvisd on its own socket."""
    process = subprocess.Popen([sys.executable, "-c", SETUP + "jarvisd.serve()"], stdout=open(T / "jarvisd.log", "ab"), stderr=subprocess.STDOUT)
    if not runs.wait(jarvisd.SOCKET.exists, 10):
        raise RuntimeError((T / "jarvisd.log").read_text()[-500:])
    time.sleep(0.3)
    return process


def ask(text):
    with contextlib.suppress(OSError, ValueError):
        return jarvisd.ask_server({"text": text})["say"]
    return "NO ANSWER"


def news(seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = jarvisd.ask_server({"news": True})
        if "id" in found:
            jarvisd.ask_server({"told": found["id"]})
            return found["say"].removeprefix("Sir, ")
        time.sleep(0.1)
    return ""


def everything():
    """A start, all that waits to be said, and some questions. Returns all that he said."""
    jarvisd.BRAIN = b = brain.Brain(config, jarvisd.save_event)
    b.understand = lambda heard, without=None: {"action": "status", "target": [], "details": "", "say": ""}
    said = [str(jarvisd.answer({"hello": 1}, config)["open"]), b.rules()[:0]]
    for _ in range(6):
        found = b.news()
        if "id" in found:
            b.told(found["id"])
            said.append(found["say"])
    real, runs.launch = runs.launch, lambda number: None
    for text in ("What is the status?", "What happened to run 1?", "What happened to run 2?", "How many runs are there?", "The lab with seed 7.", "No.", "Resume run 1.", "What is in the notes of lab?", "Save everything, I'll be back later."):
        said.append(jarvisd.answer({"text": text}, config)["say"])
    runs.launch = real
    return said + [jarvisd.show_log(5), jarvisd.show_last()]


server = None
try:
    if part == "damaged":
        kinds = {"empty": b"", "zeros": b"\0" * 50, "half": None, "binary": b"\xff\xfe\x00\x81garbage", "list": b"[1, 2]", "dict": b"{}", "text": b'"x"', "null": b"null", "number": b"5", "deep": b"[" * 3000, "list of dicts": b"[{}]"}
        for file in ("answers.json", "where.json", "coder.json", "wishes.md", "events.jsonl", "projects/lab/task.yaml", "projects/lab/NOTES.md", *(f"jobs/{n}/{name}" for n in (1, 2) for name in (
                "task.yaml", "exit.json", "pid.json", "box.json", "history.jsonl", "output.log", "work/progress.json"))):
            wrong = []
            for kind, data in kinds.items():
                fill()
                old = (T / file).read_bytes()
                (T / file).write_bytes(old[:len(old) // 2] if data is None else data)
                log = io.StringIO()
                try:
                    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                        said = " ".join(everything())
                except Exception as error:
                    said = f"{type(error).__name__}: {error}"
                    wrong.append(f"{kind}: {said}")
                if "Something went wrong" in said:
                    wrong.append(f"{kind}: {log.getvalue()[-200:]}")
                for name, honest in (("answers.json", "My list of open answers was damaged"), ("where.json", "my note about it is damaged"), ("jobs/2/task.yaml", "I can't tell you about run 2, because its task file is damaged")):
                    if file == name and kind in ("zeros", "half", "binary", "number") and honest not in said:
                        wrong.append(f"{kind}: he doesn't say it")
            result(f"damaged in {len(kinds)} ways: {file}", not wrong, "\n      ".join(wrong)[:900])

    if part == "full":
        fill()
        config["owner"] = "jarvis"
        b = jarvisd.BRAIN = brain.Brain(config, jarvisd.save_event)
        b.understand = lambda heard, without=None: {"action": "answer", "target": [], "details": "", "say": "Paris."}
        with contextlib.suppress(OSError), open(T / "big", "wb") as file:
            while file.write(b"x" * 4096):
                file.flush()
        full = os.open(T / "log", os.O_WRONLY | os.O_CREAT)
        before, ok = os.dup(1), []
        for text in ("What is the capital of France?", "Write a note that the seed is 7.", "Save everything, I'll be back later.", "Make a new project called blue.", "What happened to run 2?", "Ask Qwen what a policy is."):
            os.dup2(full, 1)                             # his own log is on the full drive too
            sys.stdout = jarvisd.Log()
            try:
                said = jarvisd.answer({"text": text}, config)["say"]
            except Exception as error:
                said = f"{type(error).__name__}: {error}"
            sys.stdout = sys.__stdout__
            os.dup2(before, 1)
            log = (T / "events.jsonl").read_text()       # the last few letters can still fit
            ok.append("my log" in said or "may not be saved" in said or json.dumps(text) in log)
            result(f"full drive: {text}", ok[-1] and "Error" not in said and "I wrote it in" not in said, said)
        (T / "big").unlink()
        result("with free space again everything works", jarvisd.answer({"text": "Write a note that the seed is 7."}, config)["say"].startswith(("I wrote it", "Paris")))
        said = jarvisd.answer({"text": "Make a new project called blue."}, config)["say"]
        result("also the project that didn't fit before", "I made a new project called blue" in said, said)
        result("nothing of his was damaged", (T / "projects/lab/NOTES.md").read_text().startswith("# Notes\n") and yaml.safe_load((T / "jobs/1/task.yaml").read_text())["project"] == "lab")

    if part == "killed":
        fill()
        server = serve()
        while news(1):
            pass
        ask("Start a run of lab with seed 8.")
        number = runs.numbers()[-1]
        result("a run is going", runs.wait(lambda: runs.facts(number)["progress"], 10))
        ask("Ask Qwen to write a very long story about the sea.")
        time.sleep(1)
        server.kill(), server.wait()
        result("the run doesn't notice that jarvisd was killed", runs.facts(number)["state"] == "running")
        server = serve()
        said = [news(2), news(1)]
        result("he says which question is lost", "I was switched off before Qwen answered." in said, said)
        result("and knows the run", f"Run {number} is" in ask("What is the status?"))
        # the wrapper dies: the run is gone, and he doesn't say that it finished
        ask(f"Tell me when run {number} is finished.")
        os.kill(runs.read(T / f"jobs/{number}/pid.json")["wrapper"], signal.SIGKILL)
        said = news(10)
        result("a run whose wrapper was killed is unknown", f"I don't know how run {number} of lab ended" in said, said)
        result("and nothing of it is left", runs.wait(lambda: not Path(f"/proc/{runs.read(T / f'jobs/{number}/pid.json')['run']}").exists(), 5))
        # a nearly full drive: the run saves and stops, instead of filling it. The wrapper of this test thinks that 5 GB more are needed than there are
        lab, job = T / "projects/lab", T / "jobs/9"
        (lab / ".git").mkdir(exist_ok=True)
        for name, script, wanted in (("saves", "fake_train.py", "frozen"), ("doesn't listen", "deaf.py", "killed")):
            shutil.rmtree(job, ignore_errors=True)
            (job / "work").mkdir(parents=True)
            (lab / "deaf.py").write_text("import time\ntime.sleep(60)\n")
            (job / "task.yaml").write_text(yaml.safe_dump({"project": "lab", "folder": str(lab), "command": ["/usr/bin/python3", script, *(["--steps", "1000", "--pause", "0.05", "--seed", "7"] if script != "deaf.py" else [])]}))
            free = shutil.disk_usage(T).free
            code = f"import sys, time, threading; sys.path.insert(0, {str(APP)!r}); import wrapper; from pathlib import Path\nthreading.Timer(1.5, lambda: setattr(wrapper, 'FULL', {free} * {1.5 if wanted == 'frozen' else 3})).start()\nwrapper.main(Path({str(job)!r}))"
            subprocess.run([sys.executable, "-c", code], timeout=30)
            fact = runs.facts(9)
            result(f"a nearly full drive, a script that {name}", fact["state"] == wanted and "drive was nearly full" in runs.sentence(fact), runs.sentence(fact))

    if part == "twice":
        # both do all that the real start does, but with a pretend llama-swap
        PRETEND = SETUP + """
import time
def start():
    if (T / "loading").exists(): print("BOTH AT ONCE")
    (T / "loading").touch(); time.sleep(1.5); (T / "loading").unlink(); (T / "models").touch(); print("models started")
models.start, models.stop, models.model_pids = start, lambda: None, lambda: (T / "models").exists()
models.running = lambda: {"jarvis": "ready"} if (T / "models").exists() else {}
real = jarvisd.subprocess.Popen
jarvisd.subprocess.Popen = lambda command, **more: real([sys.executable, "-c", sys.argv[1]] if "serve" in command else command, **more)
jarvisd.server_pid = lambda: int(jarvisd.PID_FILE.read_text()) if jarvisd.PID_FILE.exists() else None
jarvisd.main("start")
"""
        fill()
        SERVE = SETUP + "brain.Brain.understand = lambda *a, **b: {}\njarvisd.serve()"
        both = [subprocess.Popen([sys.executable, "-c", PRETEND, SERVE], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for _ in range(2)]
        said = [process.communicate(timeout=30)[0] for process in both]
        result("two starts at once give one Jarvis", sorted("already on" in one for one in said) == [False, True] and "BOTH" not in "".join(said) and all(process.returncode == 0 for process in both), said)
        os.kill(int((T / "jarvisd.pid").read_text()), signal.SIGTERM)

    if part == "swap":
        models.LOG = T
        fill()
        server = serve()
        ask("Hello there.")
        for what in ("--model", "llama-swap"):
            pid = next(p for p, cmd in models.our_processes().items() if ("--model" in cmd) == (what == "--model") and (what != "--model" or "4B" in " ".join(cmd)))
            os.kill(pid, signal.SIGKILL)
            time.sleep(0.5)
            said = ask("What is the capital of France?")
            result(f"killed: {what}", "Paris" in said or "My own model doesn't answer" in said, said)
            result("what code answers still works", "Run 2 of lab" in ask("What happened to run 2?"))
        result("then he isn't on", not jarvisd.can_think())
        models.start()
        result("the next start repairs it", "Paris" in ask("What is the capital of France?"))

    if part == "many":
        fill()
        server = serve()
        while news(1):
            pass
        memory = lambda: int(next(line for line in Path(f"/proc/{server.pid}/status").read_text().splitlines() if line.startswith("VmRSS")).split()[1]) / 1024
        texts = ["What is the capital of France?", "What happened to run 2?", "What time is it?", "Is that good?", "Write a note that the seed is 7.", "Delete the file fake train.", "No.", "How many legs does a spider have?", "What is the status?", "Thanks.",
                 "What is a policy?", "The lab with seed 7.", "Never mind.", "Which files are in lab?", "Okay.", "Save everything, I'll be back later.", "Who can I ask?", "Why did you say that?", "Tell me something about space.", "Which model is loaded?"]
        used, bad, began = [], [], time.monotonic()
        for i in range(200):
            said = ask(texts[i % len(texts)])
            bad += [f"{texts[i % len(texts)]} {said}"] if "NO ANSWER" in said or "went wrong" in said else []
            if i % 40 == 39:
                used.append(round(memory()))
        result("200 things in a row, all answered", not bad, bad[:5])
        result("the memory doesn't grow", used[-1] - used[1] < 15, f"MB after each 40: {used}, {time.monotonic() - began:.0f} s")
except Exception as error:
    import traceback
    traceback.print_exc(file=sys.stdout)
    result(f"part {part} stopped early", False, repr(error))
finally:
    if server:
        server.kill()
    for number in runs.numbers():
        if runs.is_active(number):
            runs.manager("systemctl", "--user", "kill", "-s", "KILL", f"{runs.UNIT}{number}.service")
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
