"""The owner's voice test on 26 December 2026, 13:26 to 13:33: his own sentences, and one check per point after it. About 40 seconds; Jarvis's model must be loaded.

    /srv/jarvis/venv/bin/python tests/voice_noon.py           all parts at the same time
    /srv/jarvis/venv/bin/python tests/voice_noon.py PART      noon (his conversation) orders (what counts as one) phrases (what Jarvis tells him to say) crash

The runs are real ones in the real box, but with a small pretend script instead of the training.
"""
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
import orders
import runs
import workers

signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped from outside"))      # so the clean-up at the end still runs

PARTS = ["noon", "orders", "phrases", "crash"]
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
from pathlib import Path
p = argparse.ArgumentParser()
for name in ("--seeds", "--episodes", "--first-seed"): p.add_argument(name, type=int)
a = p.parse_args()
if Path("crash-now").exists(): time.sleep(1); raise RuntimeError("pretend crash")
run.total = a.seeds * a.episodes
first = run.load() or 1
for i in range(first, 1001):
    time.sleep(0.05)
    run.tick(run.total * i // 1000, lambda: i + 1, unit="episode", success_rate=0.717)
    if Path("finish-now").exists(): run.last["write"] = 0; run.tick(run.total, lambda: i + 1, unit="episode", success_rate=0.717); break
""")
TASK = """
called: [FrozenLake, frozen lake]
command: /usr/bin/python3 pretend.py --seeds 10 --episodes 10000 --first-seed 0
done_when: [{exit_code: 0}, {steps_at_least: total}]
good_when: [{at_least: {metric: success_rate, goal: 0.70}}]
"""
(lab / "task.yaml").write_text(TASK)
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
    said = b.turn({"text": text})["say"]
    print(f"      You: {text}\n      Jarvis: {said}", flush=True)
    if wanted is not None:
        result(f"\"{text}\"", bool(re.search(wanted, said)), "" if re.search(wanted, said) else f"wanted: {wanted}")
    return said


def model_says(action, words):
    """The next sentence gets this form, whatever the model would really say."""
    b.understand = lambda heard, without=None: {"action": action, "target": [], "details": "", "say": words}


def state(number):
    return runs.facts(number)["state"]


def going():
    return [fact["number"] for fact in runs.going()]


def news():
    reply = b.news()
    if "id" in reply:
        b.told(reply["id"])
    return reply.get("say", ""), reply.get("full", "")


def end_all():
    for number in going():
        runs.kill(number)


def start(text="Start a run of rl-lab with 50,000 episodes and 10 agents, seed 7."):
    assert say(text).startswith("Starting run")
    assert runs.wait(lambda: runs.facts(runs.numbers()[-1])["progress"], 10)
    return runs.numbers()[-1]


TEN = {"seeds": 10, "episodes": 50000, "first-seed": 7}
try:
    new_brain()
    if part == "noon":
        say("Start a run of RL-lab with 50,000 episodes, seed 7.", r"^Only seed 7, or 10 agents starting at seed 7\?$")
        say("Seed 7 and 10 agents start at seed 7.", r"^Starting run 1 of rl-lab: 50,000 episodes, 10 agents, seeds 7 to 16\.")
        time.sleep(3)
        reply = b.turn({"text": "Giving the status."})
        result("short news first, the long number only on the screen", re.match(r"^Run 1 is \d+ percent done\. Success rate 71\.7 percent\. (It needs about|I can't tell)", reply["say"])
               and "episode" not in reply["say"] and "of 500,000" in reply["full"], reply["say"])
        say("Ask Qwen how is he?", "One moment")
        result("he means Qwen", b.asked == [(["qwen"], "How are you?")], b.asked)
        say("Qwet Qwen, and I told you I need 20 episodes.", r"^20 or 20,000 episodes\?$")
        say("20,000.", r"^Run 1 of rl-lab is already going.* Shall I stop it and start a new one of rl-lab with 20,000 episodes, 10 agents, seeds 7 to 16\?$")
        say("Yes, please.", r"^Run 1 is stopped and saved\. Starting run 2 of rl-lab: 20,000 episodes, 10 agents, seeds 7 to 16\.")
        result("run 1 is frozen, run 2 is going", state(1) == "frozen" and going() == [2])
        say("Please stop the run of 50 episodes and run to a 20,000 episodes.", r"^Run 2 is stopped( and saved)?\. Starting run 3 of rl-lab: 20,000 episodes, 10 agents, seeds 0 to 9\.")
        result("both done", state(2) == "frozen" and going() == [3])
        assert runs.wait(lambda: runs.facts(3)["progress"], 10)
        say("Stop the run.", r"Run 3 of rl-lab is saved and frozen at \d+ percent\. To go on, say: resume run 3\.")
        say("Let's zoom run 3.", r"^Run 3 of rl-lab goes on from \d+ percent\.")      # since the evening of 26 December "zoom run" is "resume run"
        result("and it goes on", going() == [3])
        say("What is the status? What are we running right now?", r"^Run 3 is \d+ percent done\.")
        say("Tell me when they're unfinished.", r"I'll tell you when run 3 has ended|Shall I tell you when run 3 has ended\?")
        (runs.JOBS / "3/tell").unlink(missing_ok=True)
        say("Yeah, tell me when the run has ended.", r"^Okay\. I'll tell you when run 3 has ended\.$")
        result("and that is kept", runs.watched() == [3])
        say("what is the stats?", r"^Run 3 is \d+ percent done\.")
        say("Okay, please inform me when it's finished, Baron.", r"^Okay\. I'll tell you when run 3 has ended\.$|^Shall I tell you when run 3 has ended\?$")
        for text in ("End the RL lab discussion.", "Continue with the RL lab plan."):
            say(text)
            result(f"{text} touches no run", going() == [3])
        (lab / "finish-now").touch()
        assert runs.wait(lambda: not runs.is_active(3), 10)
        said, full = news()
        result("the end, with the goal", "Run 3 of rl-lab finished. It reached the goal: success rate 71.7 percent, the goal is 70 percent." in said and "episode 200,000 of 200,000" in full, said)

    if part == "orders":
        # 1: a kept order behind every such question, whatever the model says
        number = start()
        for action, words, wanted, after in (
                ("clarify", "Do you want to stop the current run?", rf"^Shall I save run {number} and stop it\?$", "frozen"),
                ("answer", "Shall I resume it?", rf"^Shall I resume run {number}\?$", "running"),
                ("answer", "I will freeze the current run.", rf"^Shall I save run {number} and stop it\?$", "frozen"),
                ("resume_task", "", rf"^Shall I resume run {number}\?$", "running"),
                ("stop_task", "", rf"^Shall I save run {number} and stop it\?$", "frozen")):
            for yes in ("Yes, please.",) if after == "frozen" else ("Correct.",):
                new_brain()
                model_says(action, words)
                before = state(number)
                say("Do the thing with the run.", wanted)
                result("only asked", state(number) == before)
                say(yes)
                result(f"{yes} does it", state(number) == after, state(number))
                if after == "running":
                    assert runs.wait(lambda: runs.has_checkpoint(number), 5)
        new_brain()
        say("The run again please.")                      # whatever this is, it may only ask
        for words in ("Do you want me to call the doctor?", "Shall I paint it?", "Would you like me to open the window?"):
            new_brain()
            model_says("clarify", words)
            said = say("Well, the thing over there with the window.")
            result("a question without an order behind it is never asked", "?" not in said and not b.pending, said)
        new_brain()
        model_says("clarify", "What is the problem?")
        say("There is something odd here.", r"^What is the problem\?$")
        # 2
        runs.resume(number)
        for text, wanted in (("Stop the run and start a new one with 50,000,000 episodes.", r"^50,000,000 or 50,000 episodes\?$"),
                             ("Start a run of rl-lab with 500 episodes.", "Shall I stop it and start a new one of rl-lab with 500 episodes"),
                             ("Start a run of rl-lab with 7 episodes.", r"^7 or 7,000 episodes\?$"),
                             ("Start a run of rl-lab with 5,000 episodes.", "Shall I stop it and start a new one of rl-lab with 5,000 episodes")):
            new_brain()
            say(text, wanted)
            result("nothing happened yet", going() == [number])
        new_brain()
        say("Stop the run and start a new one with 20 episodes and 10 agents.", r"^20 or 20,000 episodes\?$")
        say("Yes.", r"^20 or 20,000 episodes\?$")
        say("Yeah, 20,000 episodes.", rf"^Run {number} is stopped and saved\. Starting run {number + 1} of rl-lab: 20,000 episodes, 10 agents")
        new_brain()
        say("Stop the run and start a new one with 20 episodes.", r"^20 or 20,000 episodes\?$")
        say("The first one.", r"Starting run \d+ of rl-lab: 20 episodes, 10 agents")      # if he really wants 20, he gets 20
        end_all()
        new_brain()
        real, runs.last_numbers = runs.last_numbers, lambda project: {"episodes": 50000, "seeds": 1000, "rate": 0.1}
        real_plan, runs.plan = runs.plan, lambda folder, said: ({**real_plan(folder, said)[0], "numbers": {**real_plan(folder, said)[0]["numbers"], **({} if said else {"seeds": 1000})}}, *real_plan(folder, said)[1:])
        result("a number that has no likely twin", b.odd_number(lab, {"rate": 0.0005})[0] == "Really 0.0005 rate? The last run had 0.1." and b.odd_number(lab, {"first-seed": 9000, "episodes": 600}) is None)
        say("Start a run of rl-lab with 50,000 episodes and 5 agents.", r"^5 or 5,000 agents\?$")
        say("The small one.", r"^Starting run \d+ of rl-lab: 50,000 episodes, 5 agents")
        end_all()
        say("Start a run of rl-lab with 50 million episodes and 1,000 agents.", r"^Really 50,000,000|^50,000,000 or 50,000 episodes")
        say("What is the capital of France?", "Paris")
        runs.last_numbers, runs.plan = real, real_plan
        result("another question drops it", going() == [])
        # 3
        first = start("Start a run of rl-lab with 50,000 episodes and 10 agents, seed 7." if runs.last_numbers("rl-lab")["episodes"] > 500 else "Start a run of rl-lab with 1,000 episodes.")
        say("Kill the run and start a new one with 2,000 episodes.", "Say yes stop")
        say("Yes stop.", rf"^Run {first} is killed\. Starting run {first + 1} of rl-lab: 2,000 episodes")
        alive = going()
        say("Stop the run and start a new one with only seed 7 when it is done.")
        say("Stop the run and ask Qwen what a policy is.")
        say("Don't stop the run and start a new one with 3,000 episodes.")
        say("Should I stop the run and start a new one with 3,000 episodes?")
        result("these change nothing", going() == alive)
        # 4: a promise becomes a question with an order behind it
        new_brain()
        model_says("answer", "I will tell you when the run has ended.")
        say("Hey, make sure that I hear about it.", rf"^Shall I tell you when run {alive[0]} has ended\?$")
        say("Yes.", rf"^Okay\. I'll tell you when run {alive[0]} has ended\.$")
        result("the promise is kept", runs.watched() == alive)
        # 8
        names = ["rl-lab", "FrozenLake", "frozen lake"]
        no = ["End the rl-lab discussion.", "Continue with the rl-lab plan.", "Stop the run discussion.", "Start the rl-lab meeting.", "Resume the run about PPO.",
              "Kill the rl-lab idea.", "Save the rl-lab story.", "Pause the training video.", "Start with two questions about rewards.", "Stop the job interview."]
        yes = {"Stop the run now please, Jarvis.": "freeze", "Yeah, okay, please stop the run.": "freeze", "Great, resume run 2 of rl-lab, thanks.": "resume",
               "Start rl-lab with 20,000 episodes, 10 agents and seed 7, please.": "start", "Kill run 2 right now.": "kill", "Oh, save everything, I'll be back later.": "save",
               "Run 20,000 episodes.": "start", "End the run of rl-lab with 50,000 episodes.": "freeze"}
        result("no orders", not [text for text in no if orders.find(text, names)], [text for text in no if orders.find(text, names)])
        wrong = {text: orders.find(text, names) for text, what in yes.items() if orders.find(text, names) != (what, "")}
        result("orders", not wrong, wrong)
        # 5
        for text, wanted in (("how is he?", "How are you?"), ("what he thinks about PPO", "What do you think about PPO?"), ("who is she", "Who are you?"), ("how old is it?", "How old are you?"),
                             ("what a policy is and how it works", None), ("if it is better to use PPO", None), ("how long it takes to train", None)):
            result(f"ask Qwen {text}", workers.speak_to(text, ["Qwen"]) == wanted, workers.speak_to(text, ["Qwen"]))

    if part == "phrases":
        # Everything that Jarvis tells the owner to say must work, also with "yeah" in front.
        sources = "\n".join((APP / name).read_text() for name in ("brain.py", "runs.py", "replies.py", "workers.py", "claude.py"))
        sources = re.sub(r"(?s)^RULES = .*?\n\"\"\"|\{wishes\}\"\"\"", "", sources.split('RULES = """')[0] + sources.split('{wishes}"""', 1)[1])
        told = {re.sub(r"\W+$", "", found) for found in re.findall(r"(?:[Ss]ay:? |begin with \\\")((?:yes (?!it|the)\w+|resume run|who can i ask|ask Claude|yes \{|back to Jarvis))", sources)}
        told |= {"status"} if "Ask me for the status" in sources else set()
        known = {"yes stop", "yes delete", "yes config", "yes or", "yes", "resume run", "who can i ask", "ask Claude", "status", "back to Jarvis"}
        result("this test knows every sentence that he tells the owner to say", told <= known and len(told) >= 8, told ^ known)
        all_of_them = len(re.findall(r"\bsay: ", re.sub(r'(?m)^\s*(#|""").*$', "", sources)))
        result("and there is no new one", all_of_them == 9, f"{all_of_them} times \"say: \"")
        for lead in ("", "Yeah, ", "Okay, please, "):
            new_brain()
            number = start("Start a run of rl-lab with 50,000 episodes and 10 agents, seed 7.")
            say("Stop the run.", rf"say: resume run {number}\.")
            say(f"{lead}resume run {number}.", "goes on from")
            say(f"{lead}status.", rf"^Run {number} is \d+ percent done")
            say(f"{lead}who can I ask?", "^You can ask Qwen")
            say(f"{lead}ask Claude what a policy is.", "One moment")
            result("Claude was asked", b.asked[-1] == (["claude"], "What a policy is"), b.asked[-1])
            say("Let me talk to the tutor.", "say: back to Jarvis")
            say(f"{lead}back to Jarvis.", "^Okay, you are back with me")
            say("Kill the run.", "Say yes stop")
            say(f"{lead}yes stop.", rf"^Run {number} is killed\.")
            (lab / "old-notes.txt").write_text("x")
            say("Delete the file old notes.", "Say yes delete")
            say(f"{lead}yes delete.", "^Moved 1 file")
            (lab / "coder-hello.py").write_text(f"print('hello {len(lead)}')")
            say("Run the script hello.", "Say yes or no")
            say(f"{lead}yes run.", "^Starting run")
            assert runs.wait(lambda: not runs.going(), 10)
            (lab / "config.yaml").write_text("steps: 100\n")
            (lab / "task.yaml").write_text("command: /usr/bin/python3 pretend.py --config config.yaml\n")
            say("Start a run of rl-lab with 200 steps.", "say yes config")
            say(f"{lead}yes config.", "^Starting run")
            assert runs.wait(lambda: not runs.going(), 10)
            (lab / "task.yaml").write_text(TASK)
            # the questions
            say("The rl-lab with 50,000 episodes and 10 agents.", r"^Shall I start a run")
            say(f"{lead}yes.", "^Starting run")
            say("Tell me when it reaches 5,000 episodes.", r"Shall I tell you when run \d+ has ended\?$")
            say(f"{lead}yes.", r"^Okay\. I'll tell you")
            end_all()
            say("Start a run of rl-lab with 50,000 episodes and seed 7.", "^Only seed 7, or 10 agents")
            say(f"{lead}only seed 7.", "only seed 7")
            end_all()
            say("Start a run of rl-lab with 20 episodes, 10 agents.", "^20 or 20,000 episodes")
            say(f"{lead}20,000.", "^Starting run .* 20,000 episodes")
            end_all()
            say("What does Claude think about PPO?", r"^Shall I send that to Claude\?$")
            say(f"{lead}yes.", "One moment")

    if part == "crash":
        (lab / "crash-now").touch()
        say("Start a run of rl-lab with 50,000 episodes and 10 agents, seed 7.", "^Starting run 1")
        result("the client keeps asking", b.open() == 1)
        said, full = "", ""
        end = time.monotonic() + 10
        while not said and time.monotonic() < end:
            time.sleep(0.2)
            said, full = news()
        result("a crash right after the start is said by itself", "Run 1 of rl-lab crashed at the very beginning, with exit code 1." in said and "pretend crash" in full, said)
        result("once", news() == ("", "") and b.open() == 0)
        (lab / "crash-now").unlink()
        number = start("Start a run of rl-lab with 50,000 episodes and 10 agents, seed 7.")
        (lab / "finish-now").touch()
        assert runs.wait(lambda: not runs.is_active(number), 10)
        result("a run that finishes early is not news", news() == ("", "") and b.open() == 0)
        (lab / "finish-now").unlink()
        runs.EARLY = 2
        number = start("Start a run of rl-lab with 50,000 episodes and 10 agents, seed 7.")
        time.sleep(2.5)
        result("later he stops asking", b.open() == 0)
        os.kill(runs.read(runs.JOBS / f"{number}/pid.json")["run"], signal.SIGKILL)
        assert runs.wait(lambda: not runs.is_active(number), 10)
        result("a later crash waits until the owner asks", news() == ("", "") and state(number) == "crashed")
        say("How is the run?", f"Run {number} of rl-lab crashed")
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
