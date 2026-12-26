"""Runs: start, watch, save, freeze, resume, kill, and check what came out. Code only, no model.

Every run is one folder in jobs/ (see wrapper.py) and one systemd unit of the jarvis user, so it goes on
when Jarvis stops, when the terminal closes and when the owner logs out. What to run is in the project's task.yaml.
"""
import datetime
import difflib
import ipaddress
import json
import math
import os
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import time
from pathlib import Path

import yaml

import models
import wrapper

JOBS = models.ROOT / "jobs"
PROJECTS = models.ROOT / "projects"
UNIT = "jarvis-run-"
RUNTIME = f"/run/user/{os.getuid()}"
LIMITS = ["MemoryMax=12G", "MemorySwapMax=0", "TasksMax=512", "Nice=10", "LimitFSIZE=5G",
          "KillMode=mixed", "TimeoutStopSec=60"]        # when the PC shuts down, the wrapper gets a minute to save and freeze
EARLY = 30                       # seconds: if a run crashes this soon, Jarvis says so by himself
DISK_FREE = 5e9                  # bytes that must be free before a start
PATIENCE = 60                    # seconds to wait until a run has saved
STUCK_AFTER = 120                # seconds, or 5 times the usual gap if that is longer
DONE_RULES = {"exit_code", "file_exists", "steps_at_least", "no_nan"}
GOOD_RULES = {"better_than", "at_least"}
WARN_RULES = {"success_rate_above", "same_env_for_training_and_testing", "single_seed"}
ENDED = {"finished", "failed a check", "crashed", "unknown", "damaged"}


class Refused(Exception):
    """The run doesn't start or change. The text says why, ready to be spoken."""


# --- the service manager ----------------------------------------------------------

def manager(*command, check=False):
    return subprocess.run(command, env={**os.environ, "XDG_RUNTIME_DIR": RUNTIME}, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=30, check=check)


def send(number, name):
    """TERM: save and freeze. USR1: save and go on. INT: kill. Only the wrapper gets it, and passes it on."""
    return manager("systemctl", "--user", "kill", "--kill-whom=main", "-s", name, f"{UNIT}{number}.service").returncode == 0


def is_active(number):
    return manager("systemctl", "--user", "is-active", f"{UNIT}{number}.service").stdout.strip() in ("active", "activating", "deactivating")


# --- facts ---------------------------------------------------------------------------

def numbers():
    return sorted(int(path.name) for path in JOBS.glob("*") if path.name.isdigit()) if JOBS.exists() else []


def read(path, default=None):
    """The dictionary in a JSON file. The default if the file is missing or damaged: a power cut can leave it empty."""
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError, RecursionError):
        return default
    return found if isinstance(found, dict) else default


def read_task(number):
    """The run's own task.yaml, or None if it is damaged."""
    try:
        task = yaml.safe_load((JOBS / str(number) / "task.yaml").read_text())
    except (OSError, ValueError, RecursionError, yaml.YAMLError):
        return None
    return task if isinstance(task, dict) and {"project", "folder", "command"} <= task.keys() else None


def history(number):
    lines = []
    try:
        text = (JOBS / str(number) / "history.jsonl").read_text(errors="replace")
    except OSError:
        return lines
    for line in text.splitlines():
        try:
            found = json.loads(line)
        except (ValueError, RecursionError):             # a line can be half written
            continue
        if isinstance(found, dict) and {"step", "total", "time", "saved", "unit", "nan", "metrics"} <= found.keys():
            lines.append(found)
    return lines


