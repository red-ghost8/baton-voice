"""Part A of phase 4: getting out of a model, "why did you say that?", what the models know. About 20 seconds.

    /srv/jarvis/venv/bin/python tests/phase4_talk.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))
import brain
import models
import runs
import workers

T = Path(tempfile.mkdtemp())
brain.PROJECTS, brain.TRASH, brain.WISHES, workers.ANSWERS = T / "projects", T / "trash", T / "wishes.md", T / "answers.json"
runs.JOBS, runs.UNIT, brain.CODER_FILES = T / "jobs", "jarvis-test-", T / "coder-files.json"
(brain.PROJECTS / "rl-lab").mkdir(parents=True)
config = yaml.safe_load((models.APP / "config.yaml").read_text())
failures, sent = [], []
ANSWER = {"full": "x", "spoken": "I can plan that.", "question": "Is it for research?"}


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def pretend(self, worker, messages):
    sent.append(messages)
    return dict(ANSWER)


def wait():
    while b.desk.working():
        time.sleep(0.02)
    news = b.news()
    b.told(news["id"])
    return news["say"]


def asked(first="Ask Qwen how to start with rl-lab."):
    """A new brain in which Qwen has just asked the owner something."""
    global b
    workers.ANSWERS.unlink(missing_ok=True)
    b = brain.Brain(config)
    b.turn({"text": first})
    heard = wait()
    sent.clear()
    return heard


workers.Call.ask = pretend
heard = asked()
result("spoken, then the question", heard == "Qwen says: I can plan that. Is it for research?" and b.model_waits(), heard)
b.turn({"text": "Yes, it is for research."})
wait()
result("his answer goes to Qwen", len(sent) == 1)
for text, want in (("OK.", ""), ("Okay.", ""), ("Good.", ""), ("Thanks.", "You're welcome."), ("Thank you, Jarvis.", "You're welcome.")):
    asked()
    say = b.turn({"text": text})["say"]
    result(f"{text} stays here and closes the question", say == want and not sent and not b.desk.working() and not b.model_waits(), repr(say))
for text in ("Close Qwen.", "Close, Qwen.", "Exit from Qwen, Jarvis.", "Leave it.", "Back to Jarvis.", "Okay, close Qwen please."):
    asked()
    say = b.turn({"text": text})["say"]
    result(text, say == "Okay, Qwen is closed." and not sent and not b.model_waits(), say)
asked("Ask the planner how to start with rl-lab.")
say = b.turn({"text": "shut the planner."})["say"]
result("shut the planner", say == "Okay, the planner is closed." and not sent, say)
asked()
b.turn({"text": "What is the capital of France?", "cut": True})
result("cut off: the question is closed", not b.model_waits() and not sent)
polite, ANSWER["question"], ANSWER["spoken"] = dict(ANSWER), "", "Understood. What would you like to work on next?"
asked()
result("a polite question at the end doesn't wait", not b.model_waits() and b.turn({"text": "OK."})["say"] == "" and not sent)
ANSWER.update(polite)
for text in ("Close the file.", "Go back to Qwen.", "Leave the old logs alone."):
    asked()
    result(f"{text} doesn't close Qwen", b.close_model(text) is None)

# why
def why(user, said):
    global b
    b = brain.Brain(config)
    b.turns = [{"user": user, "assistant": json.dumps({"action": "answer", "target": [], "details": "", "say": said})}]
    return b.turn({"text": "Why did you say that?"})["say"]


for user, said in (("Briefly, in one word, tell me for each one, what do I ask it for?", "Qwen for reasoning, Gemma for explanation, DeepHat for security testing."),
                   ("What is the capital of France?", "Paris."), ("Good evening.", "Good evening."), ("Are you loyal to me?", "I am loyal to you.")):
    say = why(user, said)
    result("a right answer has its reason", say.startswith("Because you ") and "mistake" not in say, say)
for user, said in (("Okay.", "It is Saturday, 00:11."), ("What is the capital of France?", "The replay buffer keeps old experiences."),
                   ("Ask the planner how to start with rl-lab.", "I can't stop runs yet.")):
    say = why(user, said)
    result("a wrong one is a mistake", say == "That was a mistake.", say)

# what the models get
b = brain.Brain(config)
result("Jarvis knows the owner", workers.about_me().strip() in b.rules())
brain.add_note(brain.PROJECTS / "rl-lab", "the seed is 4711")
sent.clear()
b.turn({"text": "Ask Qwen which seed I use in RL slash lab."})
wait()
result("the project's notes go along", "4711" in json.dumps(sent))
(brain.PROJECTS / "rl-lab/NOTES.md").unlink()
(T / "secret").write_text("secret")
(brain.PROJECTS / "rl-lab/NOTES.md").symlink_to(T / "secret")
result("notes that are a link are not read", brain.read_notes(brain.PROJECTS / "rl-lab") == "")
try:
    brain.add_note(brain.PROJECTS / "rl-lab", "x")
    result("and not written", False)
except OSError:
    result("and not written", (T / "secret").read_text() == "secret")
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
