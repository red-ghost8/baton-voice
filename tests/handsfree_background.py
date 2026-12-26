"""Hands-free test of the answers that come back by themselves, with the real Qwen. About 80 seconds.

    /srv/jarvis/venv/bin/python tests/handsfree_background.py [echo 0..1] [jarvis voice]
"""
from pretend_user import *

def answers():
    return [s for s in shown if "Qwen says" in s]

time.sleep(1)
card.say(sound("Hey Jarvis."))
result("it starts and greets him", until(lambda: "Listening." in shown, 30) and quiet())
turn("asks Qwen", sound("Ask Qwen what a replay buffer is."), expect="One moment")
quiet()
turn("he keeps talking meanwhile", sound("What is the capital of France?"), expect="Paris")
result("the answer comes by itself", until(lambda: answers(), 40))
result("nothing is open any more", quiet() and until(lambda: me.open == 0, 3))
turn("explain more", sound("Ask it to explain more."), expect="One moment")
quiet()
before = len(shown)
card.say(sound("That's all."))
result("he goes back to waiting for the name", until(lambda: any(s.startswith("Waiting") for s in shown[before:]), 10))
result("the answer comes there too", until(lambda: len(answers()) == 2, 40))
quiet()
turn("follow-up without the name", sound("What is the capital of Spain?"), expect="Madrid")
quiet()
card.say(sound("That's all."))
until(lambda: shown[-1].startswith("Waiting"), 10)

card.say(sound("Hey Jarvis."))
until(lambda: shown[-1].startswith("Listening"), 10)
quiet(); time.sleep(1); quiet()
before = len(shown)
card.say(sound("Okay."))
time.sleep(4)
result("\"okay\" gets no answer and he keeps listening", len(shown) > before and not any("Jarvis:" in s or "Waiting" in s for s in shown[before:]))
real, before = speech.transcribe, len(shown)
speech.transcribe = lambda *a: {"text": "how-"}           # a computer voice can't be cut off the way the owner is
card.say(sound("How do I"))         # longer than "How": right after a silent "okay" the client can miss a very short word
at = time.monotonic()
until(lambda: any("You:" in s for s in shown[before:]), 10)
result(f"waits longer after \"how-\" ({time.monotonic() - at:.1f}s)", 2.5 < time.monotonic() - at < 5 and "I only heard" in shown[-1])
speech.transcribe = real
quiet()
ask, me.ask = me.ask, lambda request, patience=130: {**ask(request, patience), "say": "..."} if "text" in request else ask(request, patience)
card.say(sound("What is the capital of Spain?"))
result("an empty answer ends the conversation", until(lambda: shown[-1].startswith("Waiting"), 10) and any("empty answer" in s for s in shown))
log, last = jarvis.ask({"log": 50})["say"], jarvis.ask({"last": True})["say"]
result("jarvis log shows both sides", "You:    What is the capital of France?" in log and "Qwen says" in log, )
result("jarvis last shows the full answer", last.startswith("Qwen, ") and "Question: " in last)
finish()
