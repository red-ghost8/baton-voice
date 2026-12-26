"""Asking Claude: the only part of Jarvis that sends something over the internet.

brain.py decides if the owner really ordered it and collects what he named. This file reads the files, looks for secrets,
counts the calls, keeps an exact copy of everything in log/claude/, and runs `claude -p` without tools.
"""
import datetime
import json
import os
import re
import signal
import socket
import stat
import subprocess
from pathlib import Path

import models
from replies import clean, plain_speech, sentences
from workers import Failed, tidy_answer

PROGRAM = models.ROOT / ".local/bin/claude"
SYSTEM = models.APP / "claude-system.txt"
EMPTY = models.RUN / "empty"                     # Claude Code starts here, so there is nothing around it to find
COPIES = models.LOG / "claude"
PATIENCE = 300                                   # seconds to wait for one answer
MOST_A_DAY = 30
MOST_LETTERS = 100_000                           # about 25,000 tokens: enough for some scripts, and the owner's plan is small
HOST = ("api.anthropic.com", 443)
# A clean environment: no API key, so it always uses the owner's plan. One retry, or without internet it would try for minutes.
ENVIRONMENT = {"HOME": str(models.ROOT), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "CLAUDE_CODE_MAX_RETRIES": "1",
               "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}        # without this it also contacts datadoghq.com


class NotSent(Exception):
    """Something may not or can not go to Claude. The text says why, ready to be spoken."""


# --- secrets -----------------------------------------------------------------------------

KNOWN = [   # how well-known keys look, wherever they stand
    ("a private key", r"-----BEGIN [A-Z ]*PRIVATE KEY|AGE-SECRET-KEY-"),
    ("a key", r"\b(?:sk|pk|rk)[-_][\w-]{16,}|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bAIza[\w-]{30,}"),
    ("a token", r"\bgh[pousr]_\w{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w-]{16,}|\bxox[a-z]-[\w-]{10,}|\bhf_\w{20,}|\bnpm_\w{30,}|\bya29\.[\w-]{20,}"
                r"|\beyJ[\w-]{8,}\.eyJ[\w-]{8,}|(?i:\b(?:bearer|basic)\s+(?=\S*\d)[\w.~+/=-]{16,})"),
    ("a password", r"\w://[^/\s:@]*:[^/\s@]+@|\$(?:1|5|6|y|2[abxy]|argon2\w*)\$\S{10,}|(?i:\blogin\s+\S+\s+password\s+\S+)"),
    # in a command: curl -u name:password, sshpass -p password, mysql -ppassword (a small p; the port is a big one)
    ("a password", r"\b(?:curl|wget|http)\b.*\s(?:-[a-zA-Z]*[uU]|--user|--proxy-user)[ =]*[\"']?[^\s:\"']+:[^\s$\"'][^\s\"']*"
                   r"|\bsshpass\s+(?:-[vP]\S*\s+)*-p\s*[\"']?[^\s$\"']+|\b(?:mysql|mariadb)\w*\b.*\s-p[\"']?[^\s$\"']+|\bredis-cli\b.*\s-a\s*[^\s$]+"
                   r"|\becho\b.*\|\s*sudo\s+-S|\bnmcli\b.*\spassword\s+[^\s$]+|\bopenssl\b.*\s-k\s+[^\s$]+|\bhtpasswd\s+-\w*b"),
    ("a secret web address", r"(?i:hooks\.slack\.com/(?:services|workflows|triggers)/\w|discord(?:app)?\.com/api/webhooks/\d|webhook\.office\.com/\w)"),
    ("a session cookie", r"(?i:\bcookie[\"']?\s*:\s*[\"']?[\w.-]+=[^\s;\"']{6,}|\bcurl\b.*\s(?:-b|--cookie)[ =]*[\"']?[\w.-]+=[^\s;\"']{6,})"
                         r"|(?i:\b[\w.-]{0,80}(?:sess(?:ion)?(?:[_-]?(?:id|key|cookie|token))?|sid|cookie)[\"'\]]*\s*[:=]\s*[\"']?)(?=[\w%.+/=-]*\d)(?=[\w%.+/=-]*[A-Za-z])[\w%.+/=-]{16,}"),
    ("a seed phrase", r"(?i:\b(?:(?:seed|recovery|backup|mnemonic|wallet|secret)[ _-]?(?:phrase|words)|mnemonic)\b[\"']?\s*(?:[:=]\s*(?:$|(?:[\"'\d.)]*\s*[a-z]+\b\W*){2})"
                      r"|\W*(?:(?:is|are|was)\W+)?(?:(?!(?:the|and|for|how|are|was|that|this|with|from|your|used)\b)[a-z]{3,8}\b[\W\d]+){5}[a-z]{3,8}\b))"),
]
WORD = r"(?:passw(?:or)?d|passwd|pwd|passphrase|passcode|secret|token|api[_ -]?key|access[_-]?key|private[_-]?key|auth[_-]?key|credentials?|psk|passwort|contrase[nñ]a|wachtwoord)"
# "DB_PASS", "dbpass", "DB_PW", but not "bypass", "passes" or "pass_rate"
PASS = r"(?:(?:(?<![a-z])|(?<=db)|(?<=user)|(?<=root)|(?<=admin)|(?<=mysql))pass(?![a-z]|[_-]?(?:rate|count|through|filter|num))|(?<![a-z])pw(?![a-z]))"
NAMED = re.compile(rf"""(?P<name>[\w.-]{{0,80}}(?:{WORD}|{PASS})[\w-]*)["'\]]*\s*(?::=|=>|[:=])\s*(?P<block>[>|][+-]?\s*$)?(?:[rbf]?(?P<quote>["']))?(?P<value>[^\s"']+)?""", re.IGNORECASE)
OPTION = re.compile(rf"--?{WORD}[ =]+(?P<value>[^\s-][^\s]{{2,}})", re.IGNORECASE)
SPOKEN = re.compile(r"\b(?:password|passphrase|passcode|pin|api key|secret|token|key)\b(?:\W+\w+){0,3}?\W+(?:is|was)\W+(?P<value>\S+)", re.IGNORECASE)
MY_PASSWORD = re.compile(r"\b(?:my|the|his|her|our)\W+(?:\w+\W+){0,2}(?:password|passphrase|passcode|pin)\W+(?:is|was)\W+(?P<value>\w+)", re.IGNORECASE)
NO_VALUE = re.compile(r"(?:none|null|true|false|str|int|bytes|bool|string|<.*|\$.*|\{.*|\*+|x+|\.+)[,;)\]}]*", re.IGNORECASE)
HARMLESS = set("a an the not no too wrong right correct safe strong weak short long old new stored saved hashed sent in on for needed required missing visible "
               "asked checked used always never only what that it to of and or at still so very empty lost gone".split())
LONG = re.compile(r"[A-Za-z0-9+_=-]{32,}")
WITH_SLASH = re.compile(r"[A-Za-z0-9+/]{40,}")   # like an AWS secret key
ONE = r"(?:[A-Za-z0-9]|(?:capital|big|small|upper ?case|lower ?case)\W+[A-Za-z]|zero|one|two|three|four|five|six|seven|eight|nine|dash|minus|underscore|slash|dot|plus)"
SPELLED = re.compile(rf"(?<![\w'])(?:{ONE}[\s,.;:-]+){{3,}}{ONE}(?![\w'])", re.IGNORECASE)
KEY_WORD = re.compile(rf"\b(?:key|pin|code|{WORD})\b", re.IGNORECASE)


def looks_random(text):
    """A long key without a name: 32 or more hex signs, or letters and digits in a wild mix."""
    if re.fullmatch(r"[0-9a-fA-F]+", text):
        return bool(re.search(r"\d", text) and re.search(r"[a-fA-F]", text))
    changes = sum(a.isdigit() != b.isdigit() for a, b in zip(text, text[1:]))
    return bool(re.search(r"[a-z]", text) and re.search(r"[A-Z]", text)) and changes >= 4


def wild(text):
    """Does it jump between small and big letters like a random key? A path like src/MyApp/Main does that much less."""
    kinds = ["A" if c.isupper() else "a" if c.islower() else "0" for c in text if c.isalnum()]
    jumps = sum(a != b for a, b in zip(kinds, kinds[1:]))
    return len(set(kinds)) > 1 and jumps >= len(text) * (0.3 if "0" in kinds else 0.4)


def spelled(line, code):
    """A key said in single letters: "the key is a, b, 7, x". Without a word like "key" only a long mix of letters and digits."""
    for found in SPELLED.finditer(line):
        if KEY_WORD.search(line):
            return True
        signs = re.findall(r"\b[A-Za-z0-9]\b", found[0])
        if not code and len(signs) >= 8 and sum(s.isdigit() for s in signs) >= 2 and len({s.lower() for s in signs if s.isalpha()}) >= 3:
            return True
    return False


def secret_in(line, code=False):
    """What kind of secret one line has, or None. In doubt it says yes: then nothing is sent, and the owner decides."""
    for kind, pattern in KNOWN:
        if re.search(pattern, line):
            return kind
    for found in NAMED.finditer(line):
        name, value, quoted = found["name"].lower(), found["value"] or "", bool(found["quote"])
        kind = "a password" if "pass" in name or "pw" in name else "a key or a token"
        if found["block"]:                               # the value stands on the next line
            return kind
        if len(value) < 3 or NO_VALUE.fullmatch(value) or re.search(r"tokens|token_?(count|len|limit|id|num|size)|num_?token", name) and not quoted:
            continue
        if not re.search(WORD, name) and not quoted and (       # only "pass": "pass: 120 tests", "First pass: the data"
                value.strip(",;)").isdigit() or ":" in found[0] and not re.search(r"[\d\W_]", value.strip(".,;")) and value.islower()):
            continue
        if code and not quoted and "#" not in line[:found.start()]:           # token = next(words), password = args.password
            if re.search(r"[(\[{.]", value) or not (re.search(r"\d", value) and (value.strip(",;)").isdigit() or re.search(r"[A-Za-z]", value))):
                continue
        return kind
    if OPTION.search(line) and not NO_VALUE.fullmatch(OPTION.search(line)["value"]):
        return "a password or a key"
    for pattern, sure in ((SPOKEN, False), (MY_PASSWORD, True)):
        for found in pattern.finditer(line):
            value = found["value"].strip(".,;:!?\"')")
            if sure and value.lower() not in HARMLESS or len(value) > 3 and re.search(r"\d", value):
                return "a password or a key"
    if spelled(line, code) or any(looks_random(word) for word in LONG.findall(line)) or any(map(wild, WITH_SLASH.findall(line))):
        return "a key or a token"
    return None


def check(parts):
    """parts: [(name, text, number of its first line)]. Raises NotSent at the first secret. Never repeats the secret itself."""
    for name, text, first in parts:
        for number, line in enumerate(text.split("\n"), first):
            kind = secret_in(line, name.endswith((".py", ".ipynb")))
            if kind:
                raise NotSent(f"I sent nothing to Claude. Line {number} of {name} looks like it has {kind} in it.")


HEAD = re.compile(r"===== (.+), from line (\d+) =====")


def with_head(name, text, first):
    return f"===== {name}, from line {first} =====\n{text}"


def check_text(text, name):
    """The same check for a finished text. The heads tell which file a line is from."""
    parts = [[name, [], 1]]
    for line in text.split("\n"):
        head = HEAD.fullmatch(line)
        if head:
            parts.append([head[1], [], int(head[2])])
        else:
            parts[-1][1].append(line)
    check([(part, "\n".join(lines), first) for part, lines, first in parts])


# --- files -------------------------------------------------------------------------------

def tidy_text(text):
    return clean(text.replace("\t", "    "))


def read_file(path, projects):
    """The text of one file. It checks the file that is really open, so no link and no quick swap leads out of the projects."""
    name = path.name
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as file:
            real, about = Path(os.readlink(f"/proc/self/fd/{file.fileno()}")), os.fstat(file.fileno())
            root = projects.resolve()
            # more than one name (a hard link): the other name could be outside the projects, and nobody can tell
            if not real.is_relative_to(root) or any(part.startswith(".") for part in real.relative_to(root).parts) or about.st_nlink > 1:
                raise NotSent(f"{name} is really a link to something else, so I sent nothing to Claude.")
            if not stat.S_ISREG(about.st_mode):
                raise NotSent(f"{name} is not a normal file, so I sent nothing to Claude.")
            if about.st_size > 4 * MOST_LETTERS:
                raise NotSent(f"{name} is too long to send, so I sent nothing to Claude.")
            text = file.read().decode()
    except UnicodeDecodeError:
        raise NotSent(f"{name} is not a text file, so I sent nothing to Claude.") from None
    except OSError as error:
        raise NotSent(f"I can't read {name}: {error.strerror}. I sent nothing to Claude.") from None
    if "\0" in text:
        raise NotSent(f"{name} is not a text file, so I sent nothing to Claude.")
    return tidy_text(text)


# --- one question ---------------------------------------------------------------------------

def asked_today():
    return len(list(COPIES.glob(f"{datetime.date.today()}_*.txt")))


def check_limit():
    if asked_today() >= MOST_A_DAY:
        raise NotSent(f"I already asked Claude {MOST_A_DAY} times today. That is the limit, so I sent nothing.")


def as_text(messages):
    """A talk as one text, because Claude keeps nothing between two questions."""
    lines = []
    for i, message in enumerate(messages):
        if message["role"] == "assistant":
            answer = json.loads(message["content"])
            if answer["full"] != "Okay.":                # only there to keep the order of a talk for local models
                lines.append("Your answer was:\n" + "\n".join(part for part in (answer["full"], answer.get("question", "")) if part))
        else:
            lines.append(("My question now:\n" if i and i == len(messages) - 1 and any(line.startswith("Your answer was:") for line in lines) else "")
                         + message["content"])
    return "\n\n".join(lines)


def keep_copy(text):
    """An exact copy of what leaves the PC. If it can't be written, nothing is sent."""
    COPIES.mkdir(mode=0o700, parents=True, exist_ok=True)
    for number in range(1, 1000):
        path = COPIES / f"{datetime.datetime.now():%Y-%m-%d_%H-%M-%S}_{number}.txt"
        try:
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
                file.write(f"===== the rules for Claude, {SYSTEM.name} =====\n{SYSTEM.read_text()}\n===== the question =====\n{text}")
            return path
        except FileExistsError:
            pass
    raise OSError("too many copies")


def read_answer(text):
    """{"full", "spoken", "question"} from what Claude wrote. No grammar forces the form here, so code makes the best of it."""
    inside = re.fullmatch(r"\s*```(?:json)?\s*\n(.*)\n\s*```\s*", text, re.DOTALL)
    try:
        found = json.loads(inside[1] if inside else text, strict=False)
        if not (isinstance(found, dict) and all(isinstance(found.get(name), str) for name in ("full", "spoken", "question")) and found["full"].strip()):
            raise ValueError
        found = {name: found[name] for name in ("full", "spoken", "question")}
    except (ValueError, RecursionError):
        found = {"full": text, "spoken": "", "question": ""}
    answer = tidy_answer(found)
    if not re.search(r"[A-Za-z0-9]", answer["spoken"] + answer["question"]):
        answer["spoken"] = " ".join(sentences(plain_speech(answer["full"]))[:2])
    return answer


class Call:
    """One question to Claude that another thread can cancel. The same methods as workers.Call."""

    def __init__(self):
        self.cancelled, self.process = False, None

    def cancel(self):
        self.cancelled = True
        if self.process and self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)

    def ask(self, worker, messages):
        text = as_text(messages)
        try:                                             # brain.py did this before; here nothing gets past it
            check_text(text, "the question")
            check_limit()
        except NotSent as problem:
            raise Failed(str(problem)) from None
        try:
            socket.create_connection(HOST, timeout=5).close()
        except OSError:
            raise Failed("I can't reach Claude right now.") from None
        EMPTY.mkdir(exist_ok=True)
        if any(EMPTY.iterdir()):
            raise Failed("I sent nothing to Claude, because the folder it starts in is not empty.")
        keep_copy(text)
        if self.cancelled:
            raise Failed("Cancelled.")
        self.process = subprocess.Popen(
            [PROGRAM, "-p", "--safe-mode", "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--model", "sonnet",
             "--system-prompt-file", SYSTEM, "--output-format", "json"],
            cwd=EMPTY, env=ENVIRONMENT, start_new_session=True, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            out, errors = self.process.communicate(text, timeout=PATIENCE)
        except subprocess.TimeoutExpired:
            self.cancel()
            self.process.communicate()
            raise Failed(f"Claude gave no answer after {PATIENCE // 60} minutes. I stopped it.") from None
        return read_answer(result_of(out, errors, self.process.returncode))


def result_of(out, errors, code):
    """Claude's own words. Raises Failed if it is an error: even then the JSON says "subtype": "success"."""
    try:
        reply = json.loads(out)
        result = reply["result"]
        if not code and reply["is_error"] is False and isinstance(result, str):
            if not result.strip():
                raise Failed("Claude's answer was empty. Shall I ask again?")
            return result
    except (ValueError, KeyError, TypeError):
        reply, result = {}, ""
    print(f"claude failed: exit code {code}, {str(result)[:300]} {errors[:300]}", flush=True)
    if reply.get("api_error") == "no_credential" or reply.get("api_error_status") == 401 or "/login" in str(result):
        raise Failed("I'm not logged in to Claude any more. The command for that is on your screen.",
                     f"This logs Jarvis in to Claude again:\n\n    sudo -u jarvis -H {PROGRAM} auth login")
    if reply.get("api_error") == "connection_failed":
        raise Failed("I can't reach Claude right now.")
    if reply.get("api_error_status") == 429 or re.search(r"\blimit\b", str(result), re.IGNORECASE):
        raise Failed("Claude didn't answer, because the limit of your plan is reached.")
    raise Failed("Claude gave an error instead of an answer. The reason is in my log.")
