"""One small check for each fix after the owner's first voice test of phase 3. About 20 seconds, Jarvis's model must be loaded.

    /srv/jarvis/venv/bin/python tests/fixes.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import tokenizers
import yaml

sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent.parent / "client")]
import brain
import ears
import jarvisd
import models
import runs
import workers

T = Path(tempfile.mkdtemp())
models.LOG = T
brain.PROJECTS, brain.TRASH, brain.WISHES, workers.ANSWERS = T / "projects", T / "trash", T / "wishes.md", T / "answers.json"
runs.JOBS, runs.UNIT, brain.CODER_FILES = T / "jobs", "jarvis-test-", T / "coder-files.json"
brain.PROJECTS.mkdir()
config = yaml.safe_load((models.APP / "config.yaml").read_text())
failures = []


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def new_brain():
    workers.ANSWERS.unlink(missing_ok=True)
    return brain.Brain(config, jarvisd.save_event)


def say(text):
    return b.turn({"text": text})["say"]


def coder_answers(name, code="```python\nprint(1)\n```", question="write a logging script"):
    """Let the coder give a pretend answer. Returns what the owner hears."""
    workers.Call.ask = lambda self, worker, messages: {"full": code, "spoken": "Done.", "file": name}
    b.desk.ask([b.workers["coder"]], question)
    end = time.monotonic() + 5
    while time.monotonic() < end:
        news = b.news()
        if "id" in news:
            b.told(news["id"])
            return news["say"]
        time.sleep(0.02)
    return "NOTHING"


b = new_brain()
real_ask = workers.Call.ask

# 1
result("1 reply buffer", brain.fix_words("Ask Qwen what reply buffer is.", config) == "Ask Qwen what replay buffer is.")
count = len(tokenizers.Tokenizer.from_file(str(models.MODELS / "voice/whisper-small.en/tokenizer.json")).encode(config["vocabulary"], add_special_tokens=False).ids)
result("1 the vocabulary fits", count < 223, f"{count} tokens")
result("1 every worker knows the owner's field", all("cybersecurity, on Ubuntu" in w.prompt for w in b.workers.values()))
# 2
result("2 the same words as in ears.py", brain.NOTHING_ASKED.pattern == ears.NOTHING_ASKED.pattern)
asked, real_understand = [], b.understand
b.understand = lambda heard: asked.append(heard) or {"action": "answer", "target": [], "details": "", "say": "Fine."}
result("2 okay gets silence", [say(t) for t in ("Okay.", "Right, good.", "Mhm.", "Good, Jarvis.")] == [""] * 4 and not asked)
b.turns = [{"user": "x", "assistant": json.dumps({"say": "Which model should I ask?"})}]
result("2 but not after a question", say("Yeah.") == "Fine." and asked == ["Yeah."])
b = new_brain()
b.ask_yes("delete", lambda: "deleted")
result("2 okay is not a yes", "nothing" in say("Okay."))
sent, real_call = [], models.call
def listen_in(path, body=None, **more):
    sent.append(body["messages"][-1]["content"])
    return real_call(path, body, **more)
models.call = listen_in
b = new_brain()
b.turns = [{"user": "Hello.", "assistant": json.dumps({"say": "Hello."})}]
b.understand("What is a policy?"), b.understand("What time is it?")
result("2 the clock only if he asks", "It is " not in sent[0] and "It is " in sent[1])
models.call = real_call
result("2 he can still tell the time", time.strftime("%Y") in say("What is the date today?") or "26" in say("What is the date today?"))
# 3, with the real conversation from 26 December
for why in ("I didn't ask you at the time, I just only said okay. Why you told me the time?", "Why did you say that?", "Okay, why did you tell me the time?"):
    b = new_brain()
    b.turns = [{"user": "Okay.", "assistant": json.dumps({"action": "answer", "target": [], "details": "", "say": "It is Saturday, 00:11."})}]
    answer = say(why)
    result("3 no invented reason", "mistake" in answer.lower() and "because" not in answer.lower(), answer)
result("3 a normal why still gets an answer", "mistake" not in say("Why do agents need exploration?").lower())
# 4
unsure = {"action": "clarify", "target": [], "details": "", "say": ""}
result("4 long sentence is not repeated", b.act(dict(unsure), "the blue one with the thing over there on top") == "I'm not sure what you mean. Please say it another way.")
result("4 short one is", "the blue one" in b.act(dict(unsure), "the blue one"))
# 5
b = new_brain()
reply = b.turn({"text": "Who can I ask?"})
result("5 names for the ears", reply["say"] == "You can ask Qwen, Gemma, DeepHat, Cisco, the planner, the coder, the tutor, the socratic tutor, the verifier, the evaluator and Claude.", reply["say"])
result("5 list for the screen, one sentence each", "- The coder: Python and bash.\n" in reply["full"] and "27B" not in reply["full"] and "The PDF tutor" in reply["full"])
# 6
b = new_brain()
b.desk.ask = lambda *a: None
fixed = [b.turn(r)["say"] for r in [{"text": "Ask Qwen what a policy is."}, {"text": ""}] * 5]
result("6 fixed lines: sir once in five", [("sir" in s.lower()) for s in fixed] == [False] * 4 + [True] + [False] * 4 + [True], fixed[0] + " / " + fixed[9])
b = new_brain()
heard = [coder_answers("x", "no code") for _ in range(5)]
result("6 answers too, and their words stay", heard[:4] == ["The coder says: Done."] * 4 and heard[4] == "Sir, the coder says: Done.", heard[4])
# 7
b = new_brain()
locked = brain.PROJECTS / "locked-lab"
locked.mkdir()
locked.chmod(0o555)
spoken = coder_answers("x", question="write a script for locked lab")
result("7 a folder he may not write in", spoken == "The coder says: Done. There is code on your screen. I couldn't save the code in locked-lab.", spoken)
result("7 nothing stays open", b.desk.open() == 0)
b.desk.on_answer = lambda job: 1 / 0
result("7 any other bug there", "Done." in coder_answers("x"))
workers_says, workers.says = workers.says, lambda *a: 1 / 0
result("7 and before it", "went wrong" in coder_answers("x"))
workers.says = workers_says
# 8
b = new_brain()
for name in ("logging.py", "../../Plot Rewards!", "", "coder-plot-rewards"):
    coder_answers(name)
names = sorted(str(p.relative_to(brain.PROJECTS)) for p in brain.PROJECTS.rglob("*.py"))
result("8 safe names", names == ["scratch/coder-logging.py", "scratch/coder-plot-rewards-2.py", "scratch/coder-plot-rewards.py", "scratch/coder-script.py"], names)
# 9
result("9 the simple reward", brain.fix_words("Ask Qwen if the simple reward is better.", config) == "Ask Qwen if the simple reward is better."
       and brain.fix_words("Ask Gemma to explain the simple reward.", config) == "Ask Gemma to explain that in simpler words.")
# 10
general = {"action": "answer", "target": [], "details": "", "say": "If the reward is stuck, the agent has usually stopped exploring."}
claim = {**general, "say": "Yes, the run is finished."}
result("10 general answers stay", all(b.act(dict(general), q) == general["say"] for q in ("What does it mean if the reward is stuck?", "Why do rewards get stuck?")))
result("10 no claims about his run", all(b.act(dict(claim), q) in ("No run is going.", "I don't know that job. There are no runs yet.") for q in ("Is the run finished?", "How is my training going?", "Did my agent get better?", "Is the reward stuck?", "Is run 3 finished?")))

# found by the sound test: right after a question to Qwen, he wanted to ask Qwen everything
wrong = []
for first in ("Ask Qwen what a replay buffer is.", "Ask it to explain more."):
    for question, word in (("What is the capital of France?", "Paris"), ("What is the capital of Spain?", "Madrid"),
                           ("How many legs does a spider have?", "eight"), ("Who wrote Hamlet?", "Shakespeare")):
        b = new_brain()
        b.desk.ask = lambda *a: None
        b.desk.last = {"worker": b.workers["qwen"], "messages": [], "full": "x", "spoken": "x", "waits": False}
        b.desk.working = lambda: [{"names": "Qwen", "question": "What is a replay buffer?"}]
        say(first)
        answer = say(question)
        if word not in answer:
            wrong.append(f"{question} {answer}")
result("a normal question after a question to a model", not wrong, wrong)
jarvisd.BRAIN = b = new_brain()
for text in ("Who can I ask?", "Okay."):
    jarvisd.answer({"text": text}, config)
result("the log still works", "You can ask" in jarvisd.show_log(200) and "Question:" in jarvisd.show_last())
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
