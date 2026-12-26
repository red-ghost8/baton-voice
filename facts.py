"""Questions about the owner's runs, files, models and the time. Code answers them from the files, or says "I don't know".

The small model makes things up, so it never sees such a question: brain.py asks answer() first. What the model says
to all other sentences goes through made_up(), in case it talks about these things anyway. Everything here only reads.
"""
import datetime
import json
import re

import yaml

import brain
import claude
import models
import orders
import runs
from replies import RUN_CLAIM

QUESTION = re.compile(rf"(?>{orders.POLITE})(?:(?:what|whats|how|which|when|where|who|whose|why|is|are|was|were|did|does|do (?:you|we|i|they|my|our|any)|has|have|had|will|any|anything|about|explain|describe|compare|"
                      r"(?:tell|show|give|remind) me|i (?:want|need|would like|'d like) to know)\b"
                      r"|(?!(?:write|make|take|add|note|remember|remind|ask|tell|let|save|store|put|create|read|open|delete|remove|erase|never|always|from now on|don't|do not|call|change|edit|set|rename|move|copy|start|stop|freeze|resume|kill|pause)\b).*\?\W*$)", re.IGNORECASE)
# "What is a policy?", "what if ...": about the world, not about his things
GENERAL = re.compile(r"\b(?:if|whenever|means?|usually|generally|in general|normally|difference between|should i|why do|how (?:do|can|could|should) (?:i|you|we|agents?|rewards?))\b"
                     r"|\bwhen (?:a|an|the (?:reward|agent|policy))\b|^\W*what(?:'s| is) [\w-]+\W*$|^\W*(?:\w+\W+){0,2}?what(?:'s| is| are| does)(?: an?\b| [\w-]+s\W*$)", re.IGNORECASE)
TO_OTHERS = re.compile(rf"(?>{orders.POLITE})(?:ask|let (?!me (?:know|hear|see)\b)|have (?!(?:i|we|you|they|any|the)\b)|tell (?!me\b))", re.IGNORECASE)
OPINION = re.compile(r"\b(?:think|thinks|say|says|know|knows|believe|opinion|recommends?|suggests?|explain|checks?|fix)\b", re.IGNORECASE)

# Runs. Whisper also writes "Ron 4", and "run for" at the end of a sentence.
NUMBER = "|".join([r"\d+", *orders.WORDS])
MISHEARD = {"won": 1, "to": 2, "too": 2, "tree": 3, "free": 3, "for": 4, "fore": 4, "sex": 6, "ate": 8}
MISHEARD_RUN = re.compile(rf"(?<!it )(?<!they )(?<!that )(?<!going to )\b(?:run|ron|rum|job)\W+(?:number\W+)?({'|'.join(MISHEARD)})(?=\W*$|\W+(?:go|goes|do|doing|finish|finished|crash|crashed|stop|stopped|end|ended|work)\b)", re.IGNORECASE)
RON = re.compile(rf"\b(?:ron|rum|rung|runs|experiment)(?: number)?\W+({NUMBER})\b", re.IGNORECASE)
MORE_RUNS = re.compile(rf"\bruns?\W+(?:{NUMBER})\W+(?:(?:and|or|with|versus|vs|than|to)\W+)+(?:run\W+)?({NUMBER})\b(?!\W+(?:episodes?|steps?|seeds?|agents?))", re.IGNORECASE)
ORDINALS = {word: number for number, word in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1)}
NTH_RUN = re.compile(rf"\b(?:({'|'.join(ORDINALS)})|(\d+)(?:st|nd|rd|th))\W+(?:run|job)\b", re.IGNORECASE)
OWN = r"(?:my|our|the|this|that|these|those|last|latest|current|previous|any|which|what|how many|all|newest|old|other|crashed|frozen)"
A_RUN = re.compile(rf"\b{OWN}\W+(?:[\w-]+\W+){{0,2}}?(?:runs?|jobs?|trainings?|experiments?)\b(?!\W+(?:script|file|loop|data)\b)|\b(?:my|our) (?:\w+ )?(?:agent|reward)\b"
                   r"|\bdid run\b|\banything (?:is )?(?:still |new )?(?:running|crash\w*|fail\w*|finish\w*|done)\b|^\W*what happened\W*$|^\W*(?:is )?everything (?:okay|ok|all ?right|fine)\W*$|^\W*(?:are there )?any (?:problems|issues|errors)\b", re.IGNORECASE)
