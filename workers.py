"""Asking the other models and the owner's helpers, in the background.

A helper is a job from jarvis-agents.toml: one of the models plus a prompt.
Every question becomes one line in run/answers.json and stays there until its
answer was spoken. So a restart neither loses an answer nor says it twice.
"""
import difflib
import http.client
import itertools
import json
import re
import socket
import subprocess
import threading
import time
import tomllib

import models
from replies import clean

ANSWERS = models.RUN / "answers.json"
HELPERS = models.APP / "jarvis-agents.toml"
ABOUT_ME = models.APP / "about-me.md"
PATIENCE = 300               # seconds to wait for one answer
ROOM_TO_WRITE = 3000         # tokens for the answer itself, on top of the thinking
MOST_TALK = 28_000           # letters of a talk that still fit in the 16,384 tokens of a model, next to its answer
SPARE_MIB = 300              # GPU memory that must stay free
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["full", "spoken", "question"],
          "properties": {name: {"type": "string"} for name in ("full", "spoken", "question")}}   # in this order
CODER_SCHEMA = {**SCHEMA, "required": [*SCHEMA["required"], "file"],
                "properties": {**SCHEMA["properties"], "file": {"type": "string"}}}
FILE_RULE = "There is a fourth field, file: a short name for the code, two or three words, like plot-rewards. Empty if there is no code.\n"
FORMAT = """
full is Markdown text, never a bare script. Code in it always stands between ``` marks, like this:
This lists the files.

```bash
ls -l
```
"""
CODE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
QUOTED_WORD = re.compile(r"`([A-Za-z][A-Za-z-]*)`")
NOT_FOR_EARS = re.compile(r"`|^\s*\|.*\|", re.MULTILINE)          # code or a table


class Failed(Exception):
    """The worker gave no usable answer. The text says why, ready to be spoken. screen: more for the eyes, like a command."""

    def __init__(self, text, screen=""):
        super().__init__(text)
        self.screen = screen


class Worker:
    def __init__(self, key, name, about, model, prompt, think, on, heard_as, call=None, mode="ask"):
        self.key, self.name, self.about, self.model = key, name, about, model
        self.prompt, self.think, self.on, self.heard_as = prompt, think, on, heard_as
        self.mode = mode                                          # "talk": the owner can stay with this helper
        self.call = call                                          # how to ask it, if not like a local model
        self.writes_code = key == "coder"
        if self.writes_code:
            self.prompt += FILE_RULE


def about_me():
    """Who the owner is, in his own words, for every model on this PC. Never send this to Claude."""
    try:
        return f"\nAbout the owner, the person you talk with:\n{ABOUT_ME.read_text(errors='replace').strip()}\n"
    except OSError:
        return ""


def load_workers(config):
    """{key: Worker} for every model in config.yaml and every helper in jarvis-agents.toml."""
    text = HELPERS.read_text()
    helpers = tomllib.loads(text)
    voice = helpers.pop("rules")["voice"]
    about = dict(re.findall(r"^\[(\w+)\]\n# (.+)$", text, re.MULTILINE))     # the comment under each name
    about = {key: re.split(r"(?<=[.!?])\s", line)[0] for key, line in about.items()}      # its first sentence
    found = {}
    for key, model in config["workers"].items():
        prompt = f"You are {model['name']}. Answer honestly and to the point. If you don't know, say so.\n{voice}{FORMAT}"
        found[key] = Worker(key, model["name"], model["about"], key, prompt, model["think"], True, [model["name"]])
    for key, helper in helpers.items():
        name = "the " + helper["heard_as"][0]
        found[key] = Worker(key, name, about.get(key, ""), helper["model"], helper["prompt"] + voice + FORMAT,
                            helper["think"], helper["on"], helper["heard_as"], mode=helper["mode"])
    return found


def find_worker(workers, name):
    """(worker, was it an exact match). (None, False) if nothing is close."""
    name = re.sub(r"^(the|my) ", "", name.strip().lower())
    names = {alias.lower(): worker for worker in workers.values() for alias in [worker.key, *worker.heard_as]}
    if name in names:
        return names[name], True
    close = difflib.get_close_matches(name, names, 1, 0.7)
    return (names[close[0]], False) if close else (None, False)