def facts(number):
    """Everything about one run, read from its files at this moment."""
    folder = JOBS / str(number)
    task = read_task(number)
    if not task:
        return {"number": number, "project": "an unknown project", "task": {"folder": str(PROJECTS / "unknown"), "command": []}, "progress": None, "left": None,
                "failed": [], "unit": "step", "code": None, "full": False, "state": "damaged"}
    active = not (folder / "exit.json").exists() and is_active(number)       # first this, then exit.json: the wrapper writes it before it ends
    ended, box = read(folder / "exit.json"), read(folder / "box.json", {})
    past, now = history(number), time.time()
    progress = wrapper.read_progress(folder / "work") or (past[-1] if past else None)
    fact = {"number": number, "project": task["project"], "task": task, "progress": progress, "left": None, "failed": [],
            "unit": progress["unit"] if progress else "step", "code": ended["code"] if ended else None, "full": bool(ended and ended.get("full"))}
    if ended and "killed" in ended and ended["killed"]:
        fact["state"] = "killed"
    elif ended and ended.get("box"):
        fact.update(state="not started", failed=[box.get("failed", "")])
    elif ended and ended["code"] == 75:
        fact["state"] = "frozen"
    elif ended and ended["code"] == 0:
        fact["failed"] = broken_rules(task, ended, progress, past)
        fact["state"] = "failed a check" if fact["failed"] else "finished"
    elif ended:
        fact["state"] = "crashed"
    elif not active:
        fact["state"] = "unknown"
    else:
        fact["state"] = "running"
        started = (read(folder / "pid.json") or {}).get("started", now)
        recent = [p for p in past if p["time"] >= started]
        gaps = [b["time"] - a["time"] for a, b in zip(recent, recent[1:])]
        limit = max(STUCK_AFTER, 5 * statistics.median(gaps) if gaps else 0)
        silent = now - max(started, progress["time"] if progress else 0)
        if silent > limit:
            fact.update(state="may be stuck", silent=silent)
        fact["left"] = time_left(recent, progress)
        fact["failed"] = not_numbers(task, past)
    return fact


def time_left(recent, progress):
    """Remaining steps, divided by the real speed of the last five minutes. None if nobody can tell."""
    if not progress or not progress["total"]:
        return None
    window = [p for p in recent if p["time"] >= recent[-1]["time"] - 300]
    if len(window) < 2 or window[-1]["step"] <= window[0]["step"]:
        return None
    seconds = window[-1]["time"] - window[0]["time"]
    if seconds <= 0:                                     # the script writes the times, so they can be wrong
        return None
    speed = (window[-1]["step"] - window[0]["step"]) / seconds
    return max(0, progress["total"] - progress["step"]) / speed


# --- the checker: hard rules, never a model -------------------------------------------

def rules(task, name):
    """[(rule, value)] from a list like: - exit_code: 0"""
    return [(rule, value) for line in task.get(name) or [] for rule, value in line.items()]


def not_numbers(task, past):
    wanted = [m for rule, value in rules(task, "done_when") if rule == "no_nan" for m in ([value] if isinstance(value, str) else value)]
    return [f"the {m.replace('_', ' ')} was not a number" for m in wanted
            if any(m in p["nan"] or m in p["metrics"] and not math.isfinite(p["metrics"][m]) for p in past)]


def broken_rules(task, ended, progress, past):
    broken = []
    for rule, value in rules(task, "done_when"):
        if rule == "steps_at_least" and value == "total":
            value = int(progress["total"]) if progress and progress["total"] else 1
        if rule == "exit_code" and ended["code"] != value:
            broken.append(f"the exit code is {ended['code']}")
        elif rule == "file_exists" and not (Path(task["folder"]) / value).exists():
            broken.append(f"the file {value} is missing")
        elif rule == "steps_at_least" and (not progress or progress["step"] < value):
            unit = progress["unit"] if progress else "step"
            broken.append(f"it did only {progress['step'] if progress else 0:,.0f} of {value:,} {unit}s")
    return broken + not_numbers(task, past)


def two_values(name, value, wanted):
    """Both for the ears. With more digits if they would sound the same: 69.996 percent is not 70."""
    for digits in (3, 4, 5, 8):
        said = [spoken_metric(name, one, digits) for one in (value, wanted)]
        if said[0] != said[1]:
            break
    return said[0], said[1].removeprefix(name.replace("_", " ") + " ")


