"""Phase 5, asking Claude. About 15 seconds; Jarvis's model must be loaded.

    /srv/jarvis/venv/bin/python tests/ask_claude.py           all parts below at the same time, without a single real call
    /srv/jarvis/venv/bin/python tests/ask_claude.py PART      one: orders files secrets answers wire
    /srv/jarvis/venv/bin/python tests/ask_claude.py real      3 real calls on the owner's plan. Their copies go to the real log/claude/

orders: what sends something and what doesn't. wire: the real program, but it talks to a pretend server that shows what would leave the PC.
"""
import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import yaml

APP = Path(__file__).parent.parent
sys.path.insert(0, str(APP))
import brain
import claude
import models
import runs
import workers

PARTS = ["orders", "files", "secrets", "answers", "wire"]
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
runs.JOBS, runs.UNIT, brain.CODER_FILES = T / "jobs", "jarvis-test-", T / "coder-files.json"
claude.EMPTY = T / "empty"
if part != "real":
    claude.COPIES = T / "log/claude"
    server = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)      # so "is Claude there?" needs no internet
    threading.Thread(target=server.serve_forever, daemon=True).start()
    claude.HOST = server.server_address
    claude.PROGRAM = T / "claude"                        # the pretend program: keeps what it got, and prints reply.json
    claude.PROGRAM.write_text(f"#!/bin/bash\nenv > {T}/env\npwd > {T}/pwd\necho \"$@\" > {T}/arguments\ncat > {T}/got\n[ -e {T}/slow ] && sleep 20\ncat {T}/reply.json\nexit $(cat {T}/code)\n")
    claude.PROGRAM.chmod(0o755)
config = yaml.safe_load((models.APP / "config.yaml").read_text())
lab, other = T / "projects/rl-lab", T / "projects/other-lab"
lab.mkdir(parents=True), other.mkdir()
(lab / "task.yaml").write_text("called: [FrozenLake, frozen lake]\ncommand: .venv/bin/python frozenlake.py --seeds 10 --episodes 10000 --first-seed 0\n")
CODE = "import numpy\n\nALPHA = 0.1\nmax_tokens = 4000\ntoken = next(words)\n\ndef train():\n\tpass\n"
(lab / "frozenlake.py").write_text(CODE)
(lab / "plot-rewards.py").write_text("PLOT = 1\n")
(lab / "NOTES.md").write_text("- the seed is 4711\n")
failures = []


def result(what, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {what}  {detail}", flush=True)
    if not passed:
        failures.append(what)


def reply(text, code=0, **more):
    (T / "reply.json").write_text(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text, **more}))
    (T / "code").write_text(str(code))


def new_brain():
    global b
    workers.ANSWERS.unlink(missing_ok=True)
    b = brain.Brain(config)


def say(text):
    said = b.turn({"text": text})
    print(f"      You: {text}\n      Jarvis: {said['say']}", flush=True)
    return said["say"].replace(", sir", "")


