"""Is this sentence an order for a run? Code decides, never the model.

A run is stopped, frozen, killed, resumed or started only if the owner's sentence begins with the order itself:
"stop the run", "please freeze run 4". "Should I stop the run?" or "I stopped the run" are not orders.
After the run or the project only numbers, "please" and similar words may follow: "End the rl-lab discussion" is no order.
What this file doesn't recognise can still be an order: then brain.py builds it, keeps it and asks the owner (Brain.offer).
"""
import re

# Words in front that never hide an order: "Yeah, tell me when ...". Every pattern for an order starts with these.
LEAD = (r"(?:please|jarvis|now|okay|ok|and|then|so|yes|yeah|yep|yup|no|hey|well|alright|all right|right|sure|great|good|fine|perfect|cool|nice|"
        r"thanks|thank you|sorry|oh|um+|uh+|h?mm+|sir|actually|also|but|just)")
POLITE = (rf"\W*(?:(?:{LEAD}|can you|could you|would you|will you|"
          r"i want you to|i need you to|you can|you should|let's|let us|i want to|i'd like to|i would like to|go ahead and)\W+)*")
VERBS = [   # the first one that fits counts
    ("kill", r"(?:kill|abort|terminate|destroy)"),
    ("freeze", r"(?:stop|freeze|pause|halt|end|interrupt|suspend|cancel|shut down|shut|save and (?:stop|freeze|pause)|(?:stop|freeze|pause) and save)"),
    ("resume", r"(?:resume|continue(?: with)?|unfreeze|go on with|carry on with|pick up)"),
    ("start", r"(?:start|launch|begin|run|train|kick off|execute)"),
    ("save", r"save"),
]
ADJECTIVES = (r"(?:the|my|this|that|our|a|an|another|new|next|old|first|second|current|last|same|whole|long|short|quick|real|fake|test|frozen|running|"
              r"rl|ppo|dqn|q-?learning|q-?table|reinforcement learning)")
RUN = r"(?:training (?:script|run)|runs?|jobs?|trainings?|experiments?)"
EVERYTHING = r"(?:everything|it all|all(?: of it)?|a checkpoint|(?:the|my|all) (?:checkpoints?|progress|work))"
NEW_ONE = r"(?:new|another|fresh)\W+one\b"
LONE = re.compile(POLITE + r"(?:(stop|start|freeze|kill|pause|resume|continue|save|run|end|abort|launch|begin)(?:\W+(?:it|that|this|now|please))*|(cancel|go))\W*", re.IGNORECASE)
NOT = re.compile(r"\b(don't|do not|not|never|wait|dont)\b", re.IGNORECASE)
TWO = re.compile(r"\b(?:and|then)\W+(?:then\W+)?(?:start|launch|resume|kill|delete|run(?=\W+(?:to|with|for|a)\b))\b", re.IGNORECASE)
LATER = re.compile(r"\b(if|when|once|after|unless|until|before|as soon as|later|tomorrow|tonight|in (an?|\d+|five|ten) (seconds?|minutes?|hours?)|at \d+(:\d\d| ?o'clock| ?[ap]\.?m))\b", re.IGNORECASE)
WITHOUT_SAVING = re.compile(r"\bwithout (saving|a checkpoint)\b|\bdon't save\b", re.IGNORECASE)
WORDS = {word: number for number, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), 1)} | {"twenty": 20, "fifty": 50, "hundred": 100}
TIMES = {"hundred": 100, "thousand": 1000, "k": 1000, "million": 1_000_000, "m": 1_000_000}
# What may follow after the run or the project. For a start also any word next to a number: runs.plan() refuses the ones it doesn't know.
FILLER = set("""please jarvis now okay ok and then so yes yeah hey well alright right sure sir thanks thank you just only again away immediately once
    with for of to at on in by from the a an is it its it's that this use using set lock number new one starting beginning up me all both each
    episode episodes step steps seed seeds agent agents epoch epochs i want""".split())
SAVING = set("save saving saved checkpoint checkpoints everything progress it's".split())