def judge(fact):
    """Finished and good are two answers. Returns sentences."""
    said, metrics = [], (fact["progress"] or {"metrics": {}})["metrics"]
    for rule, value in rules(fact["task"], "good_when"):
        name, goal = value["metric"], rule == "at_least"
        wanted = value["goal" if goal else "baseline"]
        if name not in metrics:
            said.append(f"I can't compare it with the {'goal' if goal else 'baseline'}, because it reported no {name.replace('_', ' ')}.")
        elif not math.isfinite(metrics[name]):
            said.append(f"Its {name.replace('_', ' ')} is not a number, so I can't compare it.")
        elif goal:
            now, then = two_values(name, metrics[name], wanted)
            verdict = "It reached the goal" if metrics[name] >= wanted else "It did not reach the goal"
            said.append(f"{verdict}: {now}, the goal is {then}.")
        else:
            now, then = two_values(name, metrics[name], wanted)
            verdict = "It beat the baseline" if metrics[name] > wanted else "It did not beat the baseline"
            said.append(f"{verdict}: {now} against {then}.")
    odd = []
    for rule, value in rules(fact["task"], "warn_if"):
        if rule == "success_rate_above" and metrics.get("success_rate", 0) > value:
            odd.append(f"the success rate is above {value}, which is almost too good")
        elif rule == "same_env_for_training_and_testing" and value:
            odd.append("it was tested on the same environment that it trained on")
        elif rule == "single_seed" and value and options(fact["task"]["command"]).get("seeds", 1) == 1:
            odd.append("it used only one seed")
    if odd:
        said.append(f"That is worth checking: {' and '.join(odd)}.")
    return said


# --- sentences ---------------------------------------------------------------------------

def count(number, unit):
    """12000, "episode" -> "episode 12,000" """
    return f"{unit} {number:,.0f}"


def duration(seconds):
    if seconds < 90:
        return f"{max(10, round(seconds / 10) * 10):.0f} seconds"
    if seconds < 90 * 60:
        return f"{seconds / 60:.0f} minutes"
    return f"{seconds / 3600:.1f} hours"


def place(fact):
    """Where a run is: "episode 12,000 of 100,000" """
    progress = fact["progress"]
    if not progress:
        return "the very beginning"
    total = f" of {progress['total']:,.0f}" if progress["total"] else ""
    return count(progress["step"], fact["unit"]) + total


def share(fact, step=None):
    """The same for the ears, because a long number takes seconds to say: "72 percent". """
    progress = fact["progress"]
    if not progress or not progress["total"]:
        return place(fact) if step is None else count(step, fact["unit"])
    done = int(100 * (progress["step"] if step is None else step) / progress["total"])
    return f"{min(done, 99) if fact['state'] in ('running', 'may be stuck') else done} percent"


def at(fact, words=" at "):
    """" at 72 percent", or nothing for a plain script: it has no numbers to set and never said how far it is."""
    return "" if not fact["progress"] and not fact["task"].get("numbers") else words + share(fact)


def spoken_metric(name, value, digits=3):
    """"success rate 71.7 percent", "eval reward 0.31" """
    percent = name.endswith("_rate") and name != "learning_rate" and 0 <= value <= 1
    return f"{name.replace('_', ' ')} " + (f"{100 * value:.{digits}g} percent" if percent else f"{value:.{digits}g}")


def exact(fact):
    """One run with all its numbers, for the screen."""
    metrics = "".join(f", {name.replace('_', ' ')} {value:.4g}" for name, value in (fact["progress"] or {"metrics": {}})["metrics"].items())
    step = saved_at(fact)
    return (f"{datetime.datetime.now():%H:%M:%S}  Run {fact['number']} of {fact['project']}, {fact['state']}{': ' + place(fact) if fact['progress'] else ''}{metrics}."
            + (f" Last checkpoint: {count(step, fact['unit'])}." if step is not None else "")
            + (f" Settings: {describe(fact['task']['numbers'])}." if fact["task"].get("numbers") else ""))


def saved_at(fact):
    progress = fact["progress"]
    return progress["saved"] if progress and has_checkpoint(fact["number"]) else None


def has_checkpoint(number):
    """Are the files really there?"""
    folder = JOBS / str(number) / "work/checkpoint"
    return folder.is_dir() and not folder.is_symlink() and any(f.is_file() and not f.is_symlink() and f.suffix != ".new" and f.stat().st_size for f in folder.rglob("*"))


