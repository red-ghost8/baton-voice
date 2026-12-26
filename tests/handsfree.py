"""Hands-free test with a pretend sound card and a computer voice as the owner.

    /srv/jarvis/venv/bin/python tests/handsfree.py [echo 0..1] [jarvis voice]

The models must be loaded. It uses its own socket, so a running Jarvis is not disturbed.
It can't tell how well this works with the owner's voice, headset or room.
"""
from pretend_user import *

time.sleep(1)
card.say(sound("What a nice day. Did you see the game last night?"))
time.sleep(4)
result("other talk doesn't start it", not started.is_set())
card.say(sound("Hey Jarvis."))
result("\"Hey Jarvis\" starts it from off", until(started.is_set))
result("it greets him", until(lambda: "Listening." in shown, 20) and quiet())
turn("plain question", sound("What is the capital of France?"), expect="France")
quiet()
turn("goes on after a short pause", sound("What is the capital"), gap(0.45), sound("of Italy?"), expect="Italy")
quiet()
before = len(shown)
card.muted = True
card.say(sound("This must not be heard."))
time.sleep(4)
card.muted = False
result("a muted microphone gives no words", len(shown) == before)
card.say(numpy.random.default_rng(2).normal(0, 0.2, 1600).astype(numpy.float32))
time.sleep(3)
result("a short noise gives no words", len(shown) == before)
turn("long answer", sound("Tell me three facts about the moon."), expect="moon")
time.sleep(2.0)
card.say(sound("Stop."))
at = time.monotonic()
if until(lambda: "(cut off)" in shown, 6):
    result(f"\"Stop\" cuts it off, {time.monotonic() - at:.1f}s", True)
else:
    result("\"Stop\" cuts it off", False)
quiet()
turn("next question after stop", sound("Tell me three facts about the sun."), expect="sun")
time.sleep(1.5)
cuts = shown.count("(cut off)")
card.say(sound("Hey Jarvis."))
result("\"Hey Jarvis\" cuts it off", until(lambda: shown.count("(cut off)") > cuts, 6))
quiet(); time.sleep(1); quiet()
turn("still listening", sound("How many legs does a spider have?"), expect="spider")
quiet()
before = len(shown)
time.sleep(4)
result("it doesn't answer its own voice", len(shown) == before)
card.say(sound("That's all."))
result("\"that's all\" ends it", until(lambda: shown[-1].startswith("Waiting"), 8))
before = len(shown)
card.say(sound("What is the capital of Spain?"))
time.sleep(3.5)
result("then it only listens for its name", len(shown) == before)
card.say(sound("Hey Jarvis, what is the capital of Norway?"))
result("name and question in one breath", until(lambda: any("Norway" in s for s in shown), 10))
quiet()
me.info["session_silence"] = 2
result("silence ends the conversation", until(lambda: shown[-1].startswith("Waiting"), 8))
finish()