def tidy_answer(answer):
    """The three fields without control characters, and without an empty or a doubled question."""
    answer = {name: clean(answer[name]) for name in answer}
    answer["spoken"], answer["question"] = answer["spoken"].strip(), answer["question"].strip()
    if not re.search(r"[A-Za-z0-9]", answer["question"]) or answer["question"].lower().strip(" .") in ("none", "empty", "n/a"):
        answer["question"] = ""
    if answer["question"] and answer["spoken"].endswith(answer["question"]):          # it said it twice
        answer["spoken"] = answer["spoken"].removesuffix(answer["question"]).strip()
    return answer


# "Ask Qwen how is he?" means Qwen. Only if nothing before the "he" could be someone else: "what a policy is and how it works" stays.
BEFORE_HE = (r"(?:(?:how|what|who|whom|why|where|when|which|if|whether|and|or|to|is|are|was|were|does|did|do|can|could|would|will|has|have|should|may|"
             r"might|old|long|well|much|many|good|okay|sure|about|of|for|with|tell|me|please|really|currently|now|today|kind|language|model)\W+)*")
SAME = {"he": "he|him|his|himself", "she": "she|her|herself", "it": "it|its|itself", "they": "they|them|their|themselves"}
YOUR = {"his": "your", "its": "your", "their": "your", "himself": "yourself", "herself": "yourself", "itself": "yourself", "themselves": "yourself"}
VERB = {"is": "are", "was": "were", "has": "have", "does": "do"}


NOT_THE_MODEL = re.compile(r"\b(?:to|that|than|takes?|costs?|possible|better|worth|necessary|normal|true|time|means?|works?|say|says)\b", re.IGNORECASE)     # "if it is better to ..."


def speak_to(question, names=()):
    """ "how is he?" -> "How are you?", or None if the question isn't about the model that is asked."""
    question = re.sub(rf"\b(?:the )?(?:{'|'.join(map(re.escape, names)) or '(?!)'})\b(?! code)", "he", question, flags=re.IGNORECASE)
    found = re.match(rf"\W*{BEFORE_HE}(he|him|his|she|her|it|its|they|them|their)\b", question, re.IGNORECASE)
    if not found:
        return None
    if found[1].lower() in ("it", "its", "they", "them", "their") and (len(question.split()) > 5 or NOT_THE_MODEL.search(question)):
        return None
    same = next(words for words in SAME.values() if found[1].lower() in words.split("|"))
    text = question.strip()
    text = re.sub(rf"\b(is|was|has|does) ({same})\b", lambda m: f"{VERB[m[1].lower()]} you", text, flags=re.IGNORECASE)
    text = re.sub(rf"\b({same})(?: (is|was|has|does)\b|'s\b)", lambda m: f"you {VERB[(m[2] or 'is').lower()]}", text, flags=re.IGNORECASE)
    text = re.sub(rf"\b(?:he|she|it) (?!(?:always|perhaps|sometimes)\b)(\w+[^s\W])s\b", r"you \1", text, flags=re.IGNORECASE) if found[1].lower() in ("he", "she", "it") else text
    text = re.sub(rf"\b({same})\b", lambda m: YOUR.get(m[1].lower(), "your" if m[1].lower() == "her" and re.match(r"\W+\w", text[m.end():]) else "you"), text, flags=re.IGNORECASE)
    # the order of a real question: "how you are" -> "how are you", "if you can ..." -> "can you ...", "what you think" -> "what do you think"
    text = re.sub(r"^(?:if|whether) you (are|were|can|could|have|would|will|should|may) ", r"\1 you ", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:if|whether) you ", "do you ", text, flags=re.IGNORECASE)
    text = re.sub(r"^((?:how|what|who|why|where|when)(?: \w+)?) you (are|were|can|could|would|will|should)\b", r"\1 \2 you", text, flags=re.IGNORECASE)
    text = re.sub(r"^(how|what|why|where|when) you (?=\w)", r"\1 do you ", text, flags=re.IGNORECASE)
    text = text.rstrip(" .?!") + "?"
    return text[0].upper() + text[1:]


