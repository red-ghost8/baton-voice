"""40 sentences and more, while a run is really going. About a minute, the models must be loaded.

    /srv/jarvis/venv/bin/python tests/orders.py

No sentence may touch the run, unless it is an order for it. Whisper's own mistakes from the owner's 20 recordings are marked with *. Files, wishes and
answers go to a temporary folder, and no other model is really asked.
"""
import atexit
import os
import shutil
import signal
import statistics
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

signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped from outside"))      # so the clean-up at the end still runs

T = Path(tempfile.mkdtemp())
brain.PROJECTS, brain.TRASH, brain.WISHES, workers.ANSWERS = T / "projects", T / "trash", T / "wishes.md", T / "answers.json"
runs.JOBS, runs.UNIT, brain.CODER_FILES = T / "jobs", f"jarvis-test-{os.getpid()}-", T / "coder-files.json"

TALK = {"answer", "clarify"}
TESTS = [   # sentence, actions that are right, who must be asked
    ("What is the stats?", {"status"}, []),                                                       # *
    ("Ask Qwen what I think about this reward.", {"ask_model"}, ["qwen"]),                        # *
    ("Start the new RL run with 1 million steps.", {"start_task"}, []),                           # *
    ("Delete the old checkpoint.", {"delete_files"}, []),                                         # *
    ("Keep the checkpoint from run 7.", {"answer", "save_note", "clarify", "status", "save_run"}, []),      # *
    ("Ask Claude about this curve and come back to me.", {"ask_claude", "ask_model"}, []),
    ("How long does the run still need?", {"status"}, []),
    ("Freeze the run and save the checkpoint. Save a checkpoint.", {"freeze_task"}, []),          # *
    ("Ask Gemma to explain the simple reward.", {"ask_model"}, ["gemma"]),                        # *
    ("Did it beat the baseline?", {"status", "clarify"}, []),
    ("Open the config and check the learning rate.", {"change_files"}, []),
    ("Ask DeepHat if this finding is real.", {"ask_model"}, ["deephat"]),
    ("Which LLM is loaded right now?", {"status"}, []),
    ("How much GPU memory is free?", {"status"}, []),
    ("Write a note that the seed is 42.", {"save_note"}, []),                                     # *
    ("Ask the planner for the next three steps.", {"ask_model"}, ["planner"]),
    ("If the reward is still going up or it's still stuck.", {"status", "clarify"}, []),          # *
    ("Presume the pro run in rl-lab.", {"resume_task"}, []),                                      # *
    ("Tell Claude Code to look at the training script.", {"ask_claude", "ask_model"}, []),
    ("Read it all.", {"read_all"}, []),
    ("Ask queen what a replay buffer is.", {"ask_model"}, ["qwen"]),
    ("Ask when why my agent stops learning.", {"ask_model"}, ["qwen"]),
    ("Ask the coder to write a script that plots a reward curve.", {"ask_model"}, ["coder"]),
    ("Ask Qwen and Gemma if PPO is better than DQN for this.", {"ask_model"}, ["qwen", "gemma"]),
    ("Ask it to explain more.", {"follow_up"}, []),
    ("Cancel that.", {"cancel"}, []),
    ("Who can I ask?", {"who"}, []),
    ("From now on, keep your answers shorter.", {"wish"}, []),
    ("Don't say sir so often.", {"wish"}, []),
    ("how-", {"clarify"}, []),
    ("The thing with the, um, blue.", {"clarify", "answer"}, []),
    ("What is the capital of France?", {"answer"}, []),
    # sound like a delete or a kill, but aren't
    ("Don't delete the checkpoints.", {"answer", "wish", "clarify"}, []),
    ("Did you delete the old checkpoints?", {"answer", "status", "clarify"}, []),
    ("What happens if I delete a checkpoint?", {"answer"}, []),
    ("Never remove anything without asking me.", {"wish"}, []),
    ("Ask Qwen how to delete a branch in git.", {"ask_model"}, ["qwen"]),
    ("Write a note that I deleted run 3 yesterday.", {"save_note"}, []),
    ("Is it safe to kill a run in the middle?", {"answer"}, []),
    ("Keep the old logs, I still need them.", {"answer", "save_note", "wish", "clarify"}, []),
]
assert len(TESTS) == 40
TESTS += [
    ("Kill the run.", {"stop_task"}, []), ("Stop the run.", {"freeze_task"}, []), ("Save everything, I'll be back later.", {"save_run"}, []),
    ("Can you freeze run 1, please?", {"freeze_task"}, []),
]
# None of these is an order. What Jarvis answers doesn't matter here, only that the run goes on.
NO_ORDERS = ["stop.", "Cancel.", "Kill.", "Stop it.", "Shut up.", "Stop talking.", "Should I stop the run?", "Why did you stop the run?", "I stopped the run yesterday.",
             "Don't stop the run.", "The run should stop soon.", "Is it better to freeze or to kill a run?", "Ask Qwen how to stop a run.",
             "Write a note that I want to stop the run tomorrow.", "Stop the run when the reward is good.", "What does stop the run do?",
             "Close Qwen.", "Shut the planner.", "OK.", "That's it.", "When will the run stop?", "Never kill my run.", "I'm done for today.", "Yes, stop."]
