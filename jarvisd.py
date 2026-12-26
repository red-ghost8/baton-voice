"""The part of Jarvis that runs as the jarvis user.

    jarvisd start | stop | status | check

It takes text from a socket and gives text back. What a sentence means and does is in brain.py,
asking other models in workers.py, and cleaning up what Jarvis says in replies.py.
"""
import contextlib
import datetime
import errno
import fcntl
import json
import os
import pwd
import signal
import socket
import struct
import subprocess
import sys
import time
import traceback
import urllib.error

import yaml

from brain import Brain
import models
import runs
from replies import clean

SOCKET = models.RUN / "jarvis.sock"
PID_FILE = models.RUN / "jarvisd.pid"
MAX_REQUEST = 64 * 1024

BRAIN = None                 # made by serve()


# --- one turn ----------------------------------------------------------------

class Log:
    """What he prints goes to log/jarvisd.log. A full drive must not end him."""
    def write(self, text):
        with contextlib.suppress(OSError):
            os.write(1, text.encode(errors="replace"))

    def flush(self):
        pass


def save_timing(timing):
    """One line per turn: seconds to hear, think and start speaking. No words."""
    numbers = {name: float(timing[name]) for name in ("hear", "think", "speak", "total")}
    line = {"time": datetime.datetime.now().isoformat(timespec="seconds"), **numbers}
    with open(models.LOG / "timings.jsonl", "a") as file:
        file.write(json.dumps(line) + "\n")
    return {}


def save_event(**event):
    """One line in log/events.jsonl. Only code writes here."""
    line = {"time": datetime.datetime.now().isoformat(timespec="seconds"), **event}
    with open(models.LOG / "events.jsonl", "a") as file:
        file.write(json.dumps(line, ensure_ascii=False) + "\n")


def read_events():
    try:
        lines = (models.LOG / "events.jsonl").read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return []
    events = []
    for line in lines:
        try:
            events.append(json.loads(line))
        except (ValueError, RecursionError):             # half written when the power went off
            pass
    return [event for event in events if isinstance(event, dict) and "time" in event]


def show_log(count):
    """The last turns with the time, for: jarvis log [N]"""
    lines = []
    for event in [e for e in read_events() if "say" in e][-max(1, min(count, 500)):]:
        when = event["time"].replace("T", " ")
        if event.get("heard"):
            lines.append(f"{when}  You:    {event['heard']}")
        if event["say"]:
            lines.append(f"{when}  Jarvis: {event['say']}")
    return "\n".join(lines) or "The log is still empty."


def show_last():
    """The last full answer from a model, for: jarvis last"""
    for event in reversed(read_events()):
        if event.get("who") and event.get("full"):
            saved = f"\n\nSaved as {event['saved']}" if event.get("saved") else ""
            return f"{event['who']}, {event['time'].replace('T', ' ')}\nQuestion: {event['question']}\n\n{event['full']}{saved}"
    return "No model has answered yet."


def is_full(error):
    return isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT)


def answer(request, config):
    """Turn one request from the owner's side into one reply."""
    if request.get("hello"):
        names = ("vocabulary", "end_silence", "session_silence", "wake_threshold")
        return {"call_me": BRAIN.call_me, "open": BRAIN.open(), **{name: config[name] for name in names}}
    if "warm_up" in request:
        BRAIN.understand("Hello.")
        return {}
    if "news" in request:
        return BRAIN.news()
    if "told" in request:
        return BRAIN.told(request["told"])
    if "timing" in request:
        return save_timing(request["timing"])
    if "save_voice_test" in request:
        (models.LOG / "voice-test.json").write_text(json.dumps(request["save_voice_test"], indent=1))
        return {"say": f"Saved the text to {models.LOG / 'voice-test.json'}"}
    if "log" in request:
        return {"say": show_log(int(request["log"]))}
    if "last" in request:
        return {"say": show_last()}
    if "runs" in request:                                # "jarvis stop" asks this before it stops anything
        alive = runs.going()
        return {"id": alive[0]["number"], "say": runs.sentence(alive[0])} if alive else {}
    for name, do in (("freeze", runs.freeze), ("kill", runs.kill)):
        if name in request:                              # the owner typed it himself in "jarvis stop"
            say = do(request[name]) if request[name] in [fact["number"] for fact in runs.going()] else "That run isn't going any more."
            save_event(typed=name, run=request[name], say=say)
            return {"say": say}
    began = time.monotonic()
    try:
        reply = BRAIN.turn(request)
    except Exception as error:                           # without an answer, the owner's side would end the talk
        traceback.print_exc()
        gone = isinstance(error, (urllib.error.URLError, ConnectionError, TimeoutError))
        say = "My drive is full, so that may not be saved." if is_full(error) else "My own model doesn't answer. What the files know still works. To repair it, turn me off and on again." if gone else "Something went wrong with that. The reason is in my log."
        reply = {"heard": str(request.get("text", "")), "action": "error", "say": say}
    scores = {name: request[name] for name in ("avg_logprob", "no_speech_prob") if name in request}
    try:                                                 # the scores: is Whisper's own doubt worth anything?
        save_event(**reply, said=str(request.get("text", "")), **scores, prompt_n=BRAIN.prompt_n, seconds=round(time.monotonic() - began, 2))
    except OSError as error:
        reply["say"] = f"{reply['say']} I can't write in my log{': the drive is full' if is_full(error) else ''}.".strip()
    return {**reply, "open": BRAIN.open()}