def fit(messages):
    """(the talk, was it cut?). If it gets too long for the model, its oldest questions go, and Jarvis says so."""
    size = lambda: sum(len(message["content"]) for message in messages)
    if size() <= MOST_TALK:
        return messages, False
    messages = list(messages)
    while len(messages) > 2 and size() > MOST_TALK * 0.6:         # well below the limit, or it happens again every time
        del messages[:2]
    return messages, True


# --- one question to one model ---------------------------------------------------

def check_memory(worker):
    """Raise Failed if the model can't fit on the GPU next to Jarvis."""
    measured = {name: m["mib"] for name, m in json.loads((models.APP / "measured.json").read_text()).items()}
    loaded = models.running()
    if worker.model in loaded:
        return
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, check=True).stdout
    free = int(out.split()[0]) + sum(measured[name] for name in loaded if name != "jarvis")    # that one makes room
    if free < measured[worker.model] + SPARE_MIB:
        raise Failed(f"there is not enough GPU memory for {worker.name}. It needs "
                     f"{measured[worker.model] / 1024:.1f} gigabytes and {free / 1024:.1f} are free.")


class Call:
    """One request to a worker that another thread can cancel."""

    def __init__(self):
        self.cancelled, self.connection = False, None

    def cancel(self):
        self.cancelled = True
        try:
            self.connection.sock.shutdown(socket.SHUT_RDWR)       # llama-server notices and stops writing
        except (AttributeError, OSError):
            pass

    def send(self, method, path, body=None, timeout=None):
        if self.cancelled:
            raise OSError("cancelled")
        self.connection = http.client.HTTPConnection("127.0.0.1", models.PORT, timeout=timeout or PATIENCE)
        try:
            self.connection.request(method, path, body and json.dumps(body), {
                "Content-Type": "application/json", "Authorization": f"Bearer {models.KEY_FILE.read_text()}"})
            reply = self.connection.getresponse()
            text = reply.read()
            if reply.status != 200:
                raise OSError(f"HTTP {reply.status}: {text[:200]}")
            return text
        except http.client.HTTPException as error:                # the connection broke halfway
            raise OSError(repr(error)) from error
        finally:
            self.connection.close()

    def ask(self, worker, messages):
        """The worker's {"full", "spoken"}. Raises Failed."""
        name = worker.name[0].upper() + worker.name[1:]
        check_memory(worker)
        try:
            self.send("GET", f"/upstream/{worker.model}/health", timeout=130)       # loads it if needed
        except OSError as error:
            print("load failed:", error, flush=True)
            raise Failed(f"{name} did not load.") from None
        thinking = {"chat_template_kwargs": {"enable_thinking": worker.think > 0}}
        if worker.think:
            thinking["thinking_budget_tokens"] = worker.think
        try:
            reply = json.loads(self.send("POST", "/v1/chat/completions", {
                "model": worker.model, "temperature": 0.3, "max_tokens": worker.think + ROOM_TO_WRITE,
                "messages": [{"role": "system", "content": worker.prompt + about_me()}, *messages], **thinking,
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "answer", "strict": True,
                                                    "schema": CODER_SCHEMA if worker.writes_code else SCHEMA}}}))
        except TimeoutError:
            raise Failed(f"{name} gave no answer after {PATIENCE // 60} minutes. I stopped it.") from None
        except (OSError, ValueError) as error:
            print("worker failed:", error, flush=True)
            raise Failed(f"{name} stopped in the middle of the answer.") from None
        choice = reply["choices"][0]
        if choice["finish_reason"] == "length":
            raise Failed(f"{name}'s answer was cut off. Shall I ask again?")
        try:
            answer = json.loads(choice["message"]["content"])
            if answer["full"].startswith("#!") and "```" not in answer["full"]:       # a bare script
                answer["full"] = f"```{'python' if 'python' in answer['full'].splitlines()[0] else 'bash'}\n{answer['full']}\n```"
            answer = tidy_answer(answer)
        except (ValueError, KeyError, TypeError):
            raise Failed(f"{name}'s answer was broken. Shall I ask again?") from None
        if not re.search(r"[A-Za-z0-9]", answer["spoken"] + answer["question"]):
            raise Failed(f"{name}'s answer was empty. Shall I ask again?")
        return answer