def news(seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = b.news()
        if "id" in found:
            b.told(found["id"])
            print(f"      by itself: {found['say'][:400]}", flush=True)
            return found["say"].removeprefix("Sir, "), found["full"]
        time.sleep(0.05)
    return "", ""


def copies():
    return sorted(claude.COPIES.glob("*.txt")) if claude.COPIES.exists() else []


def sent():
    """What the pretend Claude got on its standard input, or "" if nothing was sent."""
    news()
    got = (T / "got").read_text() if (T / "got").exists() else ""
    (T / "got").unlink(missing_ok=True)
    return got


def not_sent(text, wanted, what=None):
    count = len(copies())
    said = say(text)
    result(what or text, re.search(wanted, said) and not b.desk.working() and len(copies()) == count and not (T / "got").exists(), said)


GOOD = json.dumps({"full": "A policy is a **rule**.", "spoken": "A policy is a rule.", "question": ""})
if part != "real":
    reply(GOOD)
new_brain()
try:
    if part == "orders":
        for text, question in (("Ask Claude what a policy is.", "What a policy is"), ("ask cloud what a policy is.", "What a policy is"),
                               ("Yeah, can you ask Claude why the reward is stuck?", "Why the reward is stuck?"), ("Tell Claude Code to explain Q-learning.", "To explain Q-learning"),
                               ("Ask Claude if I should use PPO or not.", "If I should use PPO or not"),
                               ("Ask Claude how is he?", "How are you?")):
            result(text, say(text) == "One moment." and (got := sent()) == question, got)
        for text in ("Claude, the RL-lab with 10,000 episodes and the seed is 7.", "Claude.", "I asked Claude yesterday.", "Don't ask Claude about this.", "What does Claude think about PPO?",
                     "Should I ask Claude?", "Claude is better than Qwen.", "The cloud is very dark today.", "Write a note that I must ask Claude about the seed.", "Did you ask Claude about the reward?"):
            new_brain()
            say(text)
            result("sends nothing", not copies()[6:] and not b.desk.working() and not (T / "got").exists())
        new_brain()
        result("no clear order: a question first", say("What does Claude think about PPO?") == "Shall I send that to Claude?")
        result("yes sends it", say("Yes.") == "One moment." and "PPO" in sent())
        say("What does Claude think about PPO?"), say("No.")
        result("no doesn't", not b.desk.working() and not (T / "got").exists())
        for text in ("Ask Claude... no wait, don't.", "Ask Claude, never mind.", "Ask Claude what a policy is. No, wait, don't.", "Ask Claude what a policy is, never mind.",
                     "Ask Claude what a policy is. No.", "Ask Claude no wait, ask Qwen what a policy is.", "Ask Claude... don't."):
            not_sent(text, "^Okay, I sent nothing to Claude")
        not_sent("Ask Claude.", "What should I ask Claude")
        not_sent("Ask Claude what the-", "I only heard")
        arguments, environment = (T / "arguments").read_text(), (T / "env").read_text()
        result("no tools, no project, a clean environment", "--safe-mode --tools  --strict-mcp-config --no-session-persistence --model sonnet" in arguments
               and (T / "pwd").read_text().strip() == str(T / "empty") and not re.search(r"ANTHROPIC|TOKEN|CLAUDECODE", environment))

    if part == "files":
        for text, inside, outside in (("Ask Claude if frozenlake dot py has a bug.", ["ALPHA = 0.1", "from line 1"], ["PLOT", "4711"]),
                                      ("Ask Claude to check the plot rewards script.", ["PLOT = 1"], ["ALPHA"]),
                                      ("Ask Claude to look at the training script of rl-lab.", ["ALPHA = 0.1"], ["PLOT", "4711"]),
                                      ("Ask Claude what is missing in the notes of rl-lab.", ["4711"], ["ALPHA"]),
                                      ("Ask Claude what a Q-table in rl-lab is.", [], ["ALPHA", "PLOT", "4711"]),
                                      ("Ask Claude how to write a script in Python.", [], ["ALPHA", "PLOT", "4711"])):
            say(text)
            got = sent()
            result("only what he named", got and all(word in got for word in inside) and not any(word in got for word in outside), got[:80].replace("\n", " | "))
        copy = copies()[0].read_text()
        result("the copy is exact, with the rules", copy.endswith("If frozenlake dot py has a bug") and "ALPHA = 0.1" in copy and claude.SYSTEM.read_text() in copy)
        not_sent("Ask Claude if train dot py is good.", "I found no file called train dot py")
        not_sent("Ask Claude to look at the config file.", "I don't know which file you mean")
        private = T / "private"
        private.mkdir()
        for name in ("wishes.md", "about-me.md", "events.jsonl"):
            (private / name).write_text("SECRET LIFE\n")
        not_sent("Ask Claude to read wishes dot md.", "I found no file called wishes dot md", "wishes.md")
        not_sent("Ask Claude to read about-me.md.", "I found no file called about-me dot md", "about-me.md")
        (lab / "wishes.md").symlink_to(private / "wishes.md")
        not_sent("Ask Claude to read wishes dot md.", "is really a link", "a link out of the projects")
        os.link(private / "about-me.md", lab / "about-me.md")
        not_sent("Ask Claude to read about-me.md.", "is really a link", "a hard link too")
        (lab / "outside").symlink_to(private)
        not_sent("Ask Claude to read the file events.", "I don't know which file|no file", "a linked folder")
        (lab / "inside.py").symlink_to(lab / "frozenlake.py")
        say("Ask Claude to read inside dot py.")
        result("a link inside the projects is fine", "ALPHA" in sent())
        (lab / "agent.npy").write_bytes(b"\x93NUMPY\x00\x01")
        not_sent("Ask Claude to read agent dot npy.", "not a text file")
        (other / "plot-rewards.py").write_text("OTHER = 1\n")
        b.project = b.place = None
        not_sent("Ask Claude to read plot rewards dot py.", "more than one file with that name, in other-lab and rl-lab")
        say("Ask Claude to read plot rewards dot py in other lab.")
        result("with the project's name", "OTHER" in sent())
        (lab / "long.txt").write_text("word " * 30_000)
        not_sent("Ask Claude to read long dot txt.", "too much text", "too long is said, never cut")
        # a run and an answer
        job = T / "jobs/3"
        (job / "work").mkdir(parents=True)
        (job / "task.yaml").write_text(yaml.safe_dump({"project": "rl-lab", "folder": str(lab), "command": ["python"], "numbers": {"episodes": 50000}, "goal": "x",
                                                       "done_when": [{"exit_code": 0}], "good_when": [{"at_least": {"metric": "success_rate", "goal": 0.7}}]}))
        (job / "exit.json").write_text(json.dumps({"code": 0, "time": 1, "killed": False}))
        (job / "history.jsonl").write_text(json.dumps({"step": 500000, "total": 500000, "time": 1, "saved": None, "unit": "episode", "nan": [], "metrics": {"success_rate": 0.717}}) + "\n")
        (job / "output.log").write_text("".join(f"line {i}\n" for i in range(1, 201)))
        for text in ("Ask Claude if run 3 is good enough.", "Ask Claude what is wrong with my last run."):
            say(text)
            got = sent()
            result("a run: its numbers and the last 50 lines", "episode 500,000 of 500,000" in got and "50,000 episodes" in got and "It reached the goal" in got
                   and "line 151\n" in got and "line 200" in got and "line 150\n" not in got and "ALPHA" not in got)
        not_sent("Ask Claude about run 12.", "I don't know that job")
        not_sent("Ask Claude if Qwen's answer is right.", "Qwen has not answered anything yet")
        workers_ask = workers.Call.ask
        workers.Call.ask = lambda self, worker, messages: {"full": "Epsilon is luck.", "spoken": "It is luck.", "question": ""}
        say("Ask Qwen what epsilon is."), news()
        say("Ask Claude if the last answer is right.")
        got = sent()
        result("the last answer, with its question", "Epsilon is luck." in got and "epsilon" in got.split("Epsilon is luck.")[0])
        say("Ask Qwen what epsilon is."), news()
        say("Ask Qwen and Claude if epsilon is luck.")
        both = news()
        result("two at once", "Qwen says: It is luck." in both[0] and "Claude says: A policy is a rule." in both[0])

    if part == "secrets":
        SECRET = "hunter2-Xy7"
        for name, text, line, kind in (("settings.yaml", f"steps: 5\n\ndb_password: {SECRET}\n", 3, "a password"), ("send.py", f"import os\nAPI_KEY = '{SECRET}'\n", 2, "a key or a token"),
                                       ("login.txt", "hello\nghp_" + "a1B2" * 9 + "\n", 2, "a token"), ("id.txt", "-----BEGIN OPENSSH PRIVATE KEY-----\n", 1, "a private key"),
                                       ("hidden.txt", "x\npass\u200bword: " + SECRET + "\n", 2, "a password"), ("swap.txt", "ab12" * 16 + "\n", 1, "a key or a token")):
            (lab / name).write_text(text)
            count = len(copies())
            said = say(f"Ask Claude to look at {name.replace('.', ' dot ')}.")
            result(f"{name}: nothing is sent, he names the place, not the secret", said == f"I sent nothing to Claude. Line {line} of {name} looks like it has {kind} in it."
                   and not b.desk.working() and len(copies()) == count and not (T / "got").exists())
        lines = ["DB_PASS=hunter2x", "curl -u bob:hunter2 https://x.y", "sshpass -p hunter2 ssh a@b", "mysql -u root -phunter2 db", "https://hooks.slack.com/services/T0/B0/XYZ",
                 "Cookie: session=abc123def456", "Set-Cookie: PHPSESSID=r2t5uvjq435r4q7ib3vtdjq120; path=/", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "seed phrase: apple river stone",
                 "My seed phrase is apple river stone cloud table lemon window", "the key is a b c 1 2 3", "A-B-C-1-2-3-D-E-F"]
        result("more kinds of secrets", all(claude.secret_in(line) for line in lines), [line for line in lines if not claude.secret_in(line)])
        lines = ["bypass = 5", "pass_rate = 0.95", "pass: 120 tests", "First pass: the data is loaded", "curl -s https://example.com:8080/x", "mysql -u root -p db", "session_silence: 60",
                 "What is a seed phrase?", "[0 1 1 0 0 1 2 3 0 0]", "S F F F F H F H F F F H", "seed 7 and 10 agents", "src/MyProject/Components/HelloWorldPage/Main"]
        result("and no false alarm", not any(map(claude.secret_in, lines)), [line for line in lines if claude.secret_in(line)])
        not_sent(f"Ask Claude if my password is {SECRET} strong enough.", "Line 1 of your question looks like")
        say("Ask Claude to look at frozenlake.py.")
        result("a file next to them is fine, and no secret is in any copy", "ALPHA" in sent() and not any(SECRET in copy.read_text() or "4711" in copy.read_text() for copy in copies()))
        job = T / "jobs/1"
        (job / "work").mkdir(parents=True)
        (job / "task.yaml").write_text(yaml.safe_dump({"project": "rl-lab", "folder": str(lab), "command": ["python"], "goal": "x"}))
        (job / "exit.json").write_text(json.dumps({"code": 1, "time": 1, "killed": False}))
        (job / "output.log").write_text("line\n" * 100 + f"password={SECRET}\n" + "line\n" * 5)
        not_sent("Ask Claude why run 1 crashed.", "^I sent nothing to Claude. Line 101 of the output of run 1 looks like it has a password in it.$")
        call = claude.Call()                             # the last check, if the first one ever forgets something
        try:
            call.ask(None, [{"role": "user", "content": f"password: {SECRET}"}])
            result("the second check", False)
        except workers.Failed as problem:
            result("the second check", "sent nothing" in str(problem) and not (T / "got").exists(), problem)

    if part == "answers":
        say("Ask Claude what a policy is.")
        said, full = news()
        result("full, spoken, word for word", said == "Claude says: A policy is a rule." and full == "A policy is a **rule**.")
        (T / "got").unlink()
        result("ask it to explain more", say("Ask it to explain more.") == "One moment.")
        got = sent()
        result("sends the question and the answer along", got.startswith("What a policy is") and "Your answer was:\nA policy is a **rule**." in got and "My question now:\nAsk it to explain more." in got, got[:200].replace("\n", " | "))
        say("Ask Claude to explain that again.")
        result("also with the name", "Your answer was:" in sent())
        reply(json.dumps({"full": "It depends.", "spoken": "It depends.", "question": "Which map size?"}))
        say("Ask Claude if my map is good.")
        result("his question comes last, and waits", news()[0] == "Claude says: It depends. Which map size?" and b.model_waits())
        (T / "got").unlink()
        b.understand = lambda heard, without=None: {"action": "follow_up", "target": [], "details": "", "say": ""}
        result("an answer to it needs a yes, because it was no order", say("Four by four.") == "Shall I send that to Claude?" and not (T / "got").exists())
        say("Yes.")
        got = sent()
        result("then it goes, with the talk before", "Which map size?" in got and got.endswith("Four by four."), got[-60:])
        for text, spoken, full in (("```json\n" + GOOD + "\n```", "A policy is a rule.", "A policy is a **rule**."),
                                   ("**PPO** is fine. It is stable! It is also slow.", "PPO is fine. It is stable!", "**PPO** is fine. It is stable! It is also slow."),
                                   ('{"full": "Only this. And that. More."}', '{"full": "Only this. And that.', '{"full": "Only this. And that. More."}'),
                                   ('{"full": "a", "spoken": 5, "question": ""}', None, '{"full": "a", "spoken": 5, "question": ""}'),
                                   (json.dumps({"full": "One. Two. Three.", "spoken": "", "question": ""}), "One. Two.", "One. Two. Three."),
                                   ("Red \x1b[31mtext\x07 here. Fine.", "Red [31mtext here. Fine.", "Red [31mtext here. Fine.")):
            answer = claude.read_answer(text)
            result(f"form: {text[:40]!r}", spoken in (None, answer["spoken"]) and full in (None, answer["full"]), answer["spoken"])
        for text, code, more, wanted in (("Not logged in · Please run /login", 1, {"is_error": True, "api_error": "no_credential"}, "I'm not logged in to Claude any more"),
                                         ("Not logged in · Please run /login", 0, {"is_error": True}, "I'm not logged in"), ("Failed to authenticate.", 1, {"is_error": True, "api_error_status": 401}, "I'm not logged in"),
                                         ("API Error: Connection refused", 1, {"is_error": True, "api_error": "connection_failed"}, "^I can't reach Claude right now.$"),
                                         ("You've hit your session limit", 1, {"is_error": True, "api_error_status": 429}, "limit of your plan"), ("A policy is a rule.", 1, {}, "error instead of an answer"),
                                         ("", 0, {}, "was empty. Shall I ask again")):
            reply(text, code, **more)
            say("Ask Claude what a policy is.")
            said, full = news()
            result(f"error: {text}", re.search(wanted, said) and "Claude says" not in said and ("auth login" in full or "logged in" not in said), said)
        reply(GOOD)
        b.close_question()                               # the question about the map is still open
        (T / "slow").touch()
        say("Ask Claude what a policy is.")
        assert runs.wait(lambda: (T / "got").exists(), 5)
        result("he can go on talking", "Paris" in (setattr(b, "understand", brain.Brain.understand.__get__(b)) or say("What is the capital of France?")))
        result("cancel", say("Cancel that.").startswith("Cancelled") and b.desk.open() == 0)
        claude.PATIENCE = 1
        say("Ask Claude what a policy is.")
        result("no answer in time", "Claude gave no answer after" in news()[0])
        (T / "slow").unlink()
        claude.PATIENCE = 300
        count, claude.HOST = len(copies()), ("127.0.0.1", 9)
        say("Ask Claude what a policy is.")
        result("no internet", news()[0] == "I can't reach Claude right now." and len(copies()) == count)
        claude.HOST = server.server_address
        while len(copies()) < 30:
            (claude.COPIES / f"{copies()[-1].name[:10]}_extra-{len(copies())}.txt").touch()
        (T / "got").unlink(missing_ok=True)
        not_sent("Ask Claude what a policy is.", "I already asked Claude 30 times today", "the daily limit")
        for path in copies()[:]:
            path.rename(path.with_name("2026-01-01" + path.name[10:]))
        result("a new day", say("Ask Claude what a policy is.") == "One moment." and "Claude says" in news()[0])

    if part == "wire":
        class Pretend(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                bodies.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
                self.send_response(401)
                self.end_headers()
            def log_message(self, *_):
                pass
        bodies, server = [], http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pretend)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        claude.PROGRAM = models.ROOT / ".local/bin/claude"
        claude.HOST = server.server_address
        real = claude.ENVIRONMENT
        claude.ENVIRONMENT = {**real, "ANTHROPIC_API_KEY": "pretend", "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_address[1]}"}
        (lab / "secrets.yaml").write_text("password: hunter2-Xy7\n")
        (lab / "CLAUDE.md").write_text("CLAUDE-MD-OF-THE-PROJECT\n")
        say("Ask Claude if frozenlake.py is fine.")
        said = news(30)[0]
        everything = "\n".join(bodies)
        body = json.loads(next(b for b in bodies if '"messages"' in b))
        text = copies()[0].read_text().split("===== the question =====\n", 1)[1]
        result("the real program sends exactly the copy", body["messages"][0]["content"] in (text, [{"type": "text", "text": text}]) or text in json.dumps(body, ensure_ascii=False).replace("\\n", "\n").replace('\\"', '"'))
        result("with the rules, without tools", not body.get("tools") and claude.SYSTEM.read_text().strip() in "\n".join(p["text"] for p in body["system"]))
        found = [word for word in ("hunter2", "CLAUDE-MD-OF-THE-PROJECT", "4711", "cybersecurity", "wishes", "@") if word.lower() in everything.lower()]
        result("nothing about the owner, no secret, no other file", not found, f"{found} in {len(everything)} letters")
        # which computers does it want to reach? It must go through a pretend proxy that writes them down and lets nothing pass
        class Proxy(http.server.BaseHTTPRequestHandler):
            def do_CONNECT(self):
                hosts.append(self.path)
                self.send_error(502)
            do_GET = do_POST = do_CONNECT
            def log_message(self, *_):
                pass
        hosts, proxy = [], http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{proxy.server_address[1]}"
        before, claude.ENVIRONMENT = claude.ENVIRONMENT, {**real, "HTTPS_PROXY": address, "HTTP_PROXY": address}
        new_brain()
        say("Ask Claude what a policy is.")
        news(60)
        result("it only wants to reach Anthropic", hosts and {host.split(":")[0] for host in hosts} == {"api.anthropic.com"}, sorted(set(hosts)))
        claude.ENVIRONMENT = before
        new_brain()
        say("Ask Claude if frozenlake.py is fine.")
        said = news(30)[0]
        result("a refused login is said, not read out as an answer", "I'm not logged in to Claude any more" in said)
        claude.ENVIRONMENT = {**real, "CLAUDE_CONFIG_DIR": str(T / "nobody")}
        say("Ask Claude what a policy is.")
        said, full = news(30)
        result("the real program without a login", "I'm not logged in to Claude any more" in said and "sudo -u jarvis -H /srv/jarvis/.local/bin/claude auth login" in full)

    if part == "real":
        began = time.monotonic()
        say("Ask Claude why the alpha in frozenlake dot py is 0.1.")
        said, full = news(120)
        result("a real answer about a file", said.startswith("Claude says: ") and len(full) > 50, f"{time.monotonic() - began:.1f} s")
        exchange = b.desk.last
        result("in the right form", exchange["spoken"] and not exchange["full"].lstrip().startswith("{") and exchange["spoken"] in said)
        print("      full:", full[:600])
        say("Ask it to explain more.")
        said, full = news(120)
        result("it knows the talk before", said.startswith("Claude says: ") and re.search(r"alpha|learning rate|0\.1|step", full, re.IGNORECASE))
        say("Ask Claude how is he?")
        said, full = news(120)
        result("he is asked about himself", said.startswith("Claude says: "))
        print("      today:", claude.asked_today(), "copies in", claude.COPIES)
except Exception as error:
    import traceback
    traceback.print_exc(file=sys.stdout)
    result(f"part {part} stopped early", False, repr(error))
print("FAILED: " + "; ".join(failures) if failures else "ALL PASSED")
sys.stdout.flush()
os._exit(bool(failures))