# "Which run is frozen?", "How many runs crashed?", "Is there something to continue?"
STATES = [("frozen", re.compile(r"\bfrozen\b|\b(?:something|anything|any run|which run)\b.*\b(?:continue|resume)\b", re.IGNORECASE)), ("crashed", re.compile(r"\bcrash\w*\b", re.IGNORECASE)),
          ("finished", re.compile(r"\bfinished\b", re.IGNORECASE)), ("killed", re.compile(r"\bkilled\b", re.IGNORECASE))]
WHICH = re.compile(r"\b(?:which|how many|any|a frozen|there|something|anything|runs)\b", re.IGNORECASE)
# Nobody has written code for these, and the last run would be a wrong answer.
COMPARES = re.compile(r"\b(?:best|better|worst|longest|shortest|fastest|slowest|highest|lowest|average|previous|second to last|before (?:that|the last)|any run reach)\b.*\b(?:runs?|one|rate|score)\b|\bfastest model\b"
                      r"|\bruns?\b.*\b(?:the best|the worst|longest|shortest|fastest|slowest|highest|lowest|better|previous|before (?:that|the last))\b", re.IGNORECASE)
# A project's name alone is no question about a run: "Why is FrozenLake slippery?"
HOW_IT_WENT = re.compile(r"\b(?:did|does it|was|were|went|going|go|doing|finish\w*|status|trained|training|results?|my|last|crash\w*|still|ready|done|new)\b|^\W*how(?:'s| is| are) (?:[\w-]+ ?){1,3}\W*$", re.IGNORECASE)
# "I wonder how run 4 did", "Summarize run 4", "Run 4 status": no question, but only the files know the answer
NO_STATEMENT = re.compile(rf"(?>{orders.POLITE})(?:write|make|take|add|note|remember|remind|ask|tell (?!me\b)|let (?!me (?:know|hear|see)\b)|save|store|put|create|read (?!me\b)|open|delete|remove|erase|never|always|from now on"
                          r"|don't (?!you\b)|do not|call|change|edit|set|rename|move|copy|start|stop|freeze|resume|kill|pause|if|when)\b", re.IGNORECASE)
# After an answer about a run, the model may not add anything about how it went.
ABOUT_RESULTS = re.compile(r"\b(?:success|percent|rewards?|goal|baseline|best|seeds?|episodes?|steps?|checkpoints?|log|learned|learns|trained|won|wins?|memory|crash\w*|finish\w*|well|faster|slower|I am sure|I'm sure)\b|%", re.IGNORECASE)
INTERNET = re.compile(r"\b(?:do|are|can|did|have) you\b.*\b(?:internet|online)\b", re.IGNORECASE)
CLAUDE_COUNT = re.compile(r"\bhow (?:many|much|often)\b.*\bclaude\b", re.IGNORECASE)
CHECKPOINTS = re.compile(r"\bwhere\b.*\bcheckpoints?\b", re.IGNORECASE)
HOW_LONG_WE = re.compile(r"\bhow long have (?:we|you|i) been\b", re.IGNORECASE)
# "Did it beat the baseline?": how a run did, without the word run
RESULT = re.compile(r"^(?=.*\b(?:it|that|this|they|the|we|i)\b)(?=.*\b(?:did|was|were|has|have|had|is|are|how many|how much)\b)"
                    r".*\b(?:success rate|episodes?|checkpoints?|baseline|goal|score|crash\w*|finish\w*|exit code|rewards?(?! function))\b", re.IGNORECASE)
SHORT = 9                # words: "And how long did it take?" right after an answer about a run is about that run

# The rest
MODEL_NOW = re.compile(r"\b(?:gpu|vram|graphics (?:card|memory)|loaded)\b|\b(?:what|which) (?:llm|model)s? (?:is|are) (?:\w+ )?(?:running|on|active|working|in memory)\b", re.IGNORECASE)
NO_MODEL_NOW = re.compile(r"\b(?:why|needs?|best|faster|explain|happens when)\b", re.IGNORECASE)
MODEL_YOU = re.compile(r"\b(?:what|which) (?:llm|model|ai) (?:are you|do you (?:use|run)|is (?:this|behind))|\bare you (?:chat ?gpt|gpt|claude|gemini|qwen|a model)\b", re.IGNORECASE)
MODEL_LIST = re.compile(r"\b(?:what|which|how many) (?:other )?(?:llm|model|helper)s\b", re.IGNORECASE)
MODEL_SAID = re.compile(r"\bwhat did (?:the )?(?P<who>[\w-]+(?: tutor)?) (?:just )?(?:say|answer|write|tell me)\b", re.IGNORECASE)
FILES = re.compile(r"\b(?:files?(?! (?:permissions?|descriptors?|systems?|formats?|types?)\b)|scripts?|folders?|projects?|config|my code|the code|trash)\b|\b(?:my|the|our) (?:\w+ )?notes\b", re.IGNORECASE)
DELETED = re.compile(r"\bdid (?:you|we|i)\b.*\b(?:delete|remove|erase|throw away)\b|\btrash\b", re.IGNORECASE)
CLOCK = re.compile(r"\b(?:what time|the time|time is it|(?:the|what|which|today's) date|(?:what|which) (?:day|month|year|week)|how late|today|tonight|tomorrow|yesterday)\b(?! (?:complexity|series|steps?|limit))"
                   r"|\bhow (?:many|long)\b.*\b(?:until|till)\b", re.IGNORECASE)