# "Yes", "yeah, correct", "that's right, Jarvis", "exactly": do it. At least one of these words, and nothing else.
YES = re.compile(r"(?=.*\b(?:yes|yeah|yep|yup|correct|right|exactly|sure|do it|do that|go ahead|absolutely|of course|start it|please do)\b)"
                 r"\W*(?:(?:yes|yeah|yep|yup|correct|right|exactly|sure|do it|do that|go ahead|absolutely|of course|start it|stop it|please do|"
                 r"that's|that is|thats|it is|it|and|please|jarvis|sir|okay|ok|well|i do)\b\W*)+", re.IGNORECASE)
NO = re.compile(r"\W*(?:(?:no|nope|nah|not now|don't|do not|leave it|never mind|forget it|thanks|thank you|please|jarvis|sir|okay)\b\W*)+", re.IGNORECASE)
# What the owner says when a run started with other numbers than he wanted.
I_NEED = re.compile(r"\bi (?:told you|need|needed|asked for|want)\b", re.IGNORECASE)       # only with numbers that fit the run
OBJECTION = re.compile(r"\b(didn't|did not|not what|never said|i said|i meant|i only|i wanted|wrong|incorrect|not right|not correct)\b|^\W*no\b", re.IGNORECASE)
START_WORD = re.compile(r"\b(start|launch|begin|train|run)\b", re.IGNORECASE)
ONLY_ONE = re.compile(r"\b(only|just|single)\W+(?:(?:the|one|with|on|use|for)\W+)*(?:seed|agent)\b|\b(?:one|1|a single) (?:agent|seed)\b", re.IGNORECASE)

# "Tell me when run 2 is finished", "give me a heads up after it's done", "when the run ends, let me know"
TELL = (r"(?:tell|inform|notify|alert|warn|ping|remind) me|let me know|(?:give|send) me (?:a |an |some )?(?:heads?\W?up|sign|message|shout|notice)|say (?:it|something)")
TELL_WHAT = re.compile(r"\b(finish\w*|done|end|ended|over|crash\w*|run|runs|it|me)\W*$|\b(finish\w*|ended|crash\w*)\b", re.IGNORECASE)
MOMENT = r"(?:when(?:ever)?|once|after|as soon as|if|the moment|in case)"
END = r"(?:(?:un)?finish(?:es|ed)?|done|ends?|ended|over|ready|complete[sd]?|through|stops?|stopped|crash(?:es|ed)?|fails?|failed)"
TELL_ME = re.compile(rf"{POLITE}(?:(?:{TELL})\b(?:\W+(?:please|then|right away|immediately|again|about it|too))*\W+{MOMENT}\b(?P<a>.*)|{MOMENT}\b(?P<b>.*?)\W+(?:please\W+|then\W+)*(?:{TELL})\W*)", re.IGNORECASE)


def names_first(heard, names):
    """ "Claude, the rl-lab with 10,000 episodes": a project with numbers, but Whisper lost the verb."""
    return bool(re.match(rf"{POLITE}(?:(?:claude|the|a|an|new|run|of|for|with)\W+)*(?:{named(names)})\W+(?:run\W+)?(?:with|for|and|on|at)\b", heard, re.IGNORECASE))


def tell_me(heard):
    """"end": the owner wants to hear it when a run ends. "other": he wants to hear something else later. None: neither."""
    if re.match(rf"{POLITE}remind me\W+(?:at|in|to|tomorrow|tonight|later|about)\b", heard, re.IGNORECASE):
        return "other"
    found = TELL_ME.fullmatch(heard.strip())
    if not found or NOT.search(heard):
        return None
    moment = found["a"] or found["b"] or ""
    if re.match(r"\W*(will|was|did|does|is|are|you|i|we|do|exactly)\b", moment, re.IGNORECASE) or re.search(r"\b(will|going to|gonna)\b", moment, re.IGNORECASE):
        return None                                      # "tell me when it will finish" asks for the time
    if re.search(r"\b(?:if|in case)\b", heard, re.IGNORECASE) and not re.search(r"\b(crash|fail)", moment, re.IGNORECASE):
        return None                                      # "tell me if it is finished" is a question for now
    return "end" if re.search(rf"\b{END}\b", moment, re.IGNORECASE) else "other"


def clauses(heard):
    """(what the owner wants, what he says he didn't want): "I didn't say 10 seeds, seed 7." -> ("seed 7", "I didn't say 10 seeds")"""
    parts = re.split(r"[.;!?]+(?!\d)|,(?!\d)|\bbut\b", heard)
    refused = [bool(re.search(r"\b(don't|didn't|did not|do not|not|never)\b", part, re.IGNORECASE)) for part in parts]
    return ". ".join(p for p, r in zip(parts, refused) if not r), ". ".join(p for p, r in zip(parts, refused) if r)


