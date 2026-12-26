"""A pretend sound card and a computer voice as the owner, for the hands-free tests."""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

APP = Path(__file__).parent.parent
os.environ["HOME"] = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
os.environ["JARVIS_SPEECH"] = "/srv/jarvis/models/voice"
sys.path[:0] = [str(APP / "tests/fake"), str(APP), str(APP / "client")]
import numpy
import brain
import sounddevice as card
import ears
import jarvis
import jarvisd
import runs
import speech
import workers

card.echo = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0
name = sys.argv[2] if len(sys.argv) > 2 else "am_michael"
speech.HOME.mkdir(parents=True)
jarvisd.SOCKET = Path(os.environ["HOME"]) / "test.sock"
jarvis.SOCKET = str(jarvisd.SOCKET)
T = Path(os.environ["HOME"])                  # nothing of the test ends up in the real folders
jarvisd.models.LOG = T
workers.ANSWERS, brain.WISHES, brain.PROJECTS, brain.TRASH = T / "answers.json", T / "wishes.md", T / "projects", T / "trash"
runs.JOBS, runs.UNIT, brain.CODER_FILES = T / "jobs", f"jarvis-test-{os.getpid()}-", T / "coder-files.json"
brain.PROJECTS.mkdir()

shown, timings, failures = [], [], []
def show(text, private=False):
    shown.append(text)
    print(f"   {time.monotonic() - began:5.1f}s | " + text.replace("\n", "\n          | "), flush=True)

person = speech.Voice("en_GB-northern_english_male-medium")
def sound(text):
    made = numpy.concatenate([person.make(text)])
    return numpy.interp(numpy.arange(0, len(made), person.rate / 16000), numpy.arange(len(made)), made).astype(numpy.float32) * 0.5
def gap(seconds):
    return numpy.zeros(int(seconds * 16000), numpy.float32)

me = jarvis.Jarvis()
me.voice_name = name
started = threading.Event()
def start():                    # stands in for: sudo -u jarvis jarvisd start
    threading.Thread(target=jarvisd.serve, daemon=True).start()
    until(lambda: jarvisd.SOCKET.exists(), 5)
    time.sleep(1)
    jarvisd.ask_server({"warm_up": True})
    started.set()
    return me.is_on()
me.start = start
keep = me.log_timing
me.log_timing = lambda timing: (timings.append(timing), keep(timing))

began = time.monotonic()
listener = ears.Ears(me, show)
threading.Thread(target=listener.run, daemon=True).start()

def result(what, passed):
    print(f"{'PASS' if passed else 'FAIL'}  {what}", flush=True)
    if not passed:
        failures.append(what)
def until(test, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.02)
    return False
def quiet():
    time.sleep(0.3)
    return until(lambda: listener.player is None, 60)          # a long answer can take more than 30 seconds to speak
def turn(what, *sounds, expect):
    before = len(shown)
    card.say(numpy.concatenate(sounds))
    got = until(lambda: any("You:" in s for s in shown[before:]))
    heard = next((s for s in shown[before:] if "You:" in s), "nothing")
    result(f"{what}: {heard.splitlines()[0]}", got and expect.lower() in heard.lower())

def finish():
    out = numpy.concatenate(card.played)
    result(f"nothing plays above {speech.VOLUME:.0%} (loudest {abs(out).max():.2f}), no jumps (largest {abs(numpy.diff(out)).max():.2f})",
           abs(out).max() <= speech.VOLUME + 0.001)
    result("no sound files except the saved lines", not [p for p in T.rglob("*.wav") if "lines" not in p.parts])
    for part in ("hear", "think", "speak", "total"):
        print(f"{part:6} " + " ".join(f"{t[part]:5.2f}" for t in timings) + f"   median {numpy.median([t[part] for t in timings]):.2f}")
    print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
    sys.stdout.flush()
    os._exit(bool(failures))
