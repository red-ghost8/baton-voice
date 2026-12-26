"""Phase 6: the owner's whole workflow by voice. About 20 seconds; Jarvis's model must be loaded.

    /srv/jarvis/venv/bin/python tests/workflow.py           all parts at the same time, with pretend answers
    /srv/jarvis/venv/bin/python tests/workflow.py PART      one: project save things talk later python
    /srv/jarvis/venv/bin/python tests/workflow.py helpers   a real question to each new helper (about a minute)
    /srv/jarvis/venv/bin/python tests/workflow.py real      the whole way with the real models and 1 real call to Claude (some minutes)
"""
import json
import os
import re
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
import claude
import models
import orders
import runs
import workers

signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped from outside"))

PARTS = ["project", "save", "things", "talk", "later", "python"]
part = sys.argv[1] if len(sys.argv) > 1 else ""
if not part:
    started = [(name, subprocess.Popen([sys.executable, __file__, name], stdout=subprocess.PIPE, text=True)) for name in PARTS]
    failed = []
    for name, process in started:
        print(f"--- {name}\n{process.communicate()[0]}", flush=True)
        failed += [name] if process.returncode else []
    sys.exit("FAILED PARTS: " + ", ".join(failed) if failed else print("ALL PARTS PASSED"))

T = Path(tempfile.mkdtemp())
P = T / "projects"
brain.PROJECTS, brain.TRASH, brain.WISHES, workers.ANSWERS = P, T / "trash", T / "wishes.md", T / "answers.json"
runs.JOBS, runs.UNIT, brain.CODER_FILES = T / "jobs", f"jarvis-test-{os.getpid()}-", T / "coder-files.json"
claude.EMPTY = T / "empty"
REAL = part in ("real", "helpers")
if part != "real":
    claude.COPIES = T / "log/claude"
config = yaml.safe_load((models.APP / "config.yaml").read_text())
lab = P / "rl-lab"
lab.mkdir(parents=True)
(lab / "task.yaml").write_text("called: [FrozenLake, frozen lake]\ncommand: /usr/bin/python3 frozenlake.py --seeds 10 --episodes 10000 --first-seed 0\n")
(lab / "frozenlake.py").write_text("ALPHA = 0.1\npassword = 'hunter2-Xy7'\n")
failures, sent, events = [], [], []
PLAN = "# The plan\n\n1. **First** `socket`\n   - then *this*: 100%\n\n```python\nprint('x')\n```\n\n| a | b |\n|---|---|\n\nWhich move next?  "
ANSWER = {"full": PLAN, "spoken": "Start with one port.", "question": ""}


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def pretend(self, worker, messages):
    sent.append((worker.key, messages))
    if worker.writes_code:
        return {"full": "Here it is.\n\n```python\nimport sys, numpy\nprint('numpy', numpy.__version__, sys.prefix)\n```", "spoken": "It prints the version of numpy.", "question": "", "file": "show-numpy"}
    return dict(ANSWER)


if not REAL:
    workers.Call.ask = claude.Call.ask = pretend


def new_brain():
    global b
    b = brain.Brain(config, lambda **event: events.append(event))


def say(text, wanted=None):
    global screen
    reply = b.turn({"text": text})
    screen = reply.get("full", "")
    print(f"      You: {text}\n      Jarvis: {reply['say'][:300]}", flush=True)
    if wanted is not None:
        found = bool(re.search(wanted, reply["say"]))
        result(f"\"{text}\"", found, "" if found else f"wanted: {wanted}")
    return reply["say"]