def named(names):
    """A pattern for the projects' names, however the spaces and dashes were heard: "portscan", "port scan" and "port-scan" are the same."""
    return "|".join(r"[\W_]?".join(re.findall(r"[a-z0-9]", name.lower())) for name in names if re.search(r"[a-z0-9]", name.lower())) or r"(?!)"


def only_filler(rest, names, start=False, more=frozenset()):
    """May this follow after the run? Only numbers, names of runs and projects, "please" and similar words."""
    rest = re.sub(rf"\b(?:{named(names)}|{RUN}|{ADJECTIVES})\b", " ", rest.lower())
    words = re.findall(r"[a-z']+|\d+", rest)
    number = [word[0].isdigit() or word in WORDS or word in TIMES for word in words] + [False, False]
    for i, word in enumerate(words):
        near = number[i + 1] or i and number[i - 1] or number[i + 2] and words[i + 1] not in FILLER        # "learning rate 0.1"
        if not (number[i] or word in FILLER or word in more or start and near):
            return False
    return True


def find(heard, names):
    """(what, problem) or None. what: kill, freeze, resume, start or save.
    problem: "" for a clear order, "not now" if it depends on something, "two" for two orders in one."""
    project = named(names)
    noun = rf"(?:(?:{ADJECTIVES}|{project})\W+)*(?:{RUN}\b|{project}\b)"
    for what, verb in VERBS:
        thing = {"save": rf"(?:{noun}|{EVERYTHING}\b)", "start": rf"(?:{noun}|(?:an?\W+)?{NEW_ONE})"}.get(what, noun)
        order = re.match(rf"{POLITE}(?P<verb>{verb})\W+(?:the (?:run|job|training) of )?{thing}(?P<rest>.*)", heard, re.IGNORECASE | re.DOTALL)
        if not order:
            continue
        begins = heard[:order.start("verb")].lower()
        if heard.rstrip().endswith("?") and not re.search(r"\b(can|could|would|will) you\b", begins):
            return None                                  # "Stop the run?" is a question
        rest = order["rest"]
        if what in ("freeze", "kill"):
            without = WITHOUT_SAVING.search(rest)
            if without:
                what, rest = "kill", WITHOUT_SAVING.sub(" ", rest)
        if NOT.search(heard[:order.start("rest")] + rest):
            return None
        if what == "save":                               # "Save everything, I'll be back later"
            if re.search(r"\b(stop|freeze|pause)\b", rest, re.IGNORECASE) and only_filler(rest, names, more=SAVING | {"stop", "freeze", "pause"}):
                return "freeze", ""
            clause = re.split(r"[,.;!?]|\b(?:before|because|i|i'll|i'm|so|and)\b", rest, maxsplit=1, flags=re.IGNORECASE)[0]
            return ("save", "") if only_filler(clause, names) else None
        more = SAVING if what == "freeze" else frozenset()
        for problem, pattern in (("not now", LATER), ("two", TWO)):
            found = pattern.search(rest)
            if found:
                return (what, problem) if only_filler(rest[:found.start()], names, what == "start", more) else None
        if only_filler(rest, names, what == "start", more) or what == "start" and unknown_project(rest, names):
            return what, ""
        return None
    # "then start 10,000 episodes, seed 7", "run to a 20,000 episodes": numbers instead of a name
    many = rf"(?:\d|(?:a|{'|'.join(WORDS)})\b)"
    short = r"(?:it|one|again|with|for|on|to|up|a|new|about)"
    order = re.match(rf"{POLITE}(?:(?:start|launch|begin|train)\W+(?:{short}\W+)*(?={many})|run\W+(?:it\W+)?(?:(?:with|for|to|up to|about|a)\W+)+(?={many})"
                     rf"|run\W+(?={many}[\d,.]*(?:\W*(?:{'|'.join(TIMES)}))*\W+(?:episodes|steps)\b))(?P<rest>.*)", heard, re.IGNORECASE | re.DOTALL)
    if order and numbers(heard) and not NOT.search(heard) and "?" not in heard:
        later = LATER.search(order["rest"])
        if only_filler(order["rest"][:later.start()] if later else order["rest"], names, True):
            return "start", "not now" if later else ""
    # "I didn't say that. Just start a run of rl-lab with ...": the order is a later sentence
    later = [part for part in re.split(r"(?<=[.!])\s+", heard.strip())][1:]
    if any(find(part, names) == ("start", "") for part in later):
        return "start", ""
    return None