ONLY_NOW = re.compile(r"\b(?:tomorrow|yesterday|until|till|did|was|were|will|weather|news|happen\w*|next|last|ago)\b", re.IGNORECASE)
WORDS_OF_HIS = re.compile(r"\b(?:my|our|this pc|left|free|currently|right now|installed|(?:do|did|have) (?:i|we)|(?:i|we) (?:have|had|did)|did you|have you|that one|this one|the one)\b", re.IGNORECASE)
CLAIM = re.compile(r"\b(?:run|job) (?:number )?\d+\b|\bit(?:'s| is| was) \d{1,2}(?::\d\d| o'clock)|\bit (?:has |have )?(?:already )?(?:finished|crashed|failed|beat|reached|stopped|ended)\b"
                   r"|\b(?:your|the) (?:file|script|config|run|training) (?:has|is|was|contains|needs|finished|crashed)\b", re.IGNORECASE)
AMOUNT = re.compile(rf"\d+(?:[.,:]\d+)*|\b(?:{'|'.join(orders.WORDS)}|thousand|million|billion)\b", re.IGNORECASE)
NOT_KNOWN = "I don't know that."


def answer(jarvis, heard):
    """(action, what Jarvis says) if this is a question that only the files can answer. None if it is something else."""
    if TO_OTHERS.match(heard) or not QUESTION.match(heard) and (NO_STATEMENT.match(heard) or orders.run_number(heard) is None or jarvis.model_waits()):
        return None
    names = {alias.lower(): worker for worker in jarvis.workers.values() for alias in worker.heard_as}
    named = list(dict.fromkeys(worker for alias, worker in names.items() if re.search(rf"\b{re.escape(alias)}\b", heard, re.IGNORECASE)))
    if (named or re.search(r"\bclaude\b", heard, re.IGNORECASE)) and OPINION.search(heard) and not MODEL_SAID.search(heard):
        return None                                      # "What does Qwen think about run 4?" is for Qwen
    general, numbers = GENERAL.search(heard), run_numbers(heard)
    if numbers and not QUESTION.match(heard) and general:
        return None                                      # "If run 4 is good, I'll be happy"
    said = MODEL_SAID.search(heard)
    if numbers:
        return "status", about_runs(jarvis, heard, numbers)
    if INTERNET.search(heard):
        return "answer", "Only a question for Claude leaves this PC, and only if you order it or say yes. Everything else stays here."
    if CLAUDE_COUNT.search(heard):
        today = len(list(claude.COPIES.glob(f"{datetime.date.today()}*.txt")))
        return "answer", f"Today I sent {today} question{'' if today == 1 else 's'} to Claude. The most is {claude.MOST_A_DAY} a day, and there is a copy of each in my log."
    if CHECKPOINTS.search(heard) and not general:
        return "answer", "Each run keeps its checkpoint in its own folder with my jobs, not in the project."
    if HOW_LONG_WE.search(heard) or COMPARES.search(heard) and not general:
        return "answer", NOT_KNOWN
    if DELETED.search(heard) and not general:
        count = sum(path.is_file() for path in brain.TRASH.rglob("*"))
        return "answer", f"I never delete a file without your yes. In the trash folder {'is 1 file' if count == 1 else f'are {count} files'}."
    if said and said["who"].lower() in names:
        worker = names[said["who"].lower()]
        last = jarvis.desk.exchanges.get(worker.key)
        return "answer", f"{worker.name} said: {last['spoken']}" if last else f"{worker.name[0].upper()}{worker.name[1:]} has not answered anything yet."
    if MODEL_YOU.search(heard):
        return "answer", f"My own model is {model_file('jarvis')}. It runs on your PC."
    if MODEL_LIST.search(heard) and not MODEL_NOW.search(heard) and not general:
        return "who", jarvis.who({}, heard)
    own = [worker for worker in named if worker.key == worker.model]
    if own:
        return "answer", " ".join(map(about_model, own))
    if MODEL_NOW.search(heard) and not general and not NO_MODEL_NOW.search(heard):
        return "status", jarvis.status({}, "loaded")
    if general:
        return None
    if names_a_file(jarvis, heard) or FILES.search(heard) and not A_RUN.search(heard):
        return "answer", about_files(jarvis, heard)
    state = WHICH.search(heard) and next((state for state, words in STATES if words.search(heard)), None)
    if state and (A_RUN.search(heard) or re.search(r"\bruns?\b", heard, re.IGNORECASE) or state == "frozen"):
        return "status", runs_that(state)
    if A_RUN.search(heard) or RESULT.search(heard) or jarvis.named_project(heard) and HOW_IT_WENT.search(heard):
        return "status", about_runs(jarvis, heard, jarvis.spoke_of_runs() if not A_RUN.search(heard) else [])
    if jarvis.spoke_of_runs() and len(heard.split()) <= SHORT and not CLOCK.search(heard) and (len(heard.split()) <= 3 or re.search(r"\b(?:it|that|this|its|they)\b", heard, re.IGNORECASE)):
        return "status", about_runs(jarvis, heard, jarvis.spoke_of_runs())
    if CLOCK.search(heard):
        now = f"{datetime.datetime.now():%A %-d %B %Y, %H:%M}."
        return "answer", f"{NOT_KNOWN} My clock says: {now}" if ONLY_NOW.search(heard) else f"It is {now}"
    return None