def sentence(fact):
    """One run, for the ears. Every number comes from the files."""
    name, state = f"Run {fact['number']} of {fact['project']}", fact["state"]
    values = [spoken_metric(metric, value) for metric, value in (fact["progress"] or {"metrics": {}})["metrics"].items() if math.isfinite(value)][:3]
    if state in ("running", "may be stuck"):             # the shortest news first, so the voice can start at once
        progress = fact["progress"]
        silent = not at(fact)
        where = f"is {share(fact)} done" if progress and progress["total"] else "is still going" if silent else f"is at {place(fact)}"
        said = [f"Run {fact['number']} {where}."]
        if state == "may be stuck":
            said = [f"Run {fact['number']} may be stuck: nothing new for {duration(fact['silent'])}. It {where}."]
        elif values:
            said.append(f"{', '.join(values)}.".capitalize())
        if state != "may be stuck" and fact["left"] is not None:
            said.append(f"It needs about {duration(fact['left'])} more.")
        elif state != "may be stuck":
            said.append("It doesn't say how far it is, so I can't tell how long it still needs." if silent else "I can't tell yet how long it still needs.")
        if fact["failed"]:
            said.insert(0, f"Something is wrong with run {fact['number']}: {' and '.join(fact['failed'])}.")
        return " ".join(said)
    if state == "finished":
        return " ".join([f"{name} finished.", *judge(fact)])
    if state == "failed a check":
        return f"{name} ended, but it failed a check: {' and '.join(fact['failed'])}."
    if fact["full"] and state in ("crashed", "frozen", "killed"):
        return sentence({**fact, "full": False}) + " I stopped it, because the drive was nearly full."
    if state == "crashed":
        return f"{name} crashed{at(fact)}, with exit code {fact['code']}. The end of its output is on your screen."
    if state == "frozen":
        return f"{name} is frozen{at(fact)}. To go on, say: resume run {fact['number']}."
    if state == "damaged":
        return f"I can't tell you about run {fact['number']}, because its task file is damaged."
    if state == "killed":
        return f"{name} was killed{at(fact)}."
    if state == "not started":
        return f"{name} was not started: {fact['failed'][0]}."
    return f"I don't know how run {fact['number']} of {fact['project']} ended. It is gone and left no exit code.{at(fact, ' Its last sign was at ')}{'.' if at(fact) else ''}"


def more(fact, heard):
    """What the owner asks about a run besides its state: when, how long, its settings, its checkpoint. All from its files."""
    folder, said = JOBS / str(fact["number"]), []
    asks = lambda words: re.search(rf"\b(?:{words})\b", heard, re.IGNORECASE)
    started, ended = (read(folder / name, {}).get(key) for name, key in (("pid.json", "started"), ("exit.json", "time")))
    resumed = started and any(p["time"] < started for p in history(fact["number"])[:1])
    day = lambda moment: f"{datetime.datetime.fromtimestamp(moment):%-d %B at %H:%M}"
    if started and asks("when|what time|(?:what|which) (?:day|date)|ago|today|yesterday"):
        said.append(f"It {'was last started' if resumed else 'started'} on {day(started)}{f' and ended on {day(ended)}' if ended else ''}.")
    if started and ended and asks("how long|duration|takes?|took"):
        said.append(f"{'Its last part' if resumed else 'It'} took {'less than 10 seconds' if ended - started < 10 else 'about ' + duration(ended - started)}.")
    if fact["task"].get("numbers") and asks("episodes?|seeds?|agents|steps?|settings?|parameters?"):
        said.append(f"Its settings: {describe(fact['task']['numbers'])}.")
    if asks("checkpoints?|saved?"):
        step = saved_at(fact)
        said.append(f"Its last checkpoint is from {count(step, fact['unit'])}." if step is not None else "It has no checkpoint.")
    return " ".join(said)


def last_output(number, lines=15, most=4000):
    """The end of what a run printed, for the screen."""
    return output_end(number, lines, most)[1]


def output_end(number, lines, most):
    """(number of its first line, the last lines) of what a run printed."""
    try:
        with open(JOBS / str(number) / "output.log", "rb") as file:
            size = os.path.getsize(file.name)
            before = file.read(max(0, size - most)).count(b"\n")
            end = file.read(most).decode(errors="replace").split("\n")
    except OSError:
        return 1, ""
    end = end[:-1] if end[-1] == "" else end
    return before + max(0, len(end) - lines) + 1, "\n".join(end[-lines:])


