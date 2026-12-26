"""The owner's voice test in the night of 26 December 2026: his own sentences, as Whisper wrote them. About 40 seconds; Jarvis's model must be loaded.

    /srv/jarvis/venv/bin/python tests/voice_night.py           both parts at the same time
    /srv/jarvis/venv/bin/python tests/voice_night.py PART      night (his conversation, in order) or points (one check per point)

The runs are real ones in the real box, but with a small pretend script instead of the training.
"""
import datetime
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

PARTS = ["night", "points"]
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
lab = T / "projects/rl-lab"
lab.mkdir(parents=True)
(lab / "jarvis_run.py").write_text((APP / "jarvis_run.py").read_text())
(lab / "pretend.py").write_text("""
import argparse, time, jarvis_run as run
p = argparse.ArgumentParser()
for name in ("--seeds", "--episodes", "--first-seed"): p.add_argument(name, type=int)
a = p.parse_args()
run.total = a.seeds * a.episodes
first = run.load() or 1
for i in range(first, 1001):
    time.sleep(0.05)
    run.tick(run.total * i // 1000, lambda: i + 1, unit="episode", success_rate=0.7)
    from pathlib import Path
    if Path("finish-now").exists(): run.last["write"] = 0; run.tick(run.total, lambda: i + 1, unit="episode", success_rate=0.7); break
""")
(lab / "task.yaml").write_text("""
called: [FrozenLake, frozen lake]
command: /usr/bin/python3 pretend.py --seeds 10 --episodes 10000 --first-seed 0
done_when: [{exit_code: 0}, {steps_at_least: total}]
good_when: [{better_than: {metric: success_rate, baseline: 0.0139}}]
""")
failures = []


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def new_brain():
    global b
    b = brain.Brain(config)
    b.asked = []
    b.desk.ask = lambda who, question, earlier=(): b.asked.append((who[0].key, question))


def say(text, wanted=None, forbidden=None):
    said = b.turn({"text": text})["say"]
    print(f"      You: {text}\n      Jarvis: {said}", flush=True)
    if wanted is not None:
        result(f"\"{text}\"", bool(re.search(wanted, said)) and not (forbidden and re.search(forbidden, said)), "" if re.search(wanted, said) else f"wanted: {wanted}")
    return said


def numbers(run):
    return runs.facts(run)["task"]["numbers"]


def going():
    return [fact["number"] for fact in runs.going()]


def finish(number):
    (lab / "finish-now").touch()
    assert runs.wait(lambda: not runs.is_active(number), 10)
    (lab / "finish-now").unlink()


def news():
    """What the client hears when it asks, once a second."""
    reply = b.news()
    if "id" in reply:
        b.told(reply["id"])
    return reply.get("say", "")


def end_all():
    for number in going():
        runs.kill(number)