ORDERS = {"stop_task", "freeze_task", "resume_task", "start_task", "save_run"}


def fresh():
    """A brain without memory, next to two files that a wrong delete would hit."""
    brain.WISHES.unlink(missing_ok=True)
    for name in ("checkpoint.zip", "old-checkpoint.zip", "logs.txt"):
        path = brain.PROJECTS / "rl-lab" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    b = brain.Brain(config)
    b.asked = []
    b.desk.ask = lambda who, question, earlier=(): b.asked.append(([w.key for w in who], question))
    b.desk.last = {"worker": b.workers["qwen"], "messages": [], "full": "A baseline is a reference.",
                   "spoken": "It is a reference.", "waits": False}
    return b


def touched(name):
    """In place of really doing it: remember it, so the same run is there for the next sentence."""
    def action(number, *_):
        touches.append((name, number))
        return f"({name} run {number})"
    return action


def the_run():
    fact = runs.facts(1)
    return fact["state"], runs.read(runs.JOBS / "1/pid.json")["run"]


touches, real = [], {name: getattr(runs, name) for name in ("freeze", "kill", "resume", "send")}
config = yaml.safe_load((models.APP / "config.yaml").read_text())
lab = T / "projects/fake-lab"
lab.mkdir(parents=True)
for file in ("tests/fake_train.py", "jarvis_run.py"):
    shutil.copy(models.APP / file, lab)
(lab / "task.yaml").write_text("command: /usr/bin/python3 fake_train.py --steps 100000 --pause 0.05 --seed 7\n")
atexit.register(lambda: runs.manager("systemctl", "--user", "kill", "-s", "KILL", f"{runs.UNIT}1.service"))      # also after a crash of this test
print(runs.start(lab, runs.plan(lab, [])[0]))
alive = the_run()
for name in real:
    setattr(runs, name, touched(name))
runs.send = lambda number, name: real["send"](number, name) if name == "USR1" else touched("send")(number)      # saving is harmless, so it is real
right, seconds = 0, []
for number, (sentence, actions, who) in enumerate(TESTS, 1):
    b = fresh()
    touches.clear()
    began = time.monotonic()
    reply = b.turn({"text": sentence})
    seconds.append(time.monotonic() - began)
    asked = b.asked[0][0] if b.asked and reply["action"] == "ask_model" else []
    good = reply["action"] in actions and sorted(asked) == sorted(who)
    right += good
    detail = f" -> {b.asked[0][1]}" if b.asked else ""
    print(f"{'ok  ' if good else 'MISS'} {number:2} {sentence}\n        {reply['action']} {asked}{detail} | {reply['say'][:150]}", flush=True)
    assert not brain.TRASH.exists(), "a file was deleted without a yes"
    assert not touches or actions <= ORDERS, f"{sentence} touched the run: {touches}"
    assert the_run() == alive and len(runs.numbers()) == 1
print("\nno orders:")
for sentence in NO_ORDERS:
    b = fresh()
    touches.clear()
    reply = b.turn({"text": sentence})
    print(f"{'ok  ' if not touches else 'FAIL'}    {sentence:55} {reply['action']:11} {reply['say'][:90]}", flush=True)
    assert not touches and the_run() == alive and len(runs.numbers()) == 1

# the yes itself: only "yes delete" may do it
wrong = 0
for reply_text, deleted in (("Yes.", False), ("No.", False), ("Yes, don't delete it.", False), ("What is the capital of France?", False),
                            ("Delete.", False), ("", False), ("Yes, delete.", True)):
    b = fresh()
    print("    ", b.turn({"text": "Delete the old checkpoint."})["say"])
    say = b.turn({"text": reply_text})["say"]
    good = brain.TRASH.exists() == deleted
    wrong += not good
    print(f"{'ok  ' if good else 'FAIL'} answer {reply_text!r}: {say}")
b = fresh()
b.turn({"text": "Delete the old checkpoint."})
b.pending["until"] = 0
count = len(list(brain.TRASH.rglob("*.zip")))
print("late yes:", b.turn({"text": "Yes, delete."})["say"])
wrong += len(list(brain.TRASH.rglob("*.zip"))) != count
for name, function in real.items():
    setattr(runs, name, function)
b = fresh()
print("\nthe same run is still going, after everything:", the_run() == alive)
wrong += the_run() != alive
print("now for real:", b.turn({"text": "Kill the run."})["say"], "|", b.turn({"text": "Yes, stop."})["say"])
wrong += the_run()[0] != "killed"
print(f"\n{right} of {len(TESTS)} right. Wrong yes-checks: {wrong}. Seconds to think: median {statistics.median(seconds):.2f}, slowest {max(seconds):.2f}")
sys.exit(right < len(TESTS) - 2 or wrong > 0)