def unknown_project(rest, names):
    """ "... for the maze project": brain.py says that it doesn't know that one."""
    return not re.search(rf"\b(?:{named(names)})\b", rest, re.IGNORECASE) and bool(
        re.fullmatch(r"\W+(?:of|for|in)\W+(?:(?:the|my)\W+)?[\w-]+(?:\W+project)?(?:\W+please)?\W*", rest, re.IGNORECASE))


def stop_and_start(heard, names):
    """(freeze or kill, first part, second part) for "stop the run and run 20,000 episodes": one clear order. Or None."""
    text = heard.strip()
    if text.endswith("?"):
        if not re.match(rf"{POLITE}", text) or not re.search(r"^\W*(?:\w+\W+){0,3}?(?:can|could|would|will) you\b", text, re.IGNORECASE):
            return None
        text = text.rstrip("? ")
    for gap in re.finditer(r"(?:[,.;!]|\b(?:and|then)\b)\W*(?:(?:and|then|also|just|please|instead)\W+)*(?=(?:start|launch|begin|train|run|kick off)\b)", text, re.IGNORECASE):
        first, second = text[:gap.start()], text[gap.end():]
        lone = LONE.fullmatch(first)
        what = find(first, names)
        if lone and lone[1]:
            what = {"stop": "freeze", "freeze": "freeze", "pause": "freeze", "end": "freeze", "kill": "kill", "abort": "kill"}.get(lone[1].lower()), ""
        if what in (("freeze", ""), ("kill", "")) and find(second, names) == ("start", ""):
            return what[0], first, second
    return None


# --- asking Claude ---------------------------------------------------------------------

# Only this sends something over the internet. The name alone never does: Whisper also writes "Claude" where the owner said something else.
ASK_CLAUDE = re.compile(rf"{POLITE}(?:ask|tell)\W+(?:(?P<before>[\w' -]+?)\W+and\W+)?(?:a\W+)?claude(?:\W+code)?\b(?P<what>.*)", re.IGNORECASE | re.DOTALL)
# Probably a question for Claude, but no order: Jarvis asks before he sends it.
FOR_CLAUDE = re.compile(rf"{POLITE}(?:(?:what|how|why)\W+(?:does|would|will|can|could|is|do you think)\W+claude|(?:let|have)\W+claude)\b.*", re.IGNORECASE | re.DOTALL)
ASK_IT = re.compile(rf"{POLITE}(?:ask|tell) (?:it|him|her|them|that one)\b", re.IGNORECASE)
MORE_OF_IT = re.compile(r"\W*(?:to\W+)?(?:please\W+)?(?:(?:explain|say|tell me|elaborate|go on|continue|repeat)\b(?:\W+(?:it|that|this|me|on|a bit|a little|to|in|with|an?|"
                        r"more|again|further|better|detail|details|simpler|words|example|please))*\W*$|(?:what|why|how)\W+(?:he|she|it)\W+(?:means?|meant|said)\b)", re.IGNORECASE)


def ask_claude(heard):
    """(the other name or "", the owner's own question) for "Ask Claude why ...", or None."""
    parts = re.split(r"(?<=[.!?])\s+", heard.strip())
    for i, part in enumerate(parts):
        found = ASK_CLAUDE.fullmatch(part)
        if found:
            what = found["what"].lstrip(" ,.:;-")
            asks = " ".join([what, *parts[i + 1:]] if parts[i + 1:] else [what.strip(" ,.:;-")]).strip()
            if len(asks.split()) < 3 and i:              # "The reward is stuck. Ask Claude why."
                asks = " ".join([*parts[:i], asks]).strip()
            return (found["before"] or "").strip(), asks
    return None


