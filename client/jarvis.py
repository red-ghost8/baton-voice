"""The owner's side of Jarvis. Runs in the owner's own account.

    jarvis start          turn Jarvis on, then talk hands-free in this terminal
    jarvis talk           talk hands-free to a Jarvis that is already on
    jarvis listen on|off  wait for "Hey Jarvis" from login, or stop doing that
    jarvis stop | status
    jarvis log [N]        your last N turns with Jarvis (20 if you leave N out)
    jarvis last           the last full answer from a model
    jarvis voices         hear the 6 Kokoro voices say the same sentence
    jarvis voice NAME     choose a voice (jarvis voices lists the names)
    jarvis check          compare every model and speech file with its saved checksum
  For testing:
    jarvis keys           talk with key presses instead of hands-free
    jarvis type           the keyboard, no sound
    jarvis record         record the 20 test sentences
    jarvis compare        run them through Whisper, with and without "reward" in its word list

Two rules keep the jarvis user out of this account:
- what comes back over the socket is only text and numbers, never a command;
- nothing here writes to a path the jarvis user can change. jarvisd saves its own files.
"""
import fcntl
import hashlib
import json
import os
import re
import select
import socket
import subprocess
import sys
import termios
import threading
import time
import tty
import urllib.request
import wave

import numpy

import speech
from speech import HOME, RATE, SPEECH, VOICES

SETTINGS = HOME / "settings.json"
INFO = HOME / "info.json"            # the last settings jarvisd sent, for when it is off
RECORDINGS = HOME / "recordings"
LIMITS = {"end_silence": (0.3, 3), "session_silence": (5, 120), "wake_threshold": (0.3, 0.99)}
SOCKET = "/srv/jarvis/run/jarvis.sock"
SAMPLE = "Yes sir. The run needs about thirty minutes, and the reward is still going up. Freeze it, or let it run?"
SENTENCES = [
    "Hey Jarvis, what is the status?",
    "Ask Qwen what it thinks about this reward.",
    "Start the new RL run with one million steps.",
    "Delete the old checkpoints.",
    "Keep the checkpoint from run seven.",
    "Ask Claude about this curve and come back to me.",
    "How long does the run still need?",
    "Freeze the run and save a checkpoint.",
    "Ask Gemma to explain that in simpler words.",
    "Did it beat the baseline?",
    "Open the config and check the learning rate.",
    "Ask DeepHat if this finding is real.",
    "Which LLM is loaded right now?",
    "How much GPU memory is free?",
    "Write a note that the seed is forty two.",
    "Ask the planner for the next three steps.",
    "Is the reward still going up, or is it stuck?",
    "Resume the PPO run in rl-lab.",
    "Tell Claude Code to look at the training script.",
    "Read it all.",
]


# --- talking to jarvisd ---------------------------------------------------------

class JarvisOff(ConnectionError):
    """There is no socket, or nobody behind it."""


def ask(request, patience=130):
    """Send one request, get one reply. Raises OSError if Jarvis is off."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(patience)
        try:
            connection.connect(SOCKET)
        except (FileNotFoundError, ConnectionRefusedError):
            raise JarvisOff from None
        connection.sendall(json.dumps(request).encode() + b"\n")
        line = connection.makefile("rb").readline(1_000_000)
    try:
        reply = json.loads(line) if line else None
    except (ValueError, RecursionError):
        reply = None
    if not isinstance(reply, dict):
        raise ConnectionError("no answer that I understand, see /srv/jarvis/log/jarvisd.log")
    return {"say": "", **{key: clean(value) if isinstance(value, str) else value
                          for key, value in reply.items() if isinstance(value, (str, int, float))}}


def clean(text):
    """Remove control characters, so text can't play tricks with the terminal."""
    return "".join(c for c in text if c.isprintable() or c == "\n")


