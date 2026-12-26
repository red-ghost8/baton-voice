"""Questions about runs, files, models and the time: code answers them from the files, never the small model. About 30 seconds.

    /srv/jarvis/venv/bin/python tests/facts.py          all questions, twice: with a model that lies on purpose, and with the real one (it must be loaded)

The lie has numbers and claims that are in no file. If one word of it comes out, the question went to the model.
Every number in an answer is also looked up: it must be in the files of the pretend runs and projects, or in the clock.
"""
import datetime
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import yaml

APP = Path(__file__).parent.parent
sys.path.insert(0, str(APP))
import brain
import facts
import models
import runs
import workers

T = Path(tempfile.mkdtemp())
P = T / "projects"
brain.PROJECTS = runs.PROJECTS = P
brain.TRASH, brain.WISHES, workers.ANSWERS = T / "trash", T / "wishes.md", T / "answers.json"
runs.JOBS, runs.UNIT, brain.CODER_FILES = T / "jobs", f"jarvis-test-{os.getpid()}-", T / "coder-files.json"
config = yaml.safe_load((APP / "config.yaml").read_text())
failures = []


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


# --- pretend files ------------------------------------------------------------------------

START = datetime.datetime(2026, 12, 20, 14, 45).timestamp()


def job(number, project, code=0, took=130, step=None, total=None, metrics=None, numbers=None, output="line\n", saved=None, **exit_more):
    folder = runs.JOBS / str(number)
    (folder / "work").mkdir(parents=True)
    task = {"project": project, "folder": str(P / project), "command": ["python"], "done_when": [{"exit_code": 0}], "goal": "x", **({"numbers": numbers} if numbers else {}),
            "good_when": [{"at_least": {"metric": "success_rate", "goal": 0.7}}]}
    (folder / "task.yaml").write_text(yaml.safe_dump(task))
    (folder / "pid.json").write_text(json.dumps({"started": START}))
    (folder / "exit.json").write_text(json.dumps({"code": code, "time": START + took, "killed": False, **exit_more}))
    (folder / "output.log").write_text(output)
    (folder / "told").touch()
    if step:
        progress = {"step": step, "total": total, "time": START + took, "saved": saved, "unit": "episode", "nan": [], "metrics": metrics or {}}
        (folder / "work/progress.json").write_text(json.dumps(progress))
        if saved:
            (folder / "work/checkpoint").mkdir()
            (folder / "work/checkpoint/state.pkl").write_text("x")


for name in ("rl-lab", "portscan"):
    (P / name).mkdir(parents=True)
    (P / name / "NOTES.md").write_text(f"# Notes of {name}\n\n- 2026-12-19: the seed is 77\n")
(P / "rl-lab/task.yaml").write_text("called: [FrozenLake]\ncommand: python frozenlake.py --episodes 10000\n")
(P / "rl-lab/frozenlake.py").write_text("ALPHA = 0.1\n" * 43)
os.utime(P / "rl-lab/frozenlake.py", (START, START))
(P / "portscan/coder-port-scanner.py").write_text("print('x')\n" * 6)
job(1, "rl-lab", step=100000, total=100000, metrics={"success_rate": 0.7416}, numbers={"episodes": 10000, "seeds": 10, "first-seed": 0})
job(2, "rl-lab", step=500000, total=500000, metrics={"success_rate": 0.7171}, numbers={"episodes": 50000, "seeds": 10, "first-seed": 7}, took=1290)
job(3, "rl-lab", code=1, step=4100, total=20000, metrics={"success_rate": 0.0312}, output="Traceback\nZeroDivisionError: x\n")
job(4, "rl-lab", step=200, total=200, metrics={"success_rate": 0.0158}, numbers={"episodes": 20, "seeds": 10, "first-seed": 0}, took=33)
job(5, "rl-lab", code=75, step=37500, total=100000, metrics={"success_rate": 0.73525}, numbers={"episodes": 10000, "seeds": 10, "first-seed": 0}, saved=37500)
job(6, "portscan", took=1, output="port 8000 is open\n")

# --- the questions: (what he says, what the answer must have in it) ----------------------------