# "Ask Claude... no wait, don't.": at the start of the question, or as the last thing he says.
_BACK = r"(?:no\W+)?(?:wait|don't|do not|never ?mind|forget (?:it|that|about it)|leave it|hold on|scratch that|cancel(?: (?:it|that))?|stop(?: it)?|not now|i changed my mind)"
TAKEN_BACK = re.compile(rf"^\W*(?:(?:oh|uh+|um+|well|sorry|actually|okay|ok|but)\W+)*(?:{_BACK}\b|no\b\W*$)"
                        rf"|[,.;:!?…–—-]\W*(?:(?:oh|uh+|um+|well|sorry|actually|okay|ok|but|and)\W+)*(?:{_BACK}|no(?!\W*\?))\b(?:\W+(?:{_BACK}|no|do|send|ask|it|that|him|them|this|claude|jarvis|please|sorry|thanks|sir|anything))*\W*$"
                        r"|[,.;:!?…–—-]\W*(?:no\W+wait|no\W+ask|never ?mind|scratch that)\b", re.IGNORECASE)


def taken_back(question):
    """Did he change his mind in the same breath? In doubt yes: then nobody is asked, and he can say it again."""
    return bool(TAKEN_BACK.search(question))


def only_a_run(heard, names):
    """The answer to "Stop what?": "the run", "run 4", "rl-lab". Nothing else may be in the sentence."""
    project = named(names)
    return bool(re.fullmatch(rf"{POLITE}(?:(?:{ADJECTIVES}|{project})\W+)*(?:{RUN}|{project})(?:\W+(?:number\W+)?(?:\d+|{'|'.join(WORDS)}))?(?:\W+(?:please|of|in|{project}))*\W*",
                             heard, re.IGNORECASE)) and "?" not in heard and not NOT.search(heard)


def run_number(heard):
    """7 for "run 7" or "job number seven", or None."""
    heard = re.sub(r"\b(run|job)(?=\d)", r"\1 ", heard, flags=re.IGNORECASE)         # "run4"
    found = re.search(r"\b(?:run|job|training)(?: number)?\W+(\d+|" + "|".join(WORDS) + r")\b(?![,.]\d)(?!\W+(?:million|thousand|hundred|episodes?|steps?|seeds?))", heard, re.IGNORECASE)
    if not found:
        return None
    return int(found[1]) if found[1].isdigit() else WORDS[found[1].lower()]


def speaks_of_run(heard, names):
    return bool(re.search(rf"\b(?:{RUN}|{named(names)})\b", heard, re.IGNORECASE))


def numbers(heard):
    """[(value, words next to it)] for every number that is not a run's name. "seed 7" -> (7, ["seed"])"""
    text = re.sub(r"(?<=\d),(?=\d{3})", "", heard.lower())
    text = re.sub(r"\b(?:run|job)(?: number)?\W+(?:\d+)\b(?!\W+(?:million|thousand|hundred|episodes?|steps?|seeds?))", "run", text)
    text = re.sub(r"\bseeds? (\d+) (?:to|through|until|till) (\d+)\b", lambda m: f"seed {m[1]} and {max(1, int(m[2]) - int(m[1]) + 1)} agents", text)
    tokens = re.findall(r"\d+(?:\.\d+)?|[a-z]+(?:'[a-z]+)?", re.sub(r"(\d)([a-z])", r"\1 \2", text))
    found, i, after_number = [], 0, -1
    while i < len(tokens):
        word = tokens[i]
        is_number = word[0].isdigit() or word in WORDS and (word != "one" or tokens[i + 1:i + 2] and tokens[i + 1] in TIMES)
        if not is_number:
            i += 1
            continue
        value, first = float(word) if word[0].isdigit() else WORDS[word], i
        i += 1
        while i < len(tokens) and tokens[i] in TIMES:
            value *= TIMES[tokens[i]]
            i += 1
        value = int(value) if value == int(value) else value
        before = next((t for t in reversed(tokens[max(after_number, 0):first]) if t not in ("no", "of", "to", "is", "at", "with", "and", "a", "the", "by", "from")), None)
        before = None if before in ("i", "need", "needed", "want", "wanted", "said", "say", "told", "you") else before
        after = tokens[i] if i < len(tokens) else None
        if after in ("and", "with", "in", "of", "please", "seed") and (after != "seed" or before) or after and after[0].isdigit():
            after = None                                 # it belongs to the next number
        found.append((value, [w for w in (after, before) if w]))
        after_number = i + 1 if after else i
    return found