# --- which runs -----------------------------------------------------------------------------

def going():
    """Facts of the runs that are alive. Usually one or none."""
    alive = [n for n in numbers() if not (JOBS / str(n) / "exit.json").exists() and is_active(n)]
    return [fact for fact in map(facts, alive) if fact["state"] in ("running", "may be stuck")]


def news():
    """Runs that ended without the owner knowing it, failures first. Also one that the PC froze when it shut down."""
    found = []
    for number in numbers():
        if not (JOBS / str(number) / "told").exists():
            fact = facts(number)
            if fact["state"] in ENDED | {"frozen"}:
                found.append(fact)
    return sorted(found, key=lambda fact: fact["state"] in ("finished", "frozen"))


def watched():
    """Runs whose end the owner wants to hear, and that he hasn't heard yet."""
    return [n for n in numbers() if (JOBS / str(n) / "tell").exists() and not (JOBS / str(n) / "told").exists()]


def fresh():
    """Runs in their first seconds, and those that crashed in them: the owner just ordered them, so he hears it at once."""
    found = []
    for number in numbers():
        started = (read(JOBS / str(number) / "pid.json") or {}).get("started")
        if started and not (JOBS / str(number) / "told").exists():
            ended = read(JOBS / str(number) / "exit.json")
            if (ended or {"time": time.time()})["time"] - started <= EARLY and not (ended and (ended["code"] in (0, 75) or ended.get("killed"))):
                found.append(number)
    return found


def last_numbers(project):
    """The numbers of the project's last run, like {"episodes": 50000}."""
    for number in reversed(numbers()):
        task = read_task(number)
        if task and task["project"] == project and task.get("numbers") and not (read(JOBS / str(number) / "box.json") or {}).get("failed"):
            return task["numbers"]
    return {}


def watch(number):
    """The owner said: tell me when it is finished. A file, so it is still known after a restart."""
    (JOBS / str(number) / "tell").touch()


def mark_told(number):
    (JOBS / str(number) / "told").touch()


def close(number):
    """The owner stopped it to start another one: Jarvis doesn't bring it up again by himself. It can still go on, and then it isn't closed any more."""
    (JOBS / str(number) / "closed").touch()


def is_closed(number):
    return (JOBS / str(number) / "closed").exists()


# --- the project's task.yaml ------------------------------------------------------------------

def load_task(folder):
    """The project's task.yaml, checked. Raises Refused."""
    try:
        with open(os.open(folder / "task.yaml", os.O_RDONLY | os.O_NOFOLLOW)) as file:
            task = yaml.safe_load(file)
        if (folder / "task.yaml").stat().st_size == 0:   # the wrapper makes an empty one (make_missing)
            raise FileNotFoundError
    except FileNotFoundError:
        raise Refused(f"I don't know how to start {folder.name}. It has no task dot yaml yet.") from None
    except (OSError, ValueError, RecursionError, yaml.YAMLError):
        raise Refused(f"I can't read the task dot yaml of {folder.name}.") from None
    if not isinstance(task, dict) or not isinstance(task.get("command"), str) or not task["command"].strip():
        raise Refused(f"The task dot yaml of {folder.name} has no command.")
    check_targets(task)
    for name, known in (("done_when", DONE_RULES), ("good_when", GOOD_RULES), ("warn_if", WARN_RULES)):
        lines = task.get(name) or []
        if not isinstance(lines, list) or not all(isinstance(line, dict) for line in lines):
            raise Refused(f"In the task dot yaml of {folder.name}, {name.replace('_', ' ')} must be a list of rules.")
        for rule, _ in rules(task, name):
            if rule not in known:
                raise Refused(f"I don't know the rule {rule.replace('_', ' ')} in the task dot yaml of {folder.name}.")
    for rule, value in rules(task, "good_when"):
        if not isinstance(value, dict) or not isinstance(value.get("metric"), str) or type(value.get("goal" if rule == "at_least" else "baseline")) not in (int, float):
            raise Refused(f"In the task dot yaml of {folder.name}, {rule.replace('_', ' ')} needs a metric and a number, like 0.7 for 70 percent.")
    return task


