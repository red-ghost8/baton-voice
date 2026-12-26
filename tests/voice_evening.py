"""The owner's voice test of phase 6 on 26 December 2026, 15:40 to 15:46: his own sentences, and the six small things after it. About 20 seconds; Jarvis's model must be loaded.

    /srv/jarvis/venv/bin/python tests/voice_evening.py           all parts at the same time
    /srv/jarvis/venv/bin/python tests/voice_evening.py PART      yes (what counts as one) save (and closed runs) words (what Whisper gets wrong) names (projects and notes)
                                                                late (16:22 to 16:25: "a Claude", the same sentence again, "For Jarvis")

The runs are real ones in the real box, but with small pretend scripts.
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
import models
import runs
import workers

signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped from outside"))      # so the clean-up at the end still runs

PARTS = ["yes", "save", "words", "names", "late"]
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
config = yaml.safe_load((models.APP / "config.yaml").read_text())
lab, port = P / "rl-lab", P / "portscan"
lab.mkdir(parents=True), port.mkdir()
for file in ("tests/fake_train.py", "jarvis_run.py"):
    (lab / Path(file).name).write_text((APP / file).read_text())
(lab / "task.yaml").write_text("command: /usr/bin/python3 fake_train.py --steps 1000 --pause 0.05 --seed 7\n")
script = port / "coder-port-scanner-step1.py"
script.write_text("print('socket is ready')\n")
failures = []


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def new_brain():
    global b
    b = brain.Brain(config)
    b.asked = []
    b.desk.ask = lambda who, question, earlier=(): b.asked.append(([w.key for w in who], question))


def say(text, wanted=None):
    global screen
    reply = b.turn({"text": text})
    screen = reply.get("full", "")
    print(f"      You: {text}\n      Jarvis: {reply['say']}", flush=True)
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
            return found["say"].removeprefix("Sir, "), found["full"]
        time.sleep(0.05)
    return "", ""


def state(number):
    return runs.facts(number)["state"]


ASKS_AGAIN = r"^I'm not sure that I heard you right\. Say yes {}, or no\.$"
try:
    new_brain()
    if part == "yes":
        b.place = port
        for number, text in enumerate(("Yes, Ron.", "Yes, Tran.", "Yes.", "Yes please.", "Do it.", "Yeah, Ron.", "Yes, run."), 1):
            script.write_text(f"print('script {number}')\n")                             # a changed file needs a new yes
            say("Run it in the box.", r"Say yes or no\.$")
            say(text, rf"^Starting run {number} of portscan")
            assert runs.wait(lambda: not runs.going(), 10)
        count = len(runs.numbers())
        script.write_text("print('not yet')\n")
        for text in ("No.", "Yes, stop.", "Yes, wait.", "Yes, don't.", "No, Ron.", "Okay.", "What is the capital of France?"):
            say("Run it in the box."), say(text)
            say("Yes, run.")
            result(f"\"{text}\" is no yes, and closes the question", len(runs.numbers()) == count)
        say("Run it in the box.")
        for text in ("Yes, Ron went home.", "Yes, delete.", "Yes, later.", "Yes, but."):
            say(text, r"^I'm not sure that I heard you right\. Say yes or no\.$")
        result("strange answers start nothing", len(runs.numbers()) == count)
        say("Yes, run.", "^Starting run")
        assert runs.wait(lambda: not runs.going(), 10)
        # deleting and killing need their word
        old = lab / "old-notes.txt"
        old.write_text("x")
        say("Delete the file old notes.", "Say yes delete")
        for text in ("Yes.", "Yes please.", "Do it.", "Yes, the lead.", "Yes, Ron.", "Yes, run."):
            say(text, ASKS_AGAIN.format("delete"))
        result("nothing is deleted", old.exists())
        say("Yes, delete.", "^Moved 1 file")
        old.write_text("x")
        say("Delete the file old notes."), say("Yes."), say("No.", r"^I did nothing\.$"), say("Yes, delete.")
        result("a no closes it", old.exists())
        say("Delete the file old notes.")
        b.pending["until"] = 0
        say("Yes, Ron.", "too long ago"), say("Yes, delete.")
        result("a late yes neither", old.exists())
        say("Start a run of rl-lab.", "^Starting run")
        number = runs.numbers()[-1]
        assert runs.wait(lambda: runs.facts(number)["progress"], 10)
        say("Kill the run.", "Say yes stop")
        for text in ("Yes.", "Yes, Ron.", "Yes, stock."):
            say(text, ASKS_AGAIN.format("stop"))
        result("nothing is killed", state(number) == "running")
        say("Yes, stop.", rf"^Run {number} is killed\.")

    if part == "save":
        say("Start a run of rl-lab.", "^Starting run 1")
        assert runs.wait(lambda: runs.facts(1)["progress"], 10)
        say("Okay, can you stop run 1 and run another one with 900 steps?", r"^Run 1 is stopped and saved\. Starting run 2")
        result("run 1 is closed", state(1) == "frozen" and runs.is_closed(1))
        runs.kill(2)
        b.place = port
        say("Save everything, I'll be back later.", r"^I wrote down where we are: portscan\. No run is going\. You can close me now\.$")
        result("not kept for the next start", json.loads((T / "where.json").read_text())["runs"] == [])
        new_brain()
        said, _ = news(2)
        result("the next start doesn't bring it up", said == "Last time we worked on portscan.", said)
        say("What happened to run 1?", r"^Run 1 of rl-lab is frozen at \d+ percent")
        say("Resume run 1.", r"^Run 1 of rl-lab goes on from")
        result("then it is open again", not runs.is_closed(1))
        assert runs.wait(lambda: state(1) == "running" and runs.facts(1)["progress"], 10)
        say("Save everything, I'll be back later.", r"^I wrote down where we are: portscan\. Everything is saved at step")
        say("Stop the run.", "saved and frozen")
        say("Save everything, I'll be back later.", r"^I wrote down where we are: portscan\. No run is going\. Run 1 is already saved at step [\d,]+\. You can close me now\.$")
        new_brain()
        said, _ = news(2)
        result("a run that he only stopped is still brought up", "Run 1 of rl-lab is frozen at" in said, said)
        # a script without progress
        say("Run the script port scanner step1."), say("Yes, Ron.", "^Starting run 3 of portscan")
        said, full = news()
        result("finished, without progress", said.startswith("Run 3 of portscan finished.") and re.search(r"Run 3 of portscan, finished\.\n", full) and "beginning" not in said + full, full)
        script.write_text("import time\ntime.sleep(60)\n")
        say("Run the script port scanner step1."), say("Yes, Tran.", "^Starting run 4")
        say("What is the status?", r"^Run 4 is still going\. It doesn't say how far it is")
        result("nor on the screen", "Run 4 of portscan, running." in screen and "beginning" not in screen, screen)
        say("Kill the run."), say("Yes, stop.")
        say("Status of run 4.", r"^Run 4 of portscan was killed\.$")

    if part == "words":
        fixed = {"Run sex.": "Run six.", "What about run sex?": "What about run six?", "Make a new product called port scan.": "make a new project called port scan.",
                 "Please make a new product called port scan.": "Please make a new project called port scan.", "New product called port scan.": "make a new project called port scan.",
                 "Did it treat the goal?": "did it reach the goal?", "What it's loading right now?": "what is loaded right now?", "Well it's loading right now.": "what is loaded right now.",
                 "Jarvis, what it's loading right now?": "Jarvis, what is loaded right now?", "Internet in the box.": "run it in the box.", "Internet in the box, please.": "run it in the box, please.",
                 "Zoom run 3.": "resume run 3.", "Let's zoom run 3.": "Let's resume run 3.", "Qwet Qwen.": "quit Qwen.", "Start a run of nrl-lab.": "Start a run of rl-lab."}
        for text, wanted in fixed.items():
            got = brain.fix_words(text, config)
            result(f"{text} -> {wanted}", got.lower() == wanted.lower(), got)
        same = ["How should I treat the goal?", "Did it treat the goal as a wall?", "Is there internet in the box?", "There is no internet in the box.", "Write a note about the new product called Atlas.",
                "Ask Qwen how to name a new product called Atlas.", "Well, it's loading right now.", "I don't know what it's loading right now.", "Is it still loading right now?",
                "Ask Gemma what a zoom run is.", "Zoom in on run 3.", "The product is called Atlas.", "Run six is good.", "Quit Qwen.", "Start a run of rl-lab.", "Ask Qwen what the goal is."]
        changed = [text for text in same if brain.fix_words(text, config) != text]
        result("normal sentences stay as they are", not changed, changed)
        # every sentence of the older tests, with and without the new words
        new = {"run sex", "nrl-lab", "qwet Qwen"}
        before = {**config, "heard_as": {wrong: right for wrong, right in config["heard_as"].items() if wrong not in new}, "heard_at_start": {}, "heard_alone": {}}
        texts = {text for file in (APP / "tests").glob("*.py") if file.name not in (Path(__file__).name, "facts.py") for text in re.findall(r'"([A-Z][^"\n]{3,}[.?])"', file.read_text())}
        changed = {text for text in texts if brain.fix_words(text, config) != brain.fix_words(text, before)}
        result(f"{len(texts)} sentences of the older tests: only his own wrong words change", len(texts) > 300 and changed == {"Let's zoom run 3.", "Qwet Qwen, and I told you I need 20 episodes."}, changed)
        # and what Jarvis does with them
        say("Make a new product called fuzz lab.", "^I made a new project called fuzz-lab")
        for text in ("What it's loading right now?", "Well it's loading right now."):
            say(text, "^Loaded now: my own model")
        b.place = port
        say("Internet in the box.", r"^This runs coder-port-scanner-step1\.py"), say("No.")
        say("Zoom run 3.", "don't know that job"), say("Status of run sex.", "don't know that job")
        say("Start a run of nrl-lab.", "^Starting run 1 of rl-lab")
        assert runs.wait(lambda: runs.facts(1)["progress"], 10)
        say("Did it treat the goal?", "^Run 1 is")
        say("Stop the run."), say("Zoom run 1.", "^Run 1 of rl-lab goes on from")
        b.desk.last = b.desk.exchanges["qwen"] = {"worker": b.workers["qwen"], "messages": [], "full": "x", "spoken": "x", "question": "", "waits": False}
        say("Qwet Qwen.", r"^Okay, Qwen is closed\.$")

    if part == "names":
        for text in ("portscan", "port scan", "port-scan", "PortScan", "Port Scan", "port_scan"):
            result(f"{text} is portscan", b.named_project(f"What about the {text} project?") == port)
        for text in ("I scan the port.", "The port scans are slow.", "Report scan results.", "Support scan.", "Which port? Scan it."):
            result(f"{text} is not", b.named_project(text) is None)
        for text in ("Make a new project called PortScan.", "Make a new project called port scan.", "Make a new project called port-scan."):
            say(text, r"^There is already something called portscan in the projects\.")
        say("Run the script in port scan.", r"^This runs coder-port-scanner-step1\.py"), say("No.")
        say("Make a new project called WebFuzz.", "^I made a new project called web-fuzz, with git")
        result("the folder", (P / "web-fuzz/NOTES.md").exists() and b.place == P / "web-fuzz")
        for text in ("webfuzz", "web fuzz", "web-fuzz", "WebFuzz"):
            result(f"{text} is web-fuzz", b.named_project(f"the notes of {text}") == P / "web-fuzz")
        say("Make a new project called web fuzz two.", "called web-fuzz-two")
        result("the longest name counts", b.named_project("Go to web fuzz two.") == P / "web-fuzz-two" and b.named_project("Go to web fuzz.") == P / "web-fuzz")
        say("Make a new project called DeepHat.", "can't use the name")
        script.unlink(), (port / "NOTES.md").unlink(missing_ok=True), port.rmdir()
        say("Make a new project called PortScan.", "^I made a new project called port-scan, with git and notes")
        # notes
        last = lambda key, full: {"worker": b.workers[key], "messages": [{"role": "user", "content": "how to scan"}, {"role": "assistant", "content": "{}"}], "full": full, "spoken": "x", "question": "", "waits": False}
        for number, (text, wanted) in enumerate((("Save the plan in this note.", "the planner's plan"), ("Save the plan in these notes.", "the planner's plan"), ("Save the plan in the notes.", "the planner's plan"),
                                                 ("Save that answer in this note, please.", "the planner's plan"), ("Write that in these notes.", "the planner's plan"))):
            b.desk.last = b.desk.exchanges["planner"] = last("planner", f"# Plan {number}")
            say(text, rf"^I saved {wanted} in the notes of port-scan, word for word\.$")
            result("word for word", f"# Plan {number}\n" in (P / "port-scan/NOTES.md").read_text())
        text = (P / "port-scan/NOTES.md").read_text()
        for one in ("Don't save the plan in this note.", "Did you save the plan in these notes?"):
            say(one)
        result("these save nothing", (P / "port-scan/NOTES.md").read_text() == text)

    if part == "late":
        claude_got = lambda: [question for who, question in b.asked if who == ["claude"]]
        for text, question in (("Ask a Claude what a firewall is.", "What a firewall is"), ("Ask a cloud what a firewall is.", "What a firewall is"), ("Jarvis, please ask a Claude why the sky is blue.", "Why the sky is blue"),
                               ("Tell a Claude to explain firewalls.", "To explain firewalls")):
            new_brain()
            say(text, "^One moment")
            result("without another question", claude_got() == [question], b.asked)
        for text in ("Ask a Claude. No, wait, don't.", "Ask a Claude... no, never mind.", "Ask a Claude what a firewall is. No, wait, don't."):
            new_brain()
            say(text, r"^Okay, I sent nothing to Claude\.$"), say("Yes."), say(text)
            result("nothing is sent", not b.asked, b.asked)
        # the same sentence again is a yes, but only to "Shall I ...?"
        ask = "What does Claude think about PPO?"
        new_brain()
        say(ask, r"^Shall I send that to Claude\?$"), say("what does Claude think about PPO", "^One moment")
        result("sent once", len(claude_got()) == 1, b.asked)
        say(ask, "^Shall I"), say("What does Claude think about DQN?", "^Shall I")
        result("another sentence is no yes", len(claude_got()) == 1, b.asked)
        b.pending["until"] = 0
        say("What does Claude think about DQN?", "^Shall I")
        result("nor is it a minute later", len(claude_got()) == 1, b.asked)
        new_brain()
        order = "The rl-lab with seed 7."
        say(order, "^Shall I start a run"), say(order, "^Starting run 1")
        assert runs.wait(lambda: runs.facts(1)["progress"], 10)
        say("Start a run of rl-lab with seed 8."), say("Start a run of rl-lab with seed 8.", "Shall I stop it and start")
        result("a question that begins with other words needs a real yes", [fact["number"] for fact in runs.going()] == [1])
        for text, wanted in (("Kill the run.", "Say yes stop"), ("Kill the run.", "Say yes stop"), ("Delete the file coder port scanner step1.", "Say yes delete"), ("Delete the file coder port scanner step1.", "Say yes delete")):
            say(text, wanted)
        b.place = port
        say("Run it in the box.", r"Say yes or no\.$"), say("Run it in the box.", r"Say yes or no\.$")
        result("killing, deleting and code from a model keep their question", script.exists() and state(1) == "running" and runs.numbers() == [1])
        say("Run it in the box."), say("Yeah."), say("No.")
        runs.kill(1)
        # one short word before "Jarvis," is only his name
        for text in ("For Jarvis, save everything I will be back later.", "Hey Jarvis, save everything, I will be back later.", "Or, Jarvis, save everything I will be back later."):
            say(text, r"^I wrote down where we are: portscan\.")
        for text in ("No, Jarvis, save everything.", "Don't, Jarvis, save everything.", "Stop, Jarvis, talking.", "Yes, Jarvis, do it.", "Ask, Jarvis, the tutor.", "For Jarvis save the plan.", "Talk to Jarvis, please.", "Tell Jarvis, that is good.",
                     "Is it Jarvis, or not?"):
            result(f"{text} keeps its words", brain.fix_words(text, config) == text, brain.fix_words(text, config))
        say("Delete the file coder port scanner step1.", "Say yes delete"), say("No, Jarvis, yes delete."), say("Don't, Jarvis, delete it.")
        result("no and don't still mean no", script.exists())
        # the coder's prompt
        result("the coder knows about the box", "never tell me to run one myself" in b.workers["coder"].prompt)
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