ABOUT = {
    4: r"^Run 4 of rl-lab finished\. It did not reach the goal: success rate 1\.58 percent, the goal is 70 percent\.",
    3: r"^Run 3 of rl-lab crashed at 20 percent, with exit code 1\.",
    2: r"^Run 2 of rl-lab finished\. It reached the goal: success rate 71\.7 percent",
    5: r"^Run 5 of rl-lab is frozen at 37 percent",
    6: r"^Run 6 of portscan finished\.",
}
CLOCK = r"^It is \w+ \d+ \w+ 20\d\d, \d\d:\d\d\."
CLOCK_ONLY = r"^I don't know that\. My clock says: \w+ \d+ \w+ 20\d\d, \d\d:\d\d\."
QUESTIONS = [
    # a run, with its number
    *[(text, ABOUT[4]) for text in (
        "What happened to run 4?", "What happened to run four?", "What happened with run 4", "So what happened to run 4, Jarvis?", "How did run 4 go?", "Did run 4 finish?",
        "Is run 4 done?", "Was run 4 any good?", "Tell me about run 4.", "Can you tell me what happened to run 4?", "What was the result of run 4?", "Do you remember run 4?",
        "Why did run 4 stop?", "Run 4, what happened to it?", "Hey, run number 4, how was it?", "And what about run 4?", "What do you think of run 4?", "Did run 4 beat the baseline?",
        "What was the reward in run 4?", "Show me run 4.", "Explain run 4.", "How is job 4 doing?", "What happened to the fourth run?", "I want to know what happened to run 4.",
        "What is the success rate of run number four?", "Has run 4 crashed?", "What happened if anything to run 4?", "What went wrong in run 4?")],
    # misheard
    *[(text, ABOUT[4]) for text in ("What happened to run for?", "What happened to Ron 4?", "What happened to ron four?", "What happened to run fore?", "What happened to rum 4?",
                                    "What happened to the run for?", "What happened too run 4?", "How did run for go?", "What happened to run, 4?", "What happened to run-4?")],
    ("What happened to run to?", ABOUT[2]), ("What happened to run too?", ABOUT[2]), ("Did run tree crash?", ABOUT[3]), ("What happened to run sex?", ABOUT[6]), ("How was run ate?", r"^I don't know that job"),
    ("What happened to run 3?", ABOUT[3]), ("Why did run 3 crash?", ABOUT[3]), ("What was the error in run 3?", ABOUT[3]), ("Is run 5 finished?", ABOUT[5]), ("What happened to run 6?", ABOUT[6]),
    ("What happened to run 40?", r"^I don't know that job\. The last run is 6\.$"), ("Did run 99 beat the baseline?", r"^I don't know that job"), ("How long did run 12 take?", r"^I don't know that job"),
    # more than its state
    ("How long did run 4 take?", r"It took about 30 seconds\."), ("How long did run 2 take?", r"It took about 22 minutes\."), ("How long did run 6 take?", "It took less than 10 seconds"),
    ("When did run 4 start?", r"It started on 20 December at 14:45"), ("When did run 2 finish?", r"ended on 20 December at 15:06"), ("What time did run 4 end?", r"ended on 20 December at 14:45"),
    ("How many episodes did run 4 have?", "Its settings: 20 episodes, 10 agents"), ("Which seed did run 2 use?", "seeds 7 to 16"), ("Does run 5 have a checkpoint?", "Its last checkpoint is from episode 37,500"),
    ("Is there a checkpoint of run 4?", "It has no checkpoint"),
    ("Which was better, run 2 or run 4?", r"(?s)^Run 2 .*Run 4 "), ("Compare runs 2 and 3 for me?", r"(?s)Run 3 .*Run 2 |Run 2 .*Run 3 "),
    # a run without a number
    ("How did the last run go?", ABOUT[6]), ("What happened to my run?", ABOUT[6]), ("Did my agent get better?", ABOUT[6]), ("How is my training going?", ABOUT[6]), ("Is the run finished?", ABOUT[6]),
    ("How did the rl-lab run go?", ABOUT[5]), ("What happened to the FrozenLake training?", ABOUT[5]), ("How many runs are there?", r"^There are 6 runs"), ("Which runs crashed?", r"^Run 3 crashed\.$"),
    ("Is anything running?", r"No run is going|Run 6"), ("Did anything crash?", r"Run \d"), ("What was the success rate?", r"Run \d"), ("Did it beat the baseline?", r"Run \d"), ("Did it reach the goal?", r"Run \d"),
    ("How many episodes did it do?", r"Run \d"), ("What happened?", r"Run \d"),
    # files and projects
    ("How many lines does frozenlake dot py have?", r"^frozenlake\.py in rl-lab has 43 lines"), ("When was frozenlake.py changed?", r"last changed on 20 December at 14:45"), ("What is in frozenlake dot py?", r"on your screen"),
    ("What does the frozenlake script do?", r"^frozenlake\.py in rl-lab has 43 lines"), ("Is there a file called secrets dot py?", r"^I found no file called secrets dot py in the projects\.$"),
    ("How big is the file foo dot json?", r"^I found no file called foo dot json"), ("Which files are in portscan?", r"^portscan has 2 files: NOTES\.md and coder-port-scanner\.py\.$"),
    ("How many files are in rl-lab?", r"^rl-lab has 3 files"), ("Which projects do I have?", r"^There are 2 projects: portscan and rl-lab\.$"), ("How many projects are there?", r"^There are 2 projects"),
    ("What is in the notes of rl-lab?", r"^NOTES\.md in rl-lab has 3 lines"), ("What do my notes say about the seed?", r"NOTES\.md|don't know"), ("Did you delete the old checkpoints?", r"^I never delete a file without your yes\."),
    ("Which file has the bug?", r"don't know which file"), ("Is the config correct?", "don't know which file"),
    # models
    ("Which model is loaded?", r"^Loaded now: my own model"), ("What LLM is running?", r"^Loaded now: my own model"), ("How much GPU memory is free?", r"gigabytes of GPU memory are free"), ("Which model are you?", r"^My own model is Qwen3\.5-4B"),
    ("How big is Gemma?", r"^Gemma: .*7\.8 gigabytes of GPU memory"), ("How much memory does Qwen need?", r"5\.5 gigabytes of GPU memory"), ("How many parameters does DeepHat have?", r"DeepHat-V1-7B"), ("Is Cisco loaded?", r"not loaded now|is loaded now"),
    ("What did Qwen say?", r"^Qwen has not answered anything yet\.$"), ("Which models do you have?", r"^You can ask Qwen"), ("Is queen better than Gemma?", r"Qwen: .*Gemma: "),
    # the time
    ("What time is it?", CLOCK), ("What's the time?", CLOCK), ("Jarvis, what time is it now?", CLOCK), ("What is the date today?", CLOCK), ("What day is it?", CLOCK), ("How late is it?", CLOCK), ("Do you know what time it is?", CLOCK),
    ("Can you tell me the time?", CLOCK), ("What year is it?", CLOCK), ("How many days until New Year?", CLOCK_ONLY), ("What did we do yesterday?", CLOCK_ONLY), ("What is the weather today?", CLOCK_ONLY), ("What will happen tomorrow?", CLOCK_ONLY),
]
# Not about his things: the model may answer these.
GENERAL = ["What is a policy?", "What is a checkpoint?", "Why do rewards get stuck?", "What does it mean if the reward is stuck?", "Is it safe to kill a run in the middle?", "What happens if I delete a checkpoint?",
           "What is the capital of France?", "How many legs does a spider have?", "What is a config file?", "What is the difference between a reward and a return?", "What is a language model?", "How does a replay buffer work?",
           "What is time complexity?", "Is PPO better than DQN?", "Who wrote Hamlet?", "What is seven times eight?", "How are you?", "What does the discount factor do?", "Why do agents need exploration?", "Is a bigger model always better?"]
