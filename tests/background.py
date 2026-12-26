"""Real answers from the other models, in the background. 1 to 2 minutes; Jarvis's model must be loaded.

    /srv/jarvis/venv/bin/python tests/background.py

It loads Qwen and Gemma next to Jarvis and kills the Qwen that it started. Files go to a temporary folder.
"""
import json
import os
import signal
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
brain.PROJECTS.mkdir()
config = yaml.safe_load((models.APP / "config.yaml").read_text())
failures, began, events = [], time.monotonic(), []
QWEN = "Qwen3.5-9B-Q4_K_M.gguf"


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'} {time.monotonic() - began:5.1f}s {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def new_brain():
    return brain.Brain(config, lambda **event: events.append(event))


def moment(text):
    """"One moment.", with or without "sir"."""
    return text in ("One moment.", "One moment, sir.")


def say(text):
    reply = b.turn({"text": text})
    print(f"       You: {text}\n       Jarvis: {reply['say'][:300]}   (read {b.prompt_n} tokens)", flush=True)
    return reply["say"]


def news(seconds=120):
    """Wait for an answer the way the client does."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        reply = b.news()
        if "id" in reply:
            b.told(reply["id"])
            print(f"       by itself: {reply['say'][:500]}", flush=True)
            return reply
        time.sleep(0.2)
    return {"say": "", "full": ""}


def wait_until_writing():
    while not (models.running().get("qwen") == "ready"):
        time.sleep(0.1)
    time.sleep(1.5)


b = new_brain()
say("What is the capital of Italy?")
result("knows the last thing the owner said", "italy" in say("What was the last thing I said?").lower())
result("says noted", say("Don't say sir so often.") == "Noted.")

result("one moment", moment(say("Ask Qwen what a replay buffer is.")))
result("he can keep talking", "paris" in say("What is the capital of France?").lower() and b.desk.working() != [] or not b.desk.working())
first = news()
spoken = workers.QUOTED_WORD.sub(r"\1", b.desk.last["spoken"])
result("the answer comes by itself, word for word", first["say"].removeprefix("Sir, ").startswith(f"Qwen says: {spoken}"))
say("Ask it to explain more.")
sent = b.desk.working()[0]["question"] if b.desk.working() else ""
second = news()
result("explain more goes to the same model with its answer", len(b.desk.last["messages"]) == 4 and "Qwen says" in second["say"], sent[:60])

say("Ask the coder for a bash script that shows the free disk space, and a small table of the options it uses.")
coder = news(200)
short = b.desk.last["spoken"]
files = list((T / "projects/scratch").glob("*"))
result("the full answer has code", "```" in coder["full"])
result("the spoken part has no code or table", "```" not in coder["say"] and "|" not in coder["say"] and "`" not in coder["say"])
result("the code is a new file, not run", len(files) == 1, str(files))
if files:
    kept = files[0].read_text()
    path, file = brain.new_file(files[0].parent, files[0].name)
    file.close()
    result("a second file gets another name", path != files[0] and files[0].read_text() == kept, path.name)
everything = say("Read it all.")
result("read it all leaves out code", "```" not in everything and "There is code on your screen" in everything)

say("Ask Qwen to write a very long story about the history of computers.")
wait_until_writing()
os.kill(models.model_pids()[QWEN], signal.SIGKILL)
result("a killed worker is said out loud", "stopped in the middle" in news(30)["say"])

say("Ask Qwen to write a very long story about the sea.")
wait_until_writing()
result("cancel that", say("Cancel that.").startswith("Cancelled") and b.desk.open() == 0)

room, workers.ROOM_TO_WRITE = workers.ROOM_TO_WRITE, 30
say("Ask Qwen to explain TCP in detail.")
cut = news(60)
result("a cut-off answer is not read out", cut["say"].removeprefix("Sir, ") == "Qwen's answer was cut off. Shall I ask again?")
workers.ROOM_TO_WRITE = room
result("yes asks again", moment(say("Yes please.")) and "Qwen says" in news(60)["say"])

patience, workers.PATIENCE = workers.PATIENCE, 1
say("Ask Qwen to explain how a compiler works.")
result("no answer in time is said out loud", "no answer after" in news(30)["say"])
workers.PATIENCE = patience
spare, workers.SPARE_MIB = workers.SPARE_MIB, 99999
say("Ask Gemma what a tensor is.")
result("too little GPU memory is said out loud", "not enough GPU memory" in news(30)["say"])
workers.SPARE_MIB = spare

say("Ask Qwen and Gemma if tabs are better than spaces in Python.")
both = news(120)["say"]
result("two models, both answers", "Qwen says:" in both and "Gemma says:" in both)
result("disagreement is noticed", workers.agree("Tabs or spaces?", "Use tabs.", "Use spaces, never tabs.") is False
       and workers.agree("Capital of France?", "It is Paris.", "Paris.") is True)
result("a helper that is off", say("Ask the PDF tutor if this is real.") == "That helper comes later.")

say("Ask Qwen to write a very long story about space.")
old, b = b, new_brain()                               # like jarvis stop, then jarvis start
while not old.desk.call:
    time.sleep(0.05)
old.desk.call.cancel()                                # a real stop ends this by itself
result("a question that was open at the stop is not forgotten", "switched off before Qwen answered" in b.news().get("say", ""))
result("the wish is still there", "don't say sir so often" in b.rules().lower())
say("What did I ask you before?")
answers = [say(q) for q in ("What is the capital of Spain?", "How many legs does a spider have?", "What is TCP?", "Is Python typed?",
                            "What is seven times eight?", "Who wrote Hamlet?")]
result("sir at most once in five", sum("sir" in a.lower().split() or " sir" in a.lower() for a in answers) <= 1)

# the rest uses pretend answers, because real models can't be made to do this on demand
real_ask, real_send = workers.Call.ask, workers.Call.send
workers.Call.ask = lambda self, worker, messages: (
    {"full": "Use tabs.", "spoken": "Use tabs, never spaces."} if worker.key == "qwen" else
    {"full": "Use spaces.", "spoken": "Use spaces, never tabs."})
result("a quoted word is read, code is not", workers.says(b.workers["qwen"], {"full": "", "spoken": "Use `tabs`."}) == "Qwen says: Use tabs."
       and "code in it" in workers.says(b.workers["qwen"], {"full": "", "spoken": "Type `ls -l`."}))
b.desk.jobs.clear()
b.desk.ask([b.workers["qwen"], b.workers["gemma"]], "Tabs or spaces?")
result("two models that disagree", news(20)["say"].removeprefix("Sir, ").capitalize() == "These two don't agree. qwen says: use tabs, never spaces. gemma says: use spaces, never tabs.")
b.desk.ask([b.workers["qwen"]], "First?")
while b.desk.working():
    time.sleep(0.05)
workers.Call.ask = real_ask
def broken(self, method, path, body=None, timeout=None):
    raise OSError("pretend")
workers.Call.send = broken
b.desk.ask([b.workers["qwen"]], "Second?")
while b.desk.working():
    time.sleep(0.05)
result("a model that doesn't load is said out loud, and first", "Qwen did not load." in news(5)["say"] and "Qwen says" in news(5)["say"])
workers.Call.send = real_send
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