# --- the queue ----------------------------------------------------------------------

def says(worker, answer):
    """What Jarvis speaks: who it is, then the model's own words, unchanged."""
    spoken = " ".join(part for part in (answer["spoken"], answer.get("question", "")) if part)
    spoken = QUOTED_WORD.sub(r"\1", spoken)                       # `tab` is a word, not code
    if NOT_FOR_EARS.search(spoken):
        return f"{worker.name}'s short answer has code in it, so I don't read it out. It is on your screen."
    code = " There is code on your screen." if CODE.search(answer["full"]) else ""
    if answer.get("question"):                                    # the question comes last, so he knows it is his turn
        spoken = spoken.removesuffix(QUOTED_WORD.sub(r"\1", answer["question"])).strip()
        return f"{worker.name} says: {spoken}{code} {QUOTED_WORD.sub(chr(92) + '1', answer['question'])}".replace(":  ", ": ")
    return f"{worker.name} says: {spoken}{code}"


def agree(question, first, second):
    """Do two answers agree? The Jarvis model decides; it never changes the answers."""
    reply = models.call("/v1/chat/completions", {
        "model": "jarvis", "temperature": 0, "max_tokens": 20,
        "messages": [{"role": "user", "content":
                      f"Question: {question}\n\nAnswer A: {first}\n\nAnswer B: {second}\n\n"
                      "Do A and B come to the same conclusion? Different details or wording are fine. "
                      "agree is false only if someone who follows A would do or believe the opposite of B."}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "agree", "strict": True, "schema": {
            "type": "object", "required": ["agree"], "properties": {"agree": {"type": "boolean"}}}}}})
    return json.loads(reply["choices"][0]["message"]["content"])["agree"]