def is_for_code(heard):
    """In a talk with a helper: a question that he can't know the answer to."""
    return bool(QUESTION.match(heard) and not TO_OTHERS.match(heard) and not GENERAL.search(heard)
                and (run_numbers(heard) or A_RUN.search(heard) or MODEL_NOW.search(heard) and not NO_MODEL_NOW.search(heard) or MODEL_LIST.search(heard) or re.search(r"\bwhat(?:'s| is)? (?:the )?(?:time|date)\b", heard, re.IGNORECASE)))


# a web address can come from a text that somebody else wrote, so never out loud, unless the owner said it first
ADDRESS = re.compile(r"https?://\S+|\bwww\.\S+", re.IGNORECASE)


def made_up(jarvis, say, heard):
    """Does the model's answer claim something that it can't know? A number counts as known if it was said in this talk."""
    if any(found.lower() not in heard.lower() for found in ADDRESS.findall(say)):
        return True
    if (orders.run_number(heard) is not None or jarvis.spoke_of_runs()) and not GENERAL.search(heard) and ABOUT_RESULTS.search(say):
        return True
    if CLAIM.search(say) and not GENERAL.search(heard) or RUN_CLAIM.search(say) and WORDS_OF_HIS.search(heard):
        return True
    known = " ".join([heard, *jarvis.wishes(), *(turn["user"] + turn["assistant"] for turn in jarvis.turns)]).lower()
    return bool(WORDS_OF_HIS.search(heard)) and any(number.lower() not in known for number in AMOUNT.findall(say))


# --- runs ----------------------------------------------------------------------------------

def run_numbers(heard):
    """[4] for "run 4", "Ron 4", "the fourth run" and "run for?". [2, 3] for "run 2 or run 3"."""
    first, ron, wrong, nth = orders.run_number(heard), RON.search(heard), MISHEARD_RUN.search(heard), NTH_RUN.search(heard)
    value = lambda word: int(word) if word.isdigit() else orders.WORDS[word.lower()]
    if first is None and ron:
        first = value(ron[1])
    if first is None and nth:
        first = int(nth[2]) if nth[2] else ORDINALS[nth[1].lower()]
    if first is None and wrong and not re.search(r"\bhow long\b", heard, re.IGNORECASE):
        first = MISHEARD[wrong[1].lower()]
    more, many = MORE_RUNS.search(heard), re.search(r"\bruns\W+(\d+(?:(?:\W+and\W+|\s*,\s*)\d+)+)\b", heard, re.IGNORECASE)
    every = [int(n) for n in [*re.findall(r"\d+", many[1] if many else ""), *re.findall(r"\brun (\d+)\b(?!\W+(?:episodes?|steps?|seeds?|agents?))", heard, re.IGNORECASE)]]
    return [] if first is None else list(dict.fromkeys([first, *([value(more[1])] if more else []), *every]))