def check_targets(task):
    """Only addresses inside the box. Everything else is refused, whoever wrote it."""
    targets = task.get("targets") or []
    for target in targets if isinstance(targets, list) else [targets]:
        try:
            network = ipaddress.ip_network(str(target), strict=False)
            inside = network.is_loopback and network.version == 4 and network.subnet_of(ipaddress.ip_network("127.0.0.0/8")) or str(network) == "::1/128"
        except ValueError:
            inside = False
        if not inside:
            raise Refused(f"I refuse to start this. The target {target} is not inside the box. For now, targets may only be loopback addresses, like 127.0.10.1.")


def options(command):
    """{name: number} for every "--name number" in the command."""
    parts = shlex.split(command) if isinstance(command, str) else command
    found = {}
    for part, value in zip(parts, [*parts[1:], ""]):
        name, equals, inside = part.partition("=")
        value = inside if equals else value
        if name.startswith("--"):
            try:
                found[name[2:]] = float(value) if "." in value or "e" in value.lower() else int(value)
            except ValueError:
                pass
    return found


def with_option(parts, name, value):
    """The command with another number behind --name."""
    parts = list(parts)
    for i, part in enumerate(parts):
        if part == f"--{name}":
            parts[i + 1] = str(value)
        elif part.startswith(f"--{name}="):
            parts[i] = f"--{name}={value}"
    return parts


def config_numbers(folder, parts):
    """(file name, {name: number}) of the config file that the command uses, if there is one."""
    for part in parts:
        for piece in (part, part.partition("=")[2]):
            path = folder / piece
            if piece.endswith((".yaml", ".yml", ".json")) and path.is_file() and path.resolve().is_relative_to(folder.resolve()):
                try:
                    data = yaml.safe_load(path.read_text())          # JSON is YAML too
                except (OSError, ValueError, RecursionError, yaml.YAMLError):
                    raise Refused(f"I can't read the config {piece}.") from None
                return piece, dict(flat(data))
    return None, {}


def flat(data):
    for name, value in (data.items() if isinstance(data, dict) else ()):
        if isinstance(value, dict):
            yield from flat(value)
        elif type(value) in (int, float):
            yield str(name), value


def spoken_numbers(found):
    """{"episodes": 20000, "seed": 7} -> "20,000 episodes, seed 7" """
    words = []
    for name, value in found.items():
        name = name.replace("-", " ").replace("_", " ")
        words.append(f"{value:,} {name}" if name.endswith("s") else f"{name} {value:,}" if value >= 10_000 else f"{name} {value}")
    return ", ".join(words)


def describe(found):
    """The numbers of a run for the ears. "--seeds 10 --first-seed 7" are 10 agents with the seeds 7 to 16."""
    if "seeds" not in found or "first-seed" not in found:
        return spoken_numbers(found)
    agents, first = found["seeds"], found["first-seed"]
    who = f"only seed {first}" if agents == 1 else f"{agents} agents, seeds {first} to {first + agents - 1}"
    return ", ".join(part for part in (spoken_numbers({n: v for n, v in found.items() if n not in ("seeds", "first-seed")}), who) if part)


def nearly(word, names):
    """The option that sounds almost like the word: "epsodes" -> episodes. None if nothing is close."""
    parts = {part: name for name in names for part in name.lower().replace("_", "-").split("-") if len(part) > 3}
    close = difflib.get_close_matches(word, parts, 1, 0.75)
    return (parts[close[0]], close[0]) if close else None


def matching(word, names):
    """The option the owner means with one word: exactly ("seed" in first-seed), or singular for plural ("episode")."""
    if word in names:
        return word
    if word in ("agent", "agents") and "seeds" in names:
        return "seeds"                                   # rl-lab: --seeds is the number of agents
    parts = {name: name.lower().replace("_", "-").split("-") for name in names}
    for same in (lambda part: part == word, lambda part: part.rstrip("s") == word.rstrip("s")):
        found = [name for name in names if any(map(same, parts[name]))]
        if len(found) == 1:
            return found[0]
    return None


