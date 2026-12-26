"""Mistakes that the last review found, one check for each. About 5 seconds, on copies in a test folder.

    /srv/jarvis/venv/bin/python tests/review.py
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import yaml

APP = Path(__file__).parent.parent
sys.path.insert(0, str(APP))
import brain
import claude
import facts
import runs
import workers
import wrapper

T = Path(tempfile.mkdtemp())
P = brain.PROJECTS = runs.PROJECTS = T / "projects"
brain.TRASH, brain.WISHES, workers.ANSWERS, claude.COPIES, claude.EMPTY = T / "trash", T / "wishes.md", T / "answers.json", T / "claude", T / "empty"
runs.JOBS, runs.UNIT, brain.CODER_FILES = T / "jobs", f"jarvis-test-{os.getpid()}-", T / "coder-files.json"
config = yaml.safe_load((APP / "config.yaml").read_text())
lab, port = P / "lab", P / "port"
lab.mkdir(parents=True), port.mkdir()
(lab / "task.yaml").write_text("command: python3 train.py --seed 7\n")
failures = []


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def job(number, progress, history=()):
    folder = T / f"jobs/{number}"
    (folder / "work").mkdir(parents=True)
    (folder / "task.yaml").write_text(yaml.safe_dump({"project": "lab", "folder": str(lab), "command": ["true"], "numbers": {"seed": 7}}))
    (folder / "pid.json").write_text(json.dumps({"started": time.time() - 100}))
    (folder / "exit.json").write_text(json.dumps({"code": 1, "time": time.time(), "killed": False}))
    (folder / "work/progress.json").write_text(progress)
    (folder / "history.jsonl").write_text("".join(json.dumps(line) + "\n" for line in history))


def say(text):
    return b.turn({"text": text})["say"].replace(", sir", "")


# --- strange numbers in progress.json ---
now = time.time()
line = {"step": 1.0, "total": 100.0, "time": now, "saved": None, "unit": "step", "nan": [], "metrics": {}}
job(1, '{"step": 1' + "0" * 400 + ', "time": 1}')
job(2, json.dumps({"step": 1e308, "total": 1, "time": 1}))
job(3, json.dumps({"step": -5, "total": 0, "time": now}))
(T / "jobs/4").mkdir()                                   # the power went off right after the folder was made
job(5, json.dumps({**line, "step": 2}), history=[line, {**line, "step": 2.0}])
b = brain.Brain(config)
b.understand = lambda heard, without=None: {"action": "answer", "target": [], "details": "", "say": pretend}
pretend = "Yes."
said = [say(f"What happened to run {n}?") for n in (1, 2, 3, 4, 5)]
result("he starts, and talks about every run", all(said), said)
result("two steps at the same time", runs.time_left([line, {**line, "step": 2.0}], {**line, "step": 2.0}) is None)
(T / "jobs/3/work/progress.json").write_text(json.dumps({**line, "metrics": {"a\tb\nc": 0.5, "win_rate": 0.7}}))
found = wrapper.read_progress(T / "jobs/3/work")["metrics"]
result("no control characters or new lines in a name", all(name.isprintable() for name in found) and "win_rate" in found, found)

# --- notes and models ---
brain.add_note(lab, "the seed is 7")
brain.add_answer(lab, "the coder", "What now?", "The seed is 99.")
brain.add_note(lab, "tomorrow more")
own = brain.his_own(brain.read_notes(lab))
result("a saved answer from a model is not a fact for him", "seed is 7" in own and "tomorrow more" in own and "99" not in own and "What now" not in own, own)
pretend = "Go to https://example.com now."
result("no web address that the owner didn't say", say("What should I do next for lab?") == facts.NOT_KNOWN)

# --- a yes is for what he was asked about ---
script = port / "coder-hello.py"
script.write_text("print('one')\n")
brain.remember_code(script, "It prints one.")
said = say("Run the coder's script in port.")
script.write_text("print('two')\n")
again = say("Yes.")
result("a changed script needs a new question", "which a model wrote" in said and "changed after my question" in again and len(runs.numbers()) == 5, again)
for command in (["bash", "-c", "python3 coder-hello.py"], ["python3", "-m", "coder-hello"], ["python3", "--file=coder-hello.py"], ["python3", ".venv/../coder-hello.py"], ["python3", "coder-hello.py"]):
    result("code from a model is seen", (b.not_approved(port, command) or port).name == "coder-hello.py", command)
result("other code isn't", b.not_approved(port, ["python3", "scan.py"]) is None)
made = wrapper.make_missing(port)
result("an empty task.yaml counts as missing", len(made) == 2 and port not in brain.runs_in() and lab in brain.runs_in())

# --- secrets ---
for text in ('psk="blue7house"', "Passwort: blau7haus", "echo hunter2 | sudo -S ls", "nmcli dev wifi connect home password blue7house", "openssl enc -aes-256-cbc -k blue7house", "htpasswd -b users anna blue7house"):
    result("a secret", claude.secret_in(text), text)
slow = []
for text in ("a" * 50_000, "-" * 50_000, "a1" * 25_000, "a." * 25_000, "a b " * 12_000, "1, 2, " * 8_000, "seed phrase " * 4_000, "curl " * 10_000, "key is " * 7_000, "cookie" * 8_000, "a/" * 25_000, "x://" * 12_000, "$" * 50_000, '"' * 50_000):
    start = time.monotonic()
    claude.secret_in(text[:15_000])
    if time.monotonic() - start > 1:
        slow.append(f"{text[:12]!r}: {time.monotonic() - start:.1f} s")
result("14 long lines are checked quickly", not slow, slow)

# --- what the bug hunter found. Pretend runs: nothing is really started or stopped ---
going, did = set(), []
runs.is_active = lambda number: number in going


def run(number, state, metrics, project="lab", seconds=60):
    """A pretend run in one state."""
    folder = T / f"jobs/{number}"
    shutil.rmtree(folder, ignore_errors=True)
    (folder / "work").mkdir(parents=True)
    good = [{"at_least": {"metric": "success_rate", "goal": 0.7}}]
    (folder / "task.yaml").write_text(yaml.safe_dump({"project": project, "folder": str(P / project), "command": ["true"], "numbers": {"seed": 7}, "good_when": good}))
    (folder / "pid.json").write_text(json.dumps({"started": time.time() - seconds}))
    (folder / "work/progress.json").write_text(json.dumps({**line, "step": 100.0, "time": time.time(), "metrics": metrics}))
    (folder / "told").touch()
    going.discard(number)
    if state == "running":
        going.add(number)
    else:
        (folder / "exit.json").write_text(json.dumps({"code": {"finished": 0, "crashed": 1, "frozen": 75}[state], "time": time.time(), "killed": False}))


runs.freeze = lambda number: did.append(("freeze", number)) or "Frozen."
runs.kill = lambda number: did.append(("kill", number)) or "Killed."
runs.save = lambda number: did.append(("save", number)) or 5
b.move_to_trash = lambda found: did.append(("trash", len(found))) or "Moved."
for number in runs.numbers():
    shutil.rmtree(T / f"jobs/{number}")
run(1, "finished", {"success_rate": 0.74}), run(2, "crashed", {"success_rate": 0.1}), run(3, "frozen", {"success_rate": 0.2}), run(4, "running", {"success_rate": 0.3})
(lab / "weights.txt").write_text("x")
for order, word, texts in (("Delete the file weights.", "delete", ("Do I have to say yes delete?", "Why must I say yes delete?", "Yes, delete it later.", "Yes, but delete it tomorrow.", "Yes, delete the other one.", "Yes delete it, but save it first.",
                                                                     "If I say yes, does it delete everything?", "Yes, tell me what you delete.", "I said yes, delete frozenlake.")),
                           ("Kill the run.", "stop", ("Do I have to say yes stop?", "Is it yes stop?", "Yes, stop asking.", "Yes, stop it when it's done.", "Yes, stop and save it.", "Yes, save and stop it.", "What happens after yes stop?"))):
    for text in texts:
        said = say(order)
        did.clear(), say(text)
        result("this is no yes", f"yes {word}" in said and not did, f"{text} {did or ''}")
        b.pending = None
    for text in (f"Yes {word}.", f"Yes, {word} it, please.", f"Okay, yes, {word}.", f"Oh yes, {word} it now."):
        say(order), did.clear(), say(text)
        result("this is one", len(did) == 1, text)

pretend = "Yes."
b.pending = None
stop_it = {"action": "freeze_task", "target": [], "details": "", "say": ""}
real, b.understand = b.understand, lambda heard, without=None: stop_it
for text in ("Let the run finish.", "You stopped the run!"):
    did.clear(), say(text), say(text)
    result("said twice, but it is no order", not did, f"{text} {did or ''}")
b.understand, b.pending = real, None
b.ask_order("run", "Shall I save run 4 and stop it?", None, [], lambda: did.append("old question") or "Done.", action="freeze_task")
b.desk.announce("Qwen", "Qwen says: it depends. Is the reward sparse?", False)
while "id" in (found := b.news()):
    b.told(found["id"])
did.clear(), say("Yes.")
result("a yes to Qwen's question is not for the older one", "old question" not in did, did)

for text, wanted in (("Save run 3.", "isn't going"), ("Save run 40.", "don't know that job"), ("Save the port run.", "No run of port")):
    did.clear()
    said = say(text)
    result("it doesn't save another run", wanted in said and not did, f"{text} {said}")

# questions, with a model that always lies
for text, wanted in (("I wonder how run 1 did.", "Run 1 of lab finished"), ("Run 1 status.", "Run 1 of"), ("Summarize run 1.", "Run 1 of"), ("Let me know how run 1 went.", "Run 1 of"), ("Read me the results of run 1.", "Run 1 of"),
                     ("Whatever happened to run1?", "Run 1 of"), ("Which run is frozen?", "Run 3 is frozen"), ("How many runs crashed?", "Run 2 crashed"), ("Is there something I have to continue?", "Run 3 is frozen"),
                     ("Which run was the best?", facts.NOT_KNOWN), ("How was the previous run?", facts.NOT_KNOWN), ("What's the fastest model?", facts.NOT_KNOWN), ("How long have we been talking?", facts.NOT_KNOWN),
                     ("Do you send anything to the internet?", "Only a question for Claude"), ("How many times did we ask Claude?", "Today I sent 0"), ("Where are my checkpoints saved?", "in its own folder"),
                     ("Everything okay?", "Run 4"), ("Any problems?", "Run 4"), ("How did runs 1, 2 and 3 go?", "Run 3 of lab is frozen")):
    pretend = "It went really well and learned to win almost every game."
    b.turns.clear()
    said = say(text)
    result("the files answer", wanted in said and "really well" not in said, f"{text} {said[:110]}")
for text in ("So it's the best one so far.", "How far away is it from the best possible agent?", "Was the seed random?"):
    say("What happened to run 1?")
    pretend = "Yes, it is the best one, 100 percent."
    said = say(text)
    result("nothing invented after an answer about a run", "100 percent" not in said, f"{text} {said[:80]}")
for text in ("Can you write a note that run 4 failed?", "Can you please never say sir again?", "Can the verifier check run 4?", "Why is a GPU faster than a CPU?", "Can you explain file permissions?", "Why is the lab slippery?",
             "What does Qwen recommend for run 4?", "Have Qwen explain run 4."):
    result("this is not for facts.py", facts.answer(b, text) is None, text)
for text, code in (("What happened to run 4?", True), ("What time is it?", True), ("Which model is loaded right now?", True), ("What is a policy?", False), ("Why do we need a reward?", False), ("I think it is the learning rate.", False)):
    result("in a talk with the tutor", facts.is_for_code(text) == code, text)

run(5, "finished", {"success_rate": 0.69996})
said = runs.sentence(runs.facts(5))
result("69.996 is not 70 percent", "70 percent, the goal is 70" not in said and "did not reach" in said, said)
run(5, "finished", {"success_rate": float("inf")})
result("infinite is no success", "reached the goal" not in runs.sentence(runs.facts(5)), runs.sentence(runs.facts(5)))
(lab / "task.yaml").write_text('command: x\ngood_when:\n  - at_least: {metric: success_rate, goal: "70%"}\n')
try:
    said = str(runs.load_task(lab))
except runs.Refused as problem:
    said = str(problem)
result("a goal that is no number is refused before the run", "needs a metric and a number" in said, said)
for text in ("I want to make a new project one day.", "Make a new project later."):
    before = sorted(P.iterdir())
    result("no project from half a sentence", "What should the new project be called?" in say(text) and sorted(P.iterdir()) == before, text)
    b.pending = None
for text in ("Noo, Jarvis, stop the run.", "Nein, Jarvis, stop the run."):
    result("another no keeps its meaning", brain.fix_words(text, config) == text, text)
result("Never stop the run without asking me is no promise", "Noted" not in b.wish({"details": "", "say": ""}, "Never stop the run without asking me."))

print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