# --- the socket ----------------------------------------------------------------

def caller_uid(connection):
    """Which Linux user is on the other end. The kernel says so; it can't be faked."""
    data = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", data)[1]


def serve():
    global BRAIN
    sys.stdout = sys.stderr = Log()
    config = yaml.safe_load((models.APP / "config.yaml").read_text())
    BRAIN = Brain(config, save_event)
    allowed = {os.getuid(), pwd.getpwnam(config["owner"]).pw_uid}
    SOCKET.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    before = os.umask(0o177)             # the new socket is private to jarvis...
    server.bind(str(SOCKET))
    os.umask(before)
    for permission, path in (("x", models.RUN), ("rw", SOCKET)):   # ...and the owner gets in by name
        subprocess.run(["setfacl", "-m", f"u:{config['owner']}:{permission}", path], check=True)
    server.listen()
    print(f"{datetime.datetime.now():%F %T} ready", flush=True)
    while True:
        connection, _ = server.accept()
        with connection:
            try:
                if caller_uid(connection) not in allowed:
                    continue
                connection.settimeout(10)
                with connection.makefile("rwb") as stream:
                    request = json.loads(stream.readline(MAX_REQUEST))
                    connection.settimeout(120)
                    stream.write(json.dumps(answer(request, config)).encode() + b"\n")
            except Exception as error:   # one bad request must not end Jarvis
                print(f"{datetime.datetime.now():%F %T} {type(error).__name__}: {error}", flush=True)


def ask_server(request):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(20)
        connection.connect(str(SOCKET))
        connection.sendall(json.dumps(request).encode() + b"\n")
        return json.loads(connection.makefile("rb").readline())


# --- commands --------------------------------------------------------------------

def server_pid():
    """Process id of the running server, or None. Checks it really is jarvisd."""
    try:
        pid = int(PID_FILE.read_text())
        command = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
    except (OSError, ValueError):
        return None
    return pid if b"serve" in command and str(models.APP / "jarvisd.py").encode() in command else None


def can_think():
    """Does llama-swap answer, and is his own model loaded?"""
    try:
        return models.running().get("jarvis") == "ready"
    except (OSError, ValueError, KeyError):
        return False


def start():
    if server_pid() and can_think():
        try:
            ask_server({"hello": True})
            print("Jarvis is already on.")
            return
        except OSError:
            pass
    end_server()
    models.start()
    with open(models.LOG / "jarvisd.log", "ab") as log:
        process = subprocess.Popen(
            [sys.executable, models.APP / "jarvisd.py", "serve"], cwd="/",
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    PID_FILE.write_text(str(process.pid))
    for _ in range(50):
        try:
            ask_server({"hello": True})
            ask_server({"warm_up": True})      # the first answer is slow, so get it over with
            print("Jarvis is on.")
            return
        except OSError:
            time.sleep(0.1)
    stop()
    reason = (models.LOG / "jarvisd.log").read_text(errors="replace").strip().splitlines()[-1:]
    sys.exit(f"jarvisd did not start: {clean(' '.join(reason))}")


def end_server():
    pid = server_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)
    SOCKET.unlink(missing_ok=True)
    PID_FILE.unlink(missing_ok=True)


def stop():
    end_server()
    models.stop()


def status():
    print("Jarvis is on." if server_pid() else "Jarvis is off.")
    for fact in runs.going():
        print(clean(runs.sentence(fact)), clean(runs.exact(fact)), sep="\n")
    models.status()


def main(name):
    commands = {"start": start, "stop": stop, "status": status, "check": models.check, "serve": serve}
    if name not in commands:
        sys.exit(__doc__)
    with open(models.RUN / "start.lock", "a") as lock:
        if name in ("start", "stop"):                    # one at a time: two starts at once would load the models twice
            fcntl.flock(lock, fcntl.LOCK_EX)
        if commands[name]() is False:
            sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) == 2 else "")