def runs_that(state):
    """The numbers of the runs that are frozen, or that crashed."""
    found = [str(number) for number in runs.numbers() if runs.facts(number)["state"] in ((state, "failed a check") if state == "finished" else (state,))]
    was = "is frozen" if state == "frozen" else "was killed" if state == "killed" else state
    many = was.replace("is ", "are ").replace("was ", "were ")
    if not found:
        return f"No run {was}."
    if len(found) == 1:
        return f"Run {found[0]} {was}." + (f" To go on, say: resume run {found[0]}." if state == "frozen" else "")
    return f"{len(found)} runs {many}: {', '.join(found[:-1])} and {found[-1]}."


def about_runs(jarvis, heard, numbers):
    known = runs.numbers()
    if any(number not in known for number in numbers):
        return jarvis.unknown_run()
    count = f"There are {len(known)} runs. " if re.search(r"\b(?:runs|jobs|trainings|experiments)\b", heard, re.IGNORECASE) and len(known) > 1 and not numbers else ""
    found, jarvis.told_about = [runs.facts(number) for number in numbers], []
    say = jarvis.tell(found) if found else jarvis.run_status(heard)
    found = found or jarvis.told_about
    if re.search(r"\b(?:output|log|print\w*|errors?)\b", heard, re.IGNORECASE) and found:
        jarvis.screen += "".join(f"\n\nThe end of the output of run {fact['number']}:\n\n{claude.tidy_text(runs.last_output(fact['number']))}" for fact in found)
        say = [*say, "The end of its output is on your screen."] if "output" not in " ".join(say) else say
    more = [runs.more(fact, heard) for fact in found]
    return count + " ".join(part for pair in zip(say, [*more, *[""] * len(say)]) for part in pair if part)


# --- models and files ------------------------------------------------------------------------------

def model_file(key):
    """The name of the model's file, from the command that starts it."""
    command = yaml.safe_load((models.APP / "llama-swap.yaml").read_text())["models"][key]["cmd"]
    return re.search(r"([^/\s]+)\.gguf", command)[1]


def about_model(worker):
    size = json.loads((models.APP / "measured.json").read_text())[worker.model]["mib"] / 1024
    now = "is" if worker.model in models.running() else "is not"
    return f"{worker.name}: {worker.about} Its file is {model_file(worker.model)}. It needs {size:.1f} gigabytes of GPU memory, and it {now} loaded now."


def names_a_file(jarvis, heard):
    try:
        return bool(brain.FILE_NAME.search(heard) or jarvis.files_named(heard, strict=False, may_be_new=True))
    except claude.NotSent:                               # more than one with this name
        return True


def about_files(jarvis, heard):
    """What the drive says about a file or a folder. The text itself goes on the screen; nobody retells it."""
    if re.search(r"\bprojects\b", heard, re.IGNORECASE):
        return listed("There are {} projects", sorted(path.name for path in brain.PROJECTS.iterdir() if path.is_dir() and not path.name.startswith(".")))
    folder = jarvis.named_project(heard)
    notes = re.search(r"\bnotes\b", heard, re.IGNORECASE) and (folder or jarvis.place)
    try:
        found = [notes / "NOTES.md"] if notes else jarvis.files_named(heard)
        if not found:
            if not folder:
                return "I don't know which file you mean. Please say its full name, with the dot and the ending."
            names = sorted(path.name for path in folder.iterdir() if not path.name.startswith((".", "__")))
            return listed(f"{folder.name} has {{}} files", names)
        text = claude.read_file(found[0], brain.PROJECTS)
    except claude.NotSent as problem:
        return re.sub(r",? (?:so )?I sent nothing to Claude", "", str(problem))
    changed = datetime.datetime.fromtimestamp(found[0].stat().st_mtime)
    jarvis.screen = text
    lines = len(text.splitlines())
    return (f"{found[0].name} in {found[0].relative_to(brain.PROJECTS).parts[0]} has {lines:,} line{'' if lines == 1 else 's'}, and it was last changed on {changed:%-d %B at %H:%M}. "
            "It is on your screen.")


def listed(count, names):
    """ "portscan has 2 files: a and b." A long list only for the count, because nobody can listen to it."""
    said = count.format(len(names)) if len(names) != 1 else count.format(1).replace("files", "file").replace("There are", "There is").replace("projects", "project")
    return f"{said}{': ' + ' and '.join(filter(None, [', '.join(names[:-1]), names[-1]])) if 0 < len(names) <= 6 else ''}."