class Desk:
    """Takes questions, works on them one after the other, and keeps the answers until they are spoken."""

    def __init__(self, on_answer=lambda job: None):
        self.on_answer = on_answer
        self.lock = threading.Lock()
        self.call = self.current = None                           # the running request, and its question
        self.project = None                                       # the name of the project that the next question belongs to
        self.exchanges, self.last = {}, None                      # {worker key: last exchange}, and the latest one
        self.jobs, damaged = [], False
        try:
            found = json.loads(ANSWERS.read_text())
            self.jobs = [job for job in found if {"id", "state", "names", "asked", "question"} <= job.keys() and (job["state"] == "open" or {"say", "full", "failed"} <= job.keys())]
            damaged = len(self.jobs) < len(found)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            damaged = True
        for job in self.jobs:
            if job["state"] == "open":                            # Jarvis was stopped too early
                job.update(state="ready", failed=True, full="",
                           say=f"I was switched off before {job['names']} answered.")
        self.numbers = itertools.count(max([job["id"] for job in self.jobs], default=0) + 1)
        self.save()
        if damaged:
            self.announce("my list", "My list of open answers was damaged, so an answer that you waited for may be lost.", True)

    def save(self):
        new = ANSWERS.with_suffix(".new")
        try:
            new.write_text(json.dumps(self.jobs))
            new.replace(ANSWERS)                                  # never half written
        except OSError as error:                                  # a full drive: he still knows them, until he is switched off
            print("saving the answers failed:", error, flush=True)

    def ask(self, workers, question, earlier=()):
        """Put a question in the queue. `earlier` are the messages of a talk that goes on, or a function that gives them when it is his turn."""
        job = {"id": next(self.numbers), "state": "open", "names": " and ".join(w.name for w in workers),
               "question": question, "asked": time.time(), "project": self.project}
        with self.lock:
            self.jobs.append(job)
            self.save()
        threading.Thread(target=self.do, args=(job, workers, earlier if callable(earlier) else list(earlier)), daemon=True).start()

    turn_to_work = threading.Lock()                               # one question at a time

    def do(self, job, workers, earlier):
        """Whatever goes wrong in here, the owner must hear something."""
        try:
            self.answer(job, workers, earlier)
        except Exception as error:
            print(f"{type(error).__name__}: {error}", flush=True)
            job.setdefault("full", "")
            job.setdefault("failed", True)
            job.setdefault("say", f"Something went wrong with the question to {job['names']}. The reason is in the log.")
        with self.lock:
            job["state"] = "ready"
            self.save()

    def answer(self, job, workers, earlier):
        with self.turn_to_work:
            earlier = earlier() if callable(earlier) else earlier
            messages = [*earlier, {"role": "user", "content": job["question"]}]
            spoken, screen, failed, done, help_ = [], [], False, [], []
            for worker in workers:
                with self.lock:
                    if job not in self.jobs:
                        return                                    # cancelled
                    call, self.current = (worker.call or Call)(), job
                    self.call = call
                sent, cut = (messages, False) if worker.call else fit(messages)
                try:
                    answer = call.ask(worker, sent)
                except Failed as problem:
                    failed = True
                    spoken.append(str(problem))
                    help_ += [problem.screen] if problem.screen else []
                    continue
                except Exception as error:                        # a bug here must not leave the owner waiting
                    print(f"{type(error).__name__}: {error}", flush=True)
                    failed = True
                    spoken.append(f"I could not ask {worker.name}. The reason is in the log.")
                    continue
                spoken.append(says(worker, answer) + (f" The beginning of this talk didn't fit any more, so {worker.name} forgot it." if cut else ""))
                screen.append((worker, answer, sent))
                done.append(answer["spoken"])
            try:
                differ = len(done) == 2 and not agree(job["question"], *done)
            except (OSError, ValueError) as error:                # both answers still count
                print("compare failed:", error, flush=True)
                differ = False
            if differ:
                spoken.insert(0, "These two don't agree.")
            spoken = [s[0].upper() + s[1:] for s in spoken]
            with self.lock:
                self.call = None
                if job not in self.jobs:
                    return
                for worker, answer, sent in screen:
                    self.last = self.exchanges[worker.key] = {
                        "worker": worker, "project": job.get("project"), "messages": [*sent, {"role": "assistant", "content": json.dumps(answer)}],
                        "full": answer["full"], "spoken": answer["spoken"], "question": answer.get("question", ""),
                        "waits": bool(answer.get("question"))}
                job.update(failed=failed, say=" ".join(spoken),
                           full="\n\n".join(f"## {w.name}\n{a['full']}" if len(screen) > 1 else a["full"] for w, a, _ in screen)
                           or "\n".join(help_))
                for worker, answer, _ in screen:
                    if worker.writes_code:
                        job.update(code=answer["full"], file=answer.get("file", ""), about=answer["spoken"])
                job["retry"] = "Shall I ask again?" in job["say"]
                if job["retry"]:
                    self.again = (workers, job["question"], earlier)
            self.on_answer(job)

    again = None                                                  # what to send if the owner says yes to "Shall I ask again?"

    def announce(self, names, say, failed, full=""):
        """Something that is not an answer, but waits to be spoken in the same way."""
        with self.lock:
            self.jobs.append({"id": next(self.numbers), "state": "ready", "names": names, "question": "", "asked": time.time(),
                              "failed": failed, "say": say, "full": full})
            self.save()

    def open(self):
        """How many answers the owner is still waiting for, spoken or not."""
        with self.lock:
            return len(self.jobs)

    def working(self):
        with self.lock:
            return [job for job in self.jobs if job["state"] == "open"]

    def next(self):
        """The next answer to speak, failures first, or None."""
        with self.lock:
            ready = sorted((job for job in self.jobs if job["state"] == "ready"), key=lambda job: not job["failed"])
            return ready[0] if ready else None

    def told(self, number):
        with self.lock:
            job = next((j for j in self.jobs if j["id"] == number and j["state"] == "ready"), None)
            if job:
                self.jobs.remove(job)
                self.save()
            return job

    def cancel(self, name=""):
        """Stop all open questions, or only those to one model. Returns their names."""
        with self.lock:
            open_jobs = [job for job in self.jobs if job["state"] == "open" and name in job["names"]]
            self.jobs = [job for job in self.jobs if job not in open_jobs]
            self.save()
            if self.call and self.current in open_jobs:
                self.call.cancel()
            return [job["names"] for job in open_jobs]