def plan(folder, said):
    """What would start, with the owner's numbers in it. said: [(number, [words next to it])].

    Returns (task, mismatch, found). mismatch is text if the config file has another number than the owner said.
    found: "bound" is {option: the owner's number}, "took" says which unclear words were taken for an option.
    """
    task = load_task(folder)
    try:
        parts = shlex.split(task["command"])
    except ValueError:
        raise Refused(f"I can't read the command in the task dot yaml of {folder.name}.") from None
    file, config = config_numbers(folder, parts)
    mismatch, bound, took = [], {}, []
    for value, words in said:
        names = [*options(parts), *config]
        name = next(filter(None, (matching(word, names) for word in words)), None)
        if not name:
            word, close = next(((word, near) for word in words if (near := nearly(word, names))), (None, None))
            if close:
                name = close[0]
                took.append(f"I took {word} as {close[1]}.")
        if name in options(parts):
            parts = with_option(parts, name, value)
        elif name:
            if config[name] != value:
                mismatch.append(f"You said {value:,} {name}, but {file} says {config[name]:,}.")
        elif value in bound.values():
            continue                                     # "seed 7. Lock it at 7."
        if name:
            bound[name] = value
        else:
            known = describe({**config, **options(parts)})
            raise Refused(f"I can't set {value:,} {words[0] if words else ''}".rstrip() + f" for {folder.name}. "
                          + (f"Its numbers are: {known}." if known else "Its command has no numbers."))
    return {**task, "command": parts, "numbers": {**config, **options(parts)}}, " ".join(mismatch), {"bound": bound, "took": " ".join(took)}


# --- actions -------------------------------------------------------------------------------------

def new_number():
    JOBS.mkdir(exist_ok=True, mode=0o700)
    while True:
        number = max(numbers(), default=0) + 1
        try:
            (JOBS / str(number)).mkdir()
            return number
        except FileExistsError:
            pass


def start(folder, task):
    """Start one run in the box. Returns what Jarvis says. Raises Refused."""
    check_targets(task)
    alive = going()
    if alive:
        raise Refused(f"Run {alive[0]['number']} of {alive[0]['project']} is still going, and I do one run at a time.")
    ready_to_start(folder)
    for rule, value in rules(task, "done_when"):
        if rule == "file_exists" and "{id}" not in value and (folder / value).exists():
            raise Refused(f"{value} is already there from an earlier run, and this one would overwrite it. Move it away first, or put the run's number in the name.")
    number = new_number()
    job = JOBS / str(number)
    fill = lambda text: text.replace("{id}", str(number)) if isinstance(text, str) else text
    task = {"id": number, "project": folder.name, "folder": str(folder), **task, "command": [fill(part) for part in task["command"]],
            "done_when": [{rule: fill(value) for rule, value in line.items()} for line in task.get("done_when") or [{"exit_code": 0}]]}
    (job / "work").mkdir()
    (job / "task.yaml").write_text(yaml.safe_dump(task, sort_keys=False))
    launch(number)
    found = task.get("numbers") or {}
    seed = "" if "numbers" not in task or any("seed" in name for name in found) else " No seed is set, so you can't repeat it exactly."
    return f"Starting run {number} of {folder.name}{': ' + describe(found) if found else ''}.{seed}"


def ready_to_start(folder):
    if manager("systemctl", "--user", "show-environment").returncode:
        raise Refused("I can't start runs now: my service manager is not there. In a terminal, type: sudo loginctl enable-linger jarvis.")
    if not shutil.which("bwrap"):
        raise Refused("I can't start runs: the program bwrap is missing, and without the box there is no run.")
    if shutil.disk_usage(JOBS.parent).free < DISK_FREE:
        raise Refused("I won't start a run: less than 5 gigabytes are free on the drive.")
    if not (folder / ".git").exists():                   # the box makes .git read-only, but only if there is one
        subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True)


def launch(number):
    """Start the wrapper in its own unit and wait until the box has passed its check."""
    job = JOBS / str(number)
    for name in ("box.json", "exit.json", "pid.json", "told", "closed"):
        (job / name).unlink(missing_ok=True)
    done = manager("systemd-run", "--user", "--collect", "--quiet", f"--unit={UNIT}{number}",
                   *[part for limit in LIMITS for part in ("-p", limit)],
                   str(models.ROOT / "venv/bin/python"), str(models.APP / "wrapper.py"), str(job))
    if done.returncode:
        print("systemd-run failed:", done.stderr, flush=True)
        mark_told(number)
        raise Refused("My service manager did not start the run. The reason is in my log.")
    end = time.time() + 15
    while time.time() < end:
        box = read(job / "box.json")
        if box:
            if "failed" in box:
                mark_told(number)
                raise Refused(f"I did not start the run, because the box is not closed: {box['failed']}.")
            return
        time.sleep(0.05)
    send(number, "INT")
    mark_told(number)
    raise Refused("I did not start the run: the check of the box gave no answer.")