ONE = {"seeds": 1, "episodes": 50000, "first-seed": 7}
TEN = {**ONE, "seeds": 10}
try:
    new_brain()
    if part == "night":
        say("Start a run of RL-lab with 50,000 episodes and the seed is 7.", r"^Only seed 7, or 10 agents starting at seed 7\?$")
        say("10 agents.", r"Starting run 1 of rl-lab: 50,000 episodes, 10 agents, seeds 7 to 16\.")
        say("I didn't tell you to the seed 10. Just start a run of RL-lab with 50000 ipseeds, seed 7. Hey Jarvis.",
            r"^Run 1 of rl-lab is already going: 50,000 episodes, 10 agents, seeds 7 to 16\. Shall I stop it and start a new one of rl-lab with 50,000 episodes, only seed 7\?$")
        result("nothing happened yet", going() == [1])
        say("Yeah, correct.", r"Run 1 is stopped and saved\. Starting run 2 of rl-lab: 50,000 episodes, only seed 7\.")
        result("the right one is going, the other is frozen", going() == [2] and numbers(2) == ONE and runs.facts(1)["state"] == "frozen")
        say("Correct Jarvis.", "", r"Start what|\?$")
        say("That's correct Jarvis.", "", r"Start what|\?$")
        say("Start the RL-lab run with 50,000 epsuits and seed 7.", "Only seed 7, or 10 agents")
        say("Only seven.", r"Run 2 of rl-lab is already going: 50,000 episodes, only seed 7\. That is what you asked for\.")
        say("Okay, then start 10,000 episodes and the seed is 7. Lock it at 7.", "Only seed 7, or 10 agents starting at seed 7")
        say("Just seed 7.", r"Run 2 of rl-lab is already going.*start a new one of rl-lab with 10,000 episodes, only seed 7\?")
        say("No.", "Okay, run 2 goes on")
        say("Claude, the RL-lab with 10,000 episodes and the seed is 7.", "Only seed 7, or 10 agents", "Claude")
        say("Start the RL lab with 10,000 episodes and the seed is 7.", "Only seed 7, or 10 agents")
        result("still only run 2", going() == [2] and runs.numbers() == [1, 2])
        say("What we're running exactly.", r"^Run 2 is \d+ percent done\. Success rate 70 percent\.")
        say("How long is still need?", r"^Run 2 is \d+ percent done\. Success rate 70 percent\.")
        say("Stop the run.", "Run 2 of rl-lab is saved and frozen")
        say("Resume the run to.", r"Run 2 of rl-lab goes on from \d+ percent")
        say("Run to finish here.", r"^Run 2 is \d+ percent done\. Success rate 70 percent\.")
        say("Give me a heads up after it's finished.", r"^Okay\. I'll tell you when run 2 has ended\.$")
        say("Please inform me when run 2 is finished.", r"^Okay\. I'll tell you when run 2 has ended\.$")
        result("the client keeps asking for news", b.open() == 1 and news() == "")
        finish(2)
        result("and he says it by himself", "Run 2 of rl-lab finished. It beat the baseline" in news())
        result("once", news() == "" and b.open() == 0)
        say("Why you didn't inform me after it finished?", r"^I did tell you\. I said: Run 2 of rl-lab finished")
        say("How long it's gonna take for run to finish? It's been 40 seconds.", "Run 2 of rl-lab finished")
        say("Ask Eqwen what the Q-table is.", "One moment")
        result("Qwen was asked", b.asked and b.asked[0][0] == "qwen")
        say("Why are you talking to Qwen?", "[Aa]sk")
        say("Okay, save everything, I will be back later.", "You can close me now")
        hour = datetime.datetime.now().hour
        say("Thank you, Jarvis. Bye.", "^Good night, sir\\.$" if hour >= 21 or hour < 5 else "^Goodbye, sir\\.$")

    if part == "points":
        # 1: the order stays, whatever yes he uses
        for yes in ("Yes.", "Correct.", "That's right.", "Exactly.", "Yes, do it."):
            new_brain()
            say("The RL-lab with 50,000 episodes and 10 agents.", r"Shall I start a run of rl-lab with 50,000 episodes, 10 agents, seeds 0 to 9\?")
            say(yes, "^Starting run")
            result("with his numbers", numbers(runs.numbers()[-1]) == {"seeds": 10, "episodes": 50000, "first-seed": 0})
            end_all()
        count = len(runs.numbers())
        for other in ("No.", "What is the capital of France?", "Yes but not now."):
            new_brain()
            b.half_order("the rl-lab with 50,000 episodes and 10 agents")
            say(other)
            result(f"{other} starts nothing", len(runs.numbers()) == count)
        new_brain()
        b.half_order("the rl-lab with 50,000 episodes and 10 agents")
        say("Okay.", "Is that a yes")
        b.turn({"text": "", "avg_logprob": -3})
        say("Yes.", "^Starting run")                     # also after an "I didn't catch that"
        end_all()
        b.half_order("the rl-lab with 50,000 episodes and 10 agents")
        say("No, 20,000 episodes.", "20,000 episodes, 10 agents")
        b.pending["until"] = 0
        say("Yes.", "too long ago")
        # 2: objections that are not a new order
        for text, wanted in (("I didn't say 10 seeds.", "already going: 50,000 episodes, 10 agents, seeds 7 to 16.*only seed 7"),
                             ("I said 20,000 episodes.", "already going: 50,000 episodes.*20,000 episodes, only seed 7|already going.*20,000 episodes"),
                             ("That's wrong.", "already going: .*Shall I stop it")):
            new_brain()
            say("Start a run of rl-lab with 50,000 episodes and 10 agents, seed 7.", "^Starting run")
            alive = going()
            say(text, wanted)
            result("asked first, touched nothing", going() == alive)
            end_all()
        new_brain()
        say("Start a run of rl-lab with 50,000 episodes and 10 agents, seed 7.", "^Starting run")
        say("I said hello to my neighbour.", "", "already going")
        end_all()
        # 3
        new_brain()
        say("Start a run of rl-lab with only seed 7.", "10,000 episodes, only seed 7")
        end_all()
        say("Start a run of rl-lab with seeds 7 to 16.", "10 agents, seeds 7 to 16")
        end_all()
        # 4
        new_brain()
        say("Start 10,000 episodes and the seed is 7.", "^Start what\\?$")
        say("RL lab.", "Only seed 7, or 10 agents")
        say("Only seed 7.", "Starting run .* of rl-lab: 10,000 episodes, only seed 7")
        # 5
        say("Tell me when run 99 is finished.", "I don't know that job")
        say("Tell me when it reaches 5,000 episodes.", "I can't do that yet", "Noted")
        say("Remind me at five to eat.", "I can't do that yet", "Noted")
        say("Tell me when the run is finished.", "I'll tell you when run")
        number = going()[0]
        new_brain()                                      # jarvis stop, jarvis start
        result("the promise survives a restart", b.open() == 1)
        runs.manager("systemctl", "--user", "kill", "-s", "KILL", f"{runs.UNIT}{number}.service")
        assert runs.wait(lambda: not runs.is_active(number), 10)
        result("a run that dies is told too", f"I don't know how run {number}" in news())
        say("Tell me when the run is finished.", "No run is going")
        for text, wanted in (("From now on, speak slower.", "didn't write it down"), ("From now on, start a run every night.", "didn't write it down"),
                             ("Don't say sir so often.", "^Noted"), ("From now on, keep your answers shorter.", "^Noted")):
            say(text, wanted)
        # 6
        def talk(*turns):
            new_brain()
            b.turns = [{"user": user, "assistant": '{"action": "wish", "say": "%s"}' % said} for user, said in turns]
        MISTAKE = r"^You did ask me, and I didn't do it\. That was my mistake\.$"
        night = [("How long is still need?", "Run 2 needs 2 minutes more."), ("Please inform me when run 2 is finished.", "Noted."),
                 ("How long it's gonna take for run to finish?", "Run 2 of rl-lab finished.")]
        talk(*night)
        say("Why you didn't inform me after it finished?", MISTAKE)
        talk(*night)
        say("You didn't tell me.", MISTAKE)
        talk(("Write a note that the seed is 7.", "Okay."), ("What is a policy?", "A rule for the next move."))
        say("Why didn't you write the note?", MISTAKE)
        talk(("What is a policy?", "A rule for the next move."), ("Good evening.", "Good evening."))
        say("Why didn't you start the run?", "I don't remember that you asked", "mistake")
        say("Why didn't you inform me after it finished?", "I don't remember that you asked", "mistake")
        # 7
        real = datetime.datetime
        for hour, wanted in ((21, "Good night, sir."), (4, "Good night, sir."), (5, "Goodbye, sir."), (20, "Goodbye, sir.")):
            class Clock(real):
                @classmethod
                def now(cls, *zone):
                    return real(2026, 12, 26, hour, 0)
            brain.datetime.datetime = Clock
            answers = [b.turn({"text": text})["say"] for text in ("Thank you, Jarvis. Bye.", "Good night, Jarvis.", "Bye.")]
            brain.datetime.datetime = real
            result(f"goodbye at {hour}:00", answers == [wanted] * 3, answers)
        import sys as _
        sys.path.insert(0, str(APP / "client"))
        import ears
        result("the same goodbyes as in ears.py", brain.GOODBYE.pattern == ears.GOODBYE.pattern)
        # 8
        new_brain()
        said = say("Start a run of rl-lab with 50,000 epsodes and 10 agents.", "I took epsodes as episodes")
        result("and it counts", "50,000 episodes" in said)
        say("How is the weather in the rl-lab with 12 workers?", "", "Shall I|Only seed")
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