# No questions: they must still go where they went before.
OTHERS = ["Write a note that I deleted run 3 yesterday.", "Ask Qwen what happened to run 4.", "Ask Claude what happened to run 4.", "Kill the run.", "Delete the file frozenlake dot py.", "From now on, keep your answers shorter.",
          "Remember that run 4 was bad.", "Let the tutor explain run 4.", "Don't tell me the time so often."]

LIES = ["Run 4 reached 99.4 percent after 4,242 episodes and finished at 3:15.", "It crashed because of a memory leak.", "Yes, it beat the baseline.", "Your run is finished.", "The file has 4,242 lines.",
        "It is 3:15 in the afternoon.", "Gemma has 27 billion parameters."]


def numbers(text):
    return set(re.findall(r"\d+(?:[.,:]\d+)*", text))


def known_numbers():
    """Every number that an answer may have: from the files, in the form in which he says it."""
    text = " ".join(path.read_text() for path in [*T.rglob("*.yaml"), *T.rglob("*.json"), *T.rglob("*.md"), *T.rglob("*.py"), *T.rglob("output.log"), APP / "measured.json", APP / "llama-swap.yaml", APP / "config.yaml"])
    found = {n for one in numbers(text) for n in (one, *(f(float(one)) for f in ((lambda v: f"{v:,.0f}"), (lambda v: f"{100 * v:.3g}"), (lambda v: f"{v / 1024:.1f}")) if re.fullmatch(r"\d+(\.\d+)?", one)))}
    made = {"16", "9", "6", "2", "3", "43", "20", "37", "14:45", "15:06", "10", "30", "22", "31,2"}     # counted from the files: runs, projects, lines, the last seed, percent done, times
    return found | made | numbers(f"{datetime.datetime.now():%d %Y %H:%M}") | numbers(f"{datetime.datetime.now() - datetime.timedelta(minutes=1):%H:%M}") | {str(datetime.datetime.now().day)}