def wait(condition, seconds=None):
    end = time.time() + (seconds or PATIENCE)
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.1)
    return False


def save(number):
    """Save a checkpoint and go on. The step it saved, or None. It looks at the files, not only at what the script says."""
    began, asked = time.time(), 0

    def saved():
        nonlocal asked
        if time.time() - asked > 3:                      # a script that is still loading can miss the first signal
            asked = time.time()
            send(number, "USR1")
        progress = wrapper.read_progress(JOBS / str(number) / "work")
        return (progress and progress["saved"] is not None and progress["time"] >= began and has_checkpoint(number)
                and newest(number) >= began - 1) or (JOBS / str(number) / "exit.json").exists()
    wait(saved)
    fact = facts(number)
    return saved_at(fact) if newest(number) >= began - 1 else None


def newest(number):
    folder = JOBS / str(number) / "work/checkpoint"
    return max((f.stat().st_mtime for f in folder.rglob("*") if f.is_file()), default=0) if folder.is_dir() and not folder.is_symlink() else 0


def freeze(number):
    """Save, stop, and be ready to go on later. Returns what Jarvis says."""
    send(number, "TERM")
    exited = wait(lambda: (JOBS / str(number) / "exit.json").exists() and not is_active(number))
    fact = facts(number)
    if not exited:
        return f"I asked run {number} to save and stop, but it is still busy. Ask me for the status in a minute."
    mark_told(number)
    if fact["state"] != "frozen":                        # it ended by itself in the same moment, or crashed while saving
        return sentence(fact)
    if not has_checkpoint(number):
        return f"Run {number} stopped, but I can't find its checkpoint. That should not happen."
    return f"Run {number} of {fact['project']} is saved and frozen{at(fact)}. To go on, say: resume run {number}."


def kill(number):
    """Only after the owner's "yes stop"."""
    send(number, "INT")
    if not wait(lambda: not is_active(number), 15):
        return f"Run {number} is still there. I could not kill it."
    mark_told(number)
    fact = facts(number)
    return f"Run {number} is killed." if fact["state"] == "killed" else sentence(fact)


def can_resume(number):
    """The facts of a run that can go on. Raises Refused."""
    fact = facts(number)
    alive = going()
    if alive:
        same = alive[0]["number"] == number
        raise Refused(f"Run {number} is already going." if same else f"Run {alive[0]['number']} is still going, and I do one run at a time.")
    if fact["state"] in ("finished", "failed a check"):
        raise Refused(f"Run {number} already ended, so there is nothing to go on with.")
    if not has_checkpoint(number):
        raise Refused(f"Run {number} has no checkpoint, so I can't go on with it.")
    return fact


def resume(number):
    fact = can_resume(number)
    folder = Path(fact["task"]["folder"])
    check_targets(fact["task"])
    ready_to_start(folder)
    launch(number)
    step = saved_at(fact)
    return f"Run {number} of {fact['project']} goes on" + (f" from {share(fact, step)}." if step is not None else " from its last checkpoint.")


def note(fact):
    """Where a run stands, for the project's notes."""
    how = {"frozen": f"It is frozen. To go on: resume run {fact['number']}."}.get(fact["state"], "It was still running then. If it stopped: resume run " + f"{fact['number']}.")
    step = saved_at(fact)
    metrics = ", ".join(f"{name} {value:.3g}" for name, value in (fact["progress"] or {"metrics": {}})["metrics"].items())
    return f"{datetime.datetime.now():%H:%M} run {fact['number']} is saved{'' if step is None else ' at ' + count(step, fact['unit'])}{', now at ' + place(fact) if fact['progress'] else ''}{', ' + metrics if metrics else ''}. {how}"