def jarvisd(command):
    """Run one command as the jarvis user. The sudo rule allows only this program. What it prints is cleaned first."""
    program = subprocess.Popen(["sudo", "-n", "-u", "jarvis", "/srv/jarvis/bin/jarvisd", command], cwd="/",
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def show():
        for line in program.stdout:
            print(clean(line.decode(errors="replace")), end="", flush=True)

    # in a thread, because something that jarvisd starts may keep the output open after jarvisd itself is done
    showing = threading.Thread(target=show, daemon=True)
    showing.start()
    code = program.wait()
    showing.join(1)
    return code


def ollama_holds():
    """Models that the owner's Ollama still has in memory. Jarvis can't ask: the firewall keeps his account away from Ollama."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2) as reply:
            return [clean(model["name"]) for model in json.load(reply)["models"]]
    except (OSError, ValueError, KeyError, TypeError):       # Ollama is off
        return []


class Jarvis:
    """What ears.py needs to know about the other side."""

    def __init__(self):
        self.voice_name = settings()["voice"]
        self.info = {"call_me": "sir", "vocabulary": "", "end_silence": 0.8,
                     "session_silence": 60, "wake_threshold": 0.5}
        self.open = 0                    # answers the owner is still waiting for
        if INFO.exists():
            self.info.update(json.loads(INFO.read_text()))
        self.is_on()

    def is_on(self):
        """True if jarvisd answers. Also picks up its settings."""
        try:
            info = self.ask({"hello": True})
        except (OSError, ValueError):
            return False
        for name, value in self.info.items():
            if type(info.get(name)) in ((str,) if isinstance(value, str) else (int, float)):
                low, high = LIMITS.get(name, (0, 0))
                if isinstance(value, str) or low <= info[name] <= high:
                    self.info[name] = info[name]
        text = json.dumps(self.info)
        if not INFO.exists() or INFO.read_text() != text:
            INFO.write_text(text)
        return True

    def start(self):
        return jarvisd("start") == 0 and self.is_on()

    def ask(self, request, patience=130):
        reply = ask(request, patience)
        if type(reply.get("open")) is int:
            self.open = reply["open"]
        return reply

    def news(self):
        """An answer that is ready to be spoken, or None. Tells jarvisd that it was."""
        try:
            reply = self.ask({"news": True}, patience=2)
            if type(reply.get("id")) is not int or not speech.can_be_spoken(reply.get("say")):
                return None
            self.ask({"told": reply["id"]}, patience=2)
            return reply
        except (OSError, ValueError):
            return None

    def log_timing(self, timing):
        try:
            ask({"timing": timing})
        except OSError:
            pass


# --- keys -------------------------------------------------------------------------

class Keys:
    """Read single key presses, without waiting for Enter."""

    def __enter__(self):
        self.before = termios.tcgetattr(sys.stdin)
        tty.setcbreak(sys.stdin)
        return self

    def __exit__(self, *_):
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, self.before)

    def pressed(self, wait=0):
        """The key that was pressed, or None. wait=None waits forever."""
        ready, _, _ = select.select([sys.stdin], [], [], wait)
        return os.read(sys.stdin.fileno(), 32).decode(errors="ignore") if ready else None


def record(keys):
    """Record from the microphone until a key is pressed."""
    import sounddevice
    blocks = []
    with sounddevice.InputStream(samplerate=RATE, channels=1, dtype="int16",
                                 callback=lambda data, *_: blocks.append(data.copy())):
        while keys.pressed(0.05) is None:
            pass
    return numpy.concatenate(blocks)[:, 0] if blocks else numpy.zeros(0, numpy.int16)


# --- commands -----------------------------------------------------------------------

def settings():
    chosen = {"voice": "bm_george"}
    if SETTINGS.exists():
        chosen.update(json.loads(SETTINGS.read_text()))
    return chosen


def listen(in_terminal, just_started=False):
    """Hands-free. In a terminal it shows the conversation; in the background it doesn't."""
    from ears import Ears
    lock = open(HOME / "listening.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("The listener is already on. Just say: Hey Jarvis")
        return

    def show(text, private=False):
        if in_terminal or not private:       # what the owner says never goes into the system log
            print(text, flush=True)

    if in_terminal:
        print("Loading speech. Ctrl+C leaves; Jarvis stays on until: jarvis stop")
    Ears(Jarvis(), show).run(awake=in_terminal, just_started=just_started)


def start():
    for name in ollama_holds():
        print(f"Ollama still holds {name} in memory. To make room for me: ollama stop {name}")
    if jarvisd("start") == 0:
        listen(in_terminal=True, just_started=True)


def typed(prompt, seconds=60):
    """One line from the keyboard, or "" if the owner doesn't answer in time."""
    print(prompt, end="", flush=True)
    ready, _, _ = select.select([sys.stdin], [], [], seconds)
    line = sys.stdin.readline() if ready else ""
    if not line.endswith("\n"):
        print()
    return line.strip().lower()


def stop():
    """If a run is going, the owner chooses first what happens with it. No answer means: let it run."""
    try:
        run = ask({"runs": True})
    except (OSError, ValueError):                # Jarvis is off, so nobody can freeze it. A run goes on by itself.
        run = {}
    if type(run.get("id")) is int:
        print(run["say"])
        choice = typed("freeze = save it and stop it, run = let it go on, kill = stop it without saving.\nYour choice [run]: ")
        if choice == "kill" and typed("Everything since its last checkpoint is lost. Type yes stop: ") != "yes stop":
            choice = "run"
        if choice in ("freeze", "kill"):
            try:
                print(ask({choice: run["id"]})["say"])
            except OSError as problem:
                print(f"I can't tell you if run {run['id']} was stopped: {problem}")
        else:
            print(f"Run {run['id']} goes on without me. I tell you how it ended when you start me again.")
    sys.exit(jarvisd("stop"))


def talk():
    if not Jarvis().is_on():
        sys.exit("Jarvis is off. Start it with: jarvis start")
    listen(in_terminal=True)


def listener(switch):
    """Switch the background listener on or off, now and at every login."""
    action = {"on": "enable", "off": "disable"}[switch]
    done = subprocess.run(["systemctl", "--user", action, "--now", "jarvis-listen.service"]).returncode
    print(f"Listener {switch}." if done == 0 else "That failed. See: systemctl --user status jarvis-listen")


def talk_with_keys():
    jarvis = Jarvis()
    if not jarvis.is_on():
        sys.exit("Jarvis is off. Start it with: jarvis start")
    print("Loading speech...", flush=True)
    whisper, voice = speech.load_whisper("small.en"), speech.Voice(jarvis.voice_name, jarvis.info["call_me"])
    print("Press a key to talk, and again when you are done. While Jarvis speaks, a key cuts it off. q leaves.")
    with Keys() as keys:
        cut_off = False
        while cut_off or keys.pressed(None) not in ("q", "\x04"):
            print("\nListening...", flush=True)
            reply = jarvis.ask(speech.transcribe(whisper, record(keys), jarvis.info["vocabulary"]))
            print(f"You:    {reply.get('heard', '')}\nJarvis: {reply['say']}", flush=True)
            player, cut_off = speech.Player(voice.rate, voice.pieces(reply["say"])), False
            while player.busy():
                if keys.pressed(0.05) is not None:
                    player.cut()
                    cut_off = True


def on_screen(news):
    return (news.get("full", "") + "\n\n" if news.get("full") else "") + f"Jarvis: {news['say']}"


def type_():
    jarvis = Jarvis()
    while True:
        try:
            while jarvis.is_on() and jarvis.open and (news := jarvis.news()):
                print(on_screen(news))
            text = input("You: ")
            print("Jarvis:", ask({"text": text})["say"])
        except EOFError:
            return print()


def voices():
    for name in speech.KOKORO:
        print(name, flush=True)
        voice = speech.Voice(name)
        speech.Player(voice.rate, voice.pieces(SAMPLE)).wait()
        time.sleep(0.5)
    print("Choose one with: jarvis voice NAME\nThe older Piper voices still work too:", ", ".join(speech.PIPER))


def choose_voice(name):
    speech.Voice(name, Jarvis().info["call_me"])         # also saves its fixed lines
    SETTINGS.write_text(json.dumps({**settings(), "voice": name}, indent=2))
    print("Voice:", name)
    subprocess.run(["systemctl", "--user", "try-restart", "jarvis-listen.service"])


def check():
    """Speech files here, language models on the jarvis side. Both read the drive itself, not RAM."""
    damaged = False
    for line in (HOME / "voice.sha256").read_text().splitlines():
        wanted, name = line.split()
        with subprocess.Popen(["dd", f"if={SPEECH / name}", "bs=16M", "iflag=direct", "status=none"],
                              stdout=subprocess.PIPE) as reading:
            found = hashlib.file_digest(reading.stdout, "sha256").hexdigest()
        damaged |= found != wanted
        print("OK:" if found == wanted else "DAMAGED:", name, flush=True)
    sys.exit(jarvisd("check") or damaged)


def record_sentences():
    RECORDINGS.mkdir(mode=0o700, parents=True, exist_ok=True)
    print("Press a key, read the sentence the way you normally talk, press a key again. q leaves.")
    with Keys() as keys:
        for number, sentence in enumerate(SENTENCES, 1):
            print(f"\n{number}/20  {sentence}", flush=True)
            if keys.pressed(None) == "q":
                return
            print("Recording...", flush=True)
            audio = record(keys)
            speech.write_wav(RECORDINGS / f"{number:02}.wav", audio.astype(numpy.float32) / 32768, RATE)
            print(f"Saved, {len(audio) / RATE:.1f} seconds")
    print("\nDone. Now run: jarvis compare")


def compare():
    """The owner's 20 recordings through Whisper. Only the text leaves this account; jarvisd saves it."""
    full = ask({"hello": True})["vocabulary"]
    without = re.sub(r"\breward,\s*", "", full)
    whisper, results = speech.load_whisper("small.en"), []
    for name, vocabulary in (("now", full), ("without reward", without)):
        print(f"\n--- word list: {name}")
        for number, sentence in enumerate(SENTENCES, 1):
            with wave.open(str(RECORDINGS / f"{number:02}.wav"), "rb") as file:
                audio = numpy.frombuffer(file.readframes(file.getnframes()), numpy.int16)
            began = time.time()
            heard = speech.transcribe(whisper, audio, vocabulary)
            seconds = round(time.time() - began, 2)
            results.append({"words": name, "said": sentence, "seconds": seconds, **heard})
            print(f"{seconds:4.1f}s  {heard['text']}", flush=True)
    print("\n" + ask({"save_voice_test": results})["say"])


def main():
    commands = {"start": start, "talk": talk, "voices": voices, "keys": talk_with_keys, "type": type_,
                "record": record_sentences, "compare": compare, "check": check,
                "stop": stop, "listener": lambda: listen(in_terminal=False)}      # what the login service runs
    commands["status"] = lambda: sys.exit(jarvisd("status"))
    match sys.argv[1:]:
        case ["listen", "on" | "off" as switch]:
            listener(switch)
        case ["voice", name] if name in VOICES:
            choose_voice(name)
        case ["log", number] if number.isdigit():
            print(ask({"log": int(number)})["say"])
        case ["log"]:
            print(ask({"log": 20})["say"])
        case ["last"]:
            print(ask({"last": True})["say"])
        case [name] if name in commands:
            commands[name]()
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    os.umask(0o077)                  # files made here are private to the owner
    HOME.mkdir(parents=True, exist_ok=True)
    try:
        main()
    except KeyboardInterrupt:
        print()
    except JarvisOff:
        sys.exit("Jarvis is off. Start it with: jarvis start")
    except ConnectionError as problem:
        sys.exit(f"Jarvis did not answer: {problem}. Is it on? jarvis start")