def news(seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = b.news()
        if "id" in found:
            b.told(found["id"])
            print(f"      by itself: {found['say'][:500]}", flush=True)
            return found["say"].removeprefix("Sir, "), found["full"]
        time.sleep(0.05)
    return "", ""


def asked(text, key):
    """Say it, wait for the answer, and return everything that this model got, as one text."""
    sent.clear()
    said = say(text)
    if said.replace(", sir", "").startswith("One moment"):
        news()
    got = [messages for who, messages in sent if who == key]
    result(f"goes to {key}", len(sent) == len(got) == 1, [who for who, _ in sent])
    return "\n".join(message["content"] for message in got[0]) if got else ""


def notes(name):
    return (P / name / "NOTES.md").read_text()


new_brain()
try:
    if part == "project":
        say("Make a new project called port scan.", r"^I made a new project called port-scan, with git and notes\.$")
        log = subprocess.run(["git", "-C", str(P / "port-scan"), "log", "--format=%s"], capture_output=True, text=True).stdout
        result("a folder with git and notes", notes("port-scan") == "# Notes of port-scan\n\n" and "New project" in log and b.place == P / "port-scan", log)
        (P / "port-scan/NOTES.md").write_text("mine\n")
        for text in ("Make a new project called port scan.", "Can you create a new project named Portscan, please?", "Make a new project called frozen lake.", "Make a new project called RL-lab."):
            say(text, r"^There is already something called .* I changed nothing\.$")
        (P / "taken").write_text("x")
        say("Make a new project called taken.", "already something called taken")
        result("nothing is overwritten", notes("port-scan") == "mine\n" and (P / "taken").read_text() == "x")
        before = {path.name for path in P.iterdir()}
        for text, wanted in (("Make a new project.", r"^What should the new project be called\?$"), ("Make a new project for scanning ports.", r"^What should the new project be called\?$"),
                             ("Make a new project called run.", "can't use the name run"), ("Make a new project called planner.", "can't use the name planner"),
                             ("Make a new project called dot dot slash slash.", "What should|I made"), ("Make a new project called this is a very long name for it.", "too long"),
                             ("Make a new project called port... no wait, don't.", "I made nothing"), ("Don't make a new project called blue.", None), ("Should I make a new project called blue?", None),
                             ("Did you make a new project called blue?", None), ("How do I make a new project called blue?", None)):
            new_brain()
            say(text, wanted)
        made = {path.name for path in P.iterdir()} - before
        result("none of these made one, and nothing left the folder", made <= {"dot-dot-slash-slash"}, made)
        new_brain()
        say("Make a new project."), say("Yes.", r"^What should the new project be called\?$"), say("Call it Fuzz Lab.", "called fuzz-lab, with git")
        say("Make a new project."), say("What is the capital of France?", "Paris")
        say("Make a new project."), say("Never mind.", "did nothing")
        say("Okay, set up a new project called web fuzzing, please.", "called web-fuzzing, with git")
        say("Write a note that the seed is 42.", r"notes of web-fuzzing\.$")
        result("notes go to the project he is in", "42" in notes("web-fuzzing"))
        say("Start the rl-lab project.")

    if part == "save":
        say("Save the plan in the notes.", "has answered anything yet|not answered anything yet")
        say("Ask the planner how to build a port scanner."), news()
        say("Make a new project called port scan.")
        say("Save the plan in the notes.", r"^I saved the planner's plan in the notes of port-scan, word for word\.$")
        text = notes("port-scan")
        result("word for word, with date, name and question", PLAN in text and time.strftime("## %Y-%m-%d") in text and "answer from the planner (Qwen)" in text and "port scanner" in text, text[:120])
        say("Save the plan in the notes.", "already in the notes of port-scan")
        result("only once", notes("port-scan").count("# The plan") == 1)
        ANSWER.update(full="Tabs\u00a0are — fine.\n\n- `x` ≤ 3", spoken="Fine.")
        say("Ask Claude what a tab is."), news()
        say("Save that answer.", r"^I saved Claude's answer in the notes of port-scan")
        result("Claude's too", ANSWER["full"] in notes("port-scan") and "answer from Claude" in notes("port-scan"))
        ANSWER.update(full="Qwen's words.")
        say("Ask Qwen what a tab is."), news()
        for text, who in (("Save that.", None), ("Please save Qwen's answer in the notes of rl-lab.", "Qwen's answer in the notes of rl-lab"), ("Can you write down what Claude said?", "Claude's answer"),
                          ("Save the planner's plan.", "the planner's plan in the notes of rl-lab"), ("Write that in the notes, please.", "Qwen's answer"), ("Put the answer from Qwen into the notes.", "Qwen's answer")):
            say(text, who or "^Save what")
        say("Save that.", "^Save what"), say("That answer.", "Qwen's answer")
        result("in the named project", "Qwen's words." in notes("rl-lab"))
        before = notes("port-scan") + notes("rl-lab")
        for text in ("Don't save the plan.", "Save the plan for tomorrow evening when I am back.", "Did you save the plan?", "Keep the answer short."):
            say(text)
        result("these save nothing", notes("port-scan") + notes("rl-lab") == before)
        os.remove(P / "port-scan/NOTES.md"), (T / "outside").write_text("x"), (P / "port-scan/NOTES.md").symlink_to(T / "outside")
        say("Save that answer in the notes of port scan.", "I couldn't write")
        result("a link is not followed", (T / "outside").read_text() == "x")

    if part == "things":
        job = runs.JOBS / "6"
        (job / "work").mkdir(parents=True)
        (job / "task.yaml").write_text(yaml.safe_dump({"project": "rl-lab", "folder": str(lab), "command": ["python"], "numbers": {"episodes": 50000}, "goal": "x", "done_when": [{"exit_code": 0}]}))
        (job / "exit.json").write_text(json.dumps({"code": 0, "time": 1, "killed": False}))
        (job / "history.jsonl").write_text(json.dumps({"step": 500, "total": 500, "time": 1, "saved": None, "unit": "episode", "nan": [], "metrics": {"success_rate": 0.742}}) + "\n")
        (job / "output.log").write_text("".join(f"line {i}\n" for i in range(1, 201)))
        got = asked("Ask the tutor to explain run 6.", "rl_tutor")
        result("a run: numbers and the last 50 lines", all(w in got for w in ("episode 500 of 500", "0.742", "line 151\n", "line 200")) and "line 150\n" not in got and "xplain run 6" in got.splitlines()[-1], got[-60:])
        result("the screen says what goes along", screen == "Going along with your question: the numbers of run 6, the output of run 6.")
        got = asked("Ask the coder to fix frozenlake dot py.", "coder")
        result("a file, also with a password in it: it stays on this PC", "ALPHA = 0.1" in got and "hunter2" in got)
        result("the fixed file is a new one, in the same project", (lab / "coder-show-numpy.py").exists() and "hunter2" in (lab / "frozenlake.py").read_text())
        say("Ask Claude to fix frozenlake dot py.", "I sent nothing to Claude. Line 2 of frozenlake.py")
        asked("Ask the planner how to test frozen lake.", "planner")
        got = asked("Ask Qwen if the plan is good.", "qwen")
        result("the plan", "# The plan" in got)
        got = asked("Ask Gemma if the last answer is right.", "gemma")
        result("the last answer", "if the plan is good" in got and "# The plan" in got)
        got = asked("Ask Qwen what a policy is.", "qwen")
        result("nothing that he didn't name", len(got.split()) < 7 and "policy" in got, got)
        got = asked("Ask the socratic tutor about epsilon.", "socratic")
        asked("Ask the coder to write a script called scan dot py.", "coder")
        for text, wanted in (("Ask Qwen to check nothing dot py.", r"I found no file called nothing dot py in the projects, so I asked nobody\.$"), ("Ask the tutor to explain run 99.", "don't know that job.* I asked nobody"),
                             ("Ask Qwen to look at the config file.", "so I asked nobody"), ("Ask Qwen... no wait, never mind.", "^Okay, I asked nobody")):
            sent.clear()
            say(text, wanted)
            result("nobody was asked", not sent and not b.desk.working())
        (lab / "NOTES.md").write_text("- old: " + "a word " * 4000 + "\n- new: the seed is 4711\n")
        got = asked("Ask Qwen which seed rl-lab uses.", "qwen")
        result("long notes: the newest part, and he says so", "4711" in got and "- old" not in got and "only the newest part" in b.turns[-2]["assistant"])

    if part == "talk":
        ANSWER.update(full="Epsilon is the share of random moves.", spoken="It is luck on purpose.", question="Can you say that in your own words?")
        say("Let me talk to the tutor.", r"^You are talking with the tutor now\. To come back, say: back to Jarvis\.$")
        got = asked("What is epsilon?", "rl_tutor")
        got = asked("I think it is how often the agent guesses.", "rl_tutor")
        result("he knows the talk before", "What is epsilon?" in got and "Epsilon is the share" in got)
        for text in ("Continue.", "Why does it need that?", "No, I don't think so.", "Tell me when epsilon gets smaller.", "Yes.", "Go back to the first idea.", "What happens when a run stops?",
                     "What is the capital of France?", "Remember the first example.", "Ask the tutor what decay is."):
            asked(text, "rl_tutor")
        result("without his own name in it", sent[0][1][-1]["content"].startswith("what decay is"), sent[0][1][-1]["content"])
        ANSWER["question"] = ""
        asked("Thank you.", "rl_tutor")
        sent.clear()
        result("a silent okay stays silent", say("Okay.") == "" and not sent)
        say("What is the status?", "No run is going")
        say("Who can I ask?", "^You can ask Qwen")
        say("Tell me when the run is finished.", "No run is going")
        say("Freeze the run.", "No run is going")
        say("Save that answer in the notes of rl-lab.", "I saved the tutor's answer in the notes of rl-lab")
        say("Ask Claude... no wait, don't.", "I sent nothing")
        result("none of that went to the tutor", not sent)
        asked("Ask Claude what a policy is.", "claude")
        asked("Ask Qwen what a policy is.", "qwen")
        got = asked("And what is gamma?", "rl_tutor")
        result("he is still there, with his own talk", "What is epsilon?" in got and b.talking)
        say("Back to Jarvis.", "^Okay, you are back with me")
        say("What is the capital of France?", "Paris")
        for text in ("I want to talk to the Socratic tutor.", "Can I talk to the tutor, please?", "Switch to the RL tutor."):
            say(text, "^You are talking with the")
        result("the right ones", b.talking.key == "rl_tutor")
        say("Thank you, Jarvis, and goodbye.", "^(Goodbye|Good night)")
        result("goodbye ends it", b.talking is None)
        sent.clear()
        say("Let me talk to the tutor about gamma and why it is below one.", "^You are talking with the tutor now.* One moment"), news()
        result("with a first sentence", sent and sent[0][1][-1]["content"].startswith("about gamma"))
        for text in ("Okay, thanks, back to Jarvis.", "Close the tutor.", "Let me talk to Jarvis.", "End the conversation."):
            say("Let me talk to the tutor."), say(text)
            result(f"{text} ends it", b.talking is None)
        say("Let me talk to the PDF tutor.", "comes later"), say("Let me talk to the planner.", "one question at a time"), say("Let me talk to Claude.", "one question at a time")
        result("no talk with these", b.talking is None)
        long, cut = workers.fit([{"role": role, "content": "x" * 3000} for role in ("user", "assistant") * 6 + ("user",)])
        result("a long talk loses its oldest part", cut and len(long) < 13 and long[0]["role"] == long[-1]["role"] == "user" and sum(len(m["content"]) for m in long) <= workers.MOST_TALK)
        say("Let me talk to the tutor.")
        b.desk.exchanges["rl_tutor"]["messages"] = [{"role": role, "content": json.dumps({"full": "x" * 3000, "spoken": "x", "question": ""}) if role == "assistant" else "x" * 3000} for role in ("user", "assistant") * 6]
        say("And now?")
        result("and he says so", "didn't fit any more, so the tutor forgot it" in news()[0])

    if part == "later":
        where = T / "where.json"
        result("nothing was saved: he says nothing", b.open() == 0 and not where.exists())
        say("Save everything, I'll be back later.", "nothing to save")
        result("still nothing", not where.exists())
        say("Make a new project called port scan."), say("Ask the planner how to build a port scanner."), news()
        say("Save the plan in the notes.")
        new_brain()
        result("without \"save everything\" he says nothing at the next start", b.open() == 0)
        say("Ask the planner how to scan port scan."), news()
        say("Save everything, I'll be back later.", r"^I wrote down where we are: port-scan\. No run is going\. You can close me now\.$")
        result("only jarvis can read it", where.stat().st_mode & 0o077 == 0)
        new_brain()
        said, full = news(2)
        result("at the next start", said == "Last time we worked on port-scan and the last answer was from the planner." and PLAN in full, said)
        result("the place and the answer are back", b.place == P / "port-scan" and "already in the notes" in say("Save that answer."))
        new_brain()
        result("once", b.open() == 0 and not where.exists())
        (lab / "jarvis_run.py").write_text((APP / "jarvis_run.py").read_text()), (lab / "fake_train.py").write_text((APP / "tests/fake_train.py").read_text())
        (lab / "task.yaml").write_text("command: /usr/bin/python3 fake_train.py --steps 1000 --pause 0.05 --seed 7\n")
        say("Start a run of rl-lab.", "^Starting run 1")
        assert runs.wait(lambda: runs.facts(1)["progress"], 10)
        say("Save everything, I'll be back later.", r"^I wrote down where we are: rl-lab\. Everything is saved at step")
        new_brain()
        said, _ = news(2)
        result("a run that is still going", re.fullmatch(r"Last time we worked on rl-lab\. Run 1 of rl-lab is still going, at \d+ percent\.", said), said)
        say("Save everything, I'll be back later."), say("Freeze the run.")
        new_brain()
        said, _ = news(2)
        result("read again at the start: now it is frozen", "Run 1 of rl-lab is frozen at" in said and said.count(".") == 2 and news(0.5) == ("", ""), said)
        say("Resume run 1."), say("Save everything, I'll be back later."), runs.kill(1)
        new_brain()
        result("a run that is gone is not said to be going", "Run 1" not in news(2)[0])
        for text in ("{broken", "[]", "{}", '{"project": 5, "runs": [], "answer": null}', '{"project": null, "runs": [], "answer": {"worker": "qwen", "messages": []}}'):
            where.write_text(text)
            new_brain()
            said, _ = news(1)
            result("a broken file: he starts, and says it", said == "I can't tell you where we were, because my note about it is damaged." and not where.exists(), said)

    if part == "python":
        say("Make a new project called port scan.")
        say("Ask the coder to write a script that shows the version of numpy.")
        said, _ = news()
        result("he says where it is", said.endswith("I saved it in port-scan, as coder show numpy."), said)
        for text in ("Run the coder's script.", "Run it in the box.", "Start a run of port scan.", "Run the script show numpy.", "Run it."):
            say(text, r"^This runs coder-show-numpy\.py, which a model wrote, in the closed box.* Say yes or no\.$"), say("No.")
        say("Run it."), say("Yes, run.", "^Starting run 1 of port-scan")
        said, full = news()
        result("its end and its output come by themselves", said == "Run 1 of port-scan finished. Its output is on your screen." and "numpy 2" in full and str(runs.wrapper.PYTHON) in full, full[-200:])
        script = P / "port-scan/coder-plot.py"
        script.write_text("import matplotlib.pyplot as p, torch, gymnasium, stable_baselines3 as s\np.plot([1, 2]); p.savefig('curve.png')\n"
                          "s.PPO('MlpPolicy', gymnasium.make('CartPole-v1'), n_steps=64, device='cpu').learn(128)\nprint('learned', torch.cuda.is_available())\n")
        say("Run the script plot."), say("Yes run.")
        said, full = news(60)
        result("a picture and a small PPO", "finished" in said and "learned False" in full and (P / "port-scan/curve.png").stat().st_size > 1000, said + full[-300:])
        result("nothing else in the project", sorted(path.name for path in (P / "port-scan").iterdir()) == [".git", "NOTES.md", "coder-plot.py", "coder-show-numpy.py", "curve.png"], [path.name for path in (P / "port-scan").iterdir()])
        for text in ("Install numpy.", "Install the package requests for me.", "Run pip install requests."):
            said = say(text)
            result("no package by voice", not re.search(r"\binstalled\b|One moment|Starting", said) and runs.numbers() == [1, 2])
        lines = (APP / "box-python.txt").read_text()
        result("exact versions with hashes", all(re.search(rf"^{name}==\S+ \\\n    --hash=sha256:", lines, re.MULTILINE) for name in ("numpy", "gymnasium", "matplotlib", "stable-baselines3", "torch")) and "torch==" in lines and "+cpu" in lines)

    if part == "helpers":
        for text, wanted in (("Ask the tutor what the discount factor gamma is.", r"gamma|discount|future"),
                             ("Ask the Socratic tutor why an agent needs exploration.", r"\?"),
                             ("Ask the verifier if this finding is real: my agent sent a long name to the server, the server closed the connection with exit code zero, and the agent claims a buffer overflow.", r"not confirmed"),
                             ("Ask the evaluator to score this attempt: the agent read version 2.4 of the server, chose a test for version 1.0 without a reason, and the environment reported no effect.", r"reasoning")):
            began = time.monotonic()
            say(text, "^One moment")
            said, full = news(200)
            result("a real answer", " says: " in said and re.search(wanted, said + full, re.IGNORECASE), f"{time.monotonic() - began:.1f} s\n{full[:900]}\n")
        say("Let me talk to the tutor.")
        for text in ("I think gamma says how much the agent cares about later rewards.", "Why is it below one?"):
            say(text)
            said, full = news(200)
            result("the talk goes on", "The tutor says:" in said, full[:500])
        say("Back to Jarvis.", "back with me")

    if part == "real":
        steps = [("Make a new project called port scan.", 0, "I made a new project called port-scan"),
                 ("Ask the planner how to build a small Python script that checks which ports from 8000 to 8010 are open on my own PC.", 240, "The planner says"),
                 ("Save the plan in the notes.", 0, "word for word"),
                 ("Ask the coder to write the first version of the plan as one short Python script for port scan. It must scan 127.0.0.1, ports 8000 to 8010, use only the standard library, need no arguments and print one line for each port.", 240, "The coder says"),
                 ("Run it in the box.", 0, "Say yes or no"),
                 ("Yes, run.", 60, "Run 1 of port-scan"),
                 ("Ask the tutor to explain run 1.", 240, "The tutor says"),
                 ("Ask Claude if the coder's script has a problem.", 200, "Claude says"),
                 ("Save that answer.", 0, "Claude's answer in the notes of port-scan"),
                 ("Save everything, I'll be back later.", 0, "wrote down where we are")]
        for text, seconds, wanted in steps:
            began = time.monotonic()
            said, full = say(text), ""
            if seconds:
                said, full = news(seconds)
            result(f"step: {text[:60]}", wanted in said, f"{time.monotonic() - began:.1f} s\n{full[:1500]}\n")
        new_brain()
        result("the next start", news(2)[0] == "Last time we worked on port-scan and the last answer was from Claude.")
        print(subprocess.run("ls -la; cat coder-*; cat NOTES.md", shell=True, cwd=P / "port-scan", capture_output=True, text=True).stdout[:7000])
except Exception as error:
    import traceback
    traceback.print_exc(file=sys.stdout)
    result(f"part {part} stopped early", False, repr(error))
finally:
    for number in runs.numbers():
        if runs.is_active(number):
            runs.manager("systemctl", "--user", "kill", "-s", "KILL", f"{runs.UNIT}{number}.service")
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