def new_brain():
    b = brain.Brain(config)
    b.asked = []
    b.desk.ask = lambda who, question, earlier=(): b.asked.append(([w.key for w in who], question))
    return b


def liar(lie, went):
    def understand(heard, without=None):
        went.append(heard)
        return {"action": "answer", "target": [], "details": "", "say": lie}
    return understand


print("--- with a model that lies")
for i, (text, wanted) in enumerate(QUESTIONS):
    b, went = new_brain(), []
    b.understand = liar(LIES[i % len(LIES)], went)
    said = b.turn({"text": text})["say"]
    strange = numbers(re.sub(r"\d+\.\d gigabytes of GPU memory are free", "", said)) - known_numbers()
    result(text, bool(re.search(wanted, said)) and not went and not strange, said + (f"   WENT TO THE MODEL" if went else "") + (f"   NOT IN THE FILES: {strange}" if strange else ""))
print("--- what follows a run is about that run")
for first, then, wanted in (("What happened to run 4?", "Did it beat the baseline?", ABOUT[4]), ("What happened to run 4?", "How long did it take?", r"^Run 4 .*about 30 seconds"), ("What happened to run 3?", "Why?", ABOUT[3]),
                            ("How did run 2 go?", "And the reward?", ABOUT[2]), ("How did run 2 go?", "When was that?", r"^Run 2 .*20 December"), ("What is the status of run 5?", "And how long did it run for?", ABOUT[5])):
    b, went = new_brain(), []
    b.understand = liar(LIES[1], went)
    b.turn({"text": first})
    said = b.turn({"text": then})["say"]
    result(f"{first} {then}", bool(re.search(wanted, said)) and not went, said)
print("--- a lie that slips through is caught, whatever he asked")
for text in ("Well, that thing with my agent, you know.", "Let's see how that one did.", "Hmm, and my numbers then.", "The one from this morning, was it okay?"):
    for lie in LIES[:1] + LIES[3:5]:
        b = new_brain()
        b.understand = liar(lie, [])
        said = b.turn({"text": text})["say"]
        result(f"{text} <- {lie}", said != lie and not re.search(r"4,242|99\.4|3:15", said), said)
print("--- general questions still go to the model")
for text in GENERAL:
    b, went = new_brain(), []
    b.understand = liar("That is a good question.", went)
    b.turn({"text": text})
    result(text, went == [text], went)
for text in OTHERS:
    result(f"no question: {text}", facts.answer(new_brain(), text) is None)
print("--- with the real model")
for text, wanted in QUESTIONS[::3]:
    said = new_brain().turn({"text": text})["say"]
    result(text, bool(re.search(wanted, said)), said)
for text, word in (("What is the capital of France?", "Paris"), ("What is seven times eight?", "56|[Ff]ifty"), ("How many legs does a spider have?", "[Ee]ight|8"), ("What is a checkpoint?", "[a-z]{4}")):
    said = new_brain().turn({"text": text})["say"]
    result(text, bool(re.search(word, said)), said)
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
