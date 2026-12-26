"""One turn: the model says what the owner means, and the code decides what happens.

The model fills in a small form (SCHEMA). It never does anything itself.
Everything that deletes needs a "yes delete" that code checks, not the model.
"""
import datetime
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import claude
import facts
import models
import orders
import runs
import workers
from replies import OFFER, PROMISE, RUN_CLAIM, Replies, clean, plain_speech, sentences

PROJECTS = models.ROOT / "projects"
TRASH = models.ROOT / "trash"
WISHES = models.APP / "wishes.md"
CODER_FILES = models.RUN / "coder-files.json"    # {sha256: {"file", "about", "ok"}}: code that a model wrote
RUN_ACTIONS = {"start": "start_task", "freeze": "freeze_task", "resume": "resume_task", "kill": "stop_task", "save": "save_run"}
MOST_TURNS, KEPT_TURNS = 12, 6
OBJECTS_WITHIN = 180         # seconds after a start in which "I didn't say that" is about that run
CODE_ENDINGS = (".py", ".sh")
YES_EXPIRES = 60             # seconds
MORE = "\n(This is about your last answer. Go on from there, in simpler words and with an example.)"
MOST_NOTES = 20_000          # letters, about 6,000 of the 16,384 tokens that a model can read: notes, files and output together
OKAY = json.dumps({"full": "Okay.", "spoken": "Okay.", "question": ""})      # a local model needs a real talk: something from him, answer, question

ACTIONS = ["answer", "ask_model", "follow_up", "read_all", "cancel", "who", "status", "save_note", "wish", "new_project",
           "delete_files", "change_files", "start_task", "stop_task", "freeze_task", "resume_task",
           "save_run", "ask_claude", "stop_jarvis", "clarify"]
LATER = {"change_files": "I can't change or open files yet.",
         "stop_jarvis": "To switch me off, type: jarvis stop."}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["action", "target", "details", "say"],
          "properties": {"action": {"enum": ACTIONS},
                         "target": {"type": "array", "items": {"type": "string"}, "maxItems": 2},
                         "details": {"type": "string"}, "say": {"type": "string"}}}

RULES = """You are Jarvis, a careful voice assistant. You talk with your owner.
For every sentence he says, fill in a form with four fields:
- action: what he wants, one word from the list below.
- target: the names of the models or helpers he wants to ask. Otherwise empty.
- details: for ask_model, the whole question, so that someone who heard nothing else understands it. For save_note and wish, what to write down. Otherwise empty.
- say: your answer, read out loud. Only for answer and clarify. Otherwise empty.

Actions:
- answer: he talks to you, or asks something you can answer from what you know or from this conversation. This is the usual one.
- ask_model: he wants a model or helper to answer: "ask Qwen ...", "what does Gemma think about ...", "let the planner ...".
- follow_up: he wants more from the model that answered last: "ask it to explain more", "what does it mean by that". Also when he answers a question that a helper asked him.
- read_all: he wants to hear the full answer: "read it all".
- cancel: he doesn't want the open question any more: "cancel that", "never mind the question".
- who: he asks which models and helpers there are: "who can I ask?".
- status: he asks about a run of his: its progress, result or reward, if it beat the baseline, how long it still needs. Or which model is working, what is loaded, GPU memory.
- save_note: he wants a fact written down for his project: "write a note that ...".
- new_project: he wants a new project folder.
- wish: how you must behave from now on: "from now on ...", "don't say ... so often", "call me ...".
- delete_files: he clearly orders you to delete or remove something.
- change_files: open, check or edit a file or a config.
- start_task, stop_task, freeze_task, resume_task: he orders this for a run or a job.
- save_run: he orders you to save a checkpoint, or to save everything.
- ask_claude: ask or tell Claude or Claude Code something.
- stop_jarvis: switch yourself off.
- clarify: the sentence makes no sense or a piece is missing. In say, ask one short question. Never guess what he could mean and never give examples.
Choose the action by what he wants, never by what you can do. The code checks that and tells him.
Not an order: "don't delete ...", "keep ...", "did you delete ...?", "what happens if I delete ...?". Those are answer or status, never delete_files.

Examples:
"Launch the training for the maze project." -> start_task
"End the job from this morning." -> stop_task
"Throw away the file results two." -> delete_files (always, the code asks him for his yes)
"Has my training finished?" -> status
"Make a note, the batch size is 64." or "Remember that the server is called atlas." -> save_note
"What if I remove the wrong folder?" -> answer
"Leave my files alone." -> answer, say: I won't touch them.
"Good job." or "All done." -> answer, say: Thank you.

{names}

How you talk in say: one to three short plain sentences. No lists, no markdown, no emoji. Answer, then stop: no greeting, no offer to help, no closing question.
If you don't know, say so. Never invent facts, numbers or results. Never say that you did something or will do something.
His words come from speech recognition, so a word may be wrong. Most sentences are complete.
Lines in brackets above his sentence are facts from the code, not his words.

True facts about yourself:
- You run on his own PC. What he says stays on it, except a question that he orders you to ask Claude.
- You are for looking after his reinforcement learning runs, asking the other models for him, giving honest updates, and noticing small errors.
- You do hear him, so if he asks, the answer is yes: a program called Whisper turns his voice into text on this PC, and you get that text.
- You remember the last few turns of this conversation, until he switches you off. His wishes and notes stay.
- What works today: talking, asking the models and helpers that are on, notes, wishes, making a new project, saving a model's answer in the notes, starting, saving, freezing and resuming runs, saying how they are doing, deleting a file in a project after his yes, saying what is loaded and how much GPU memory is free, and asking Claude when he says "ask Claude".
- You don't know how his runs are doing: use the action status, then the code reads their files. A killed run loses everything since its last checkpoint, so stopping one without saving is not safe.
- What comes later: changing files.
{about}
{wishes}"""

DELETE = re.compile(r"\b(delete|deleting|remove|erase|trash|throw away|get rid)\b", re.IGNORECASE)
DELETE_ORDER = re.compile(orders.POLITE +
                          r"(delete|remove|erase|throw away|get rid of)\b", re.IGNORECASE)
WISH = re.compile(r"\b(from now on|in (the )?future|don't|do not|stop|never|always|call me|less|more|please|"
                  r"shorter|longer|slower|every time|whenever)\b", re.IGNORECASE)
NO = re.compile(r"\b(no|not|don't|do not|never|wait|stop|cancel)\b", re.IGNORECASE)
# The same words as in client/ears.py: he said something, but nothing that needs an answer.
NOTHING_ASKED = re.compile(r"\W*(okay|ok|all ?right|right|i see|got it|h?mm+|mhm|yeah|yep|cool|nice|good|fine|great|perfect)"
                           r"(\W+(okay|ok|right|yeah|cool|nice|good|fine|great|perfect|jarvis))*\W*", re.IGNORECASE)
# "Yes, Ron": yes and one word that Whisper got wrong. These words are no such mistake, he means them.
YES_WORDS, AROUND_YES = {"yes", "yeah", "yep", "yup"}, {"okay", "ok", "oh", "well", "please", "jarvis", "sir"}
MEANT = re.compile(r"delet\w*|remov\w*|eras\w*|kill\w*|abort|sav\w*|freez\w*|paus\w*|resum\w*|config|status|nope|nah|none|nothing|leave|forget|hold|"
                   r"but|if|when|after|before|later|tomorrow|tonight|maybe|why|what|how|who|which|where|read|explain", re.IGNORECASE)
THANKS = re.compile(r"\W*((okay|ok|good|great|perfect|nice)\W+)*(thanks|thank you|thank you very much|thanks a lot|cheers)(\W+(jarvis|sir|a lot|very much))*\W*", re.IGNORECASE)
YEAH = re.compile(r"\W*(yeah|yep)\b", re.IGNORECASE)              # a real answer, if a model asked something
CLOSE = re.compile(orders.POLITE +
                   r"(close|exit|leave|quit|shut|stop|end|go back|get out|get me out|back|enough)\b(?P<what>.*)", re.IGNORECASE)
CLOSE_FILLER = {"the", "from", "out", "of", "with", "to", "down", "off", "up", "it", "that", "now", "please", "jarvis", "talking",
                "talk", "conversation", "chat", "session", "asking", "for", "a", "me", "my", "this", "and", "go", "back"}
# The same as in client/ears.py, where it ends the conversation.
GOODBYE = re.compile(r"\W*((okay|ok|and|so|well|alright|thanks|thank you)\W+(jarvis\W+)?){0,3}"
                     r"((good ?)?bye|good ?night|see you( later| tomorrow| soon)?)"
                     r"(\W+(bye|jarvis|sir|for now|now|good ?night))*\W*", re.IGNORECASE)
WHY_NOT = re.compile(r"\b(why|how come)\b.{0,15}\b(you (didn't|did not|haven't|have not|never)|(didn't|did not|haven't|did) you (not|never)?)\b.*|"
                     + orders.POLITE + r"you (didn't|did not|haven't|never|forgot to) (tell|inform|notify|let|warn|remind|say|do|start|stop|save|ask|write|give)\b.*", re.IGNORECASE)
WHY_NOT_WORDS = re.compile(r"\b(didn't|did not|haven't|have not|never|not|forgot)\b", re.IGNORECASE)
NOT_ASKED_BUT = "You did ask me, and I didn't do it. That was my mistake."
# Wishes that really change something: how he talks. The rest would only be a promise.
ABOUT_TALKING = re.compile(r"\b(say|saying|answers?|answering|talk|talking|speak|call me|sir|shorter|longer|short|long|simple|simpler|words?|sentences?|"
                           r"explain|explaining|ask|asking|repeat|repeating|english|polite|jokes?|tell me)\b", re.IGNORECASE)
NOT_MY_VOICE = re.compile(r"\b(slower|faster|slowly|louder|quieter|softer|voice|volume)\b", re.IGNORECASE)
ASKS_TIME = re.compile(r"\b(time|date|day|today|tonight|tomorrow|yesterday|clock|o'clock|hour|late|week|month|year)\b", re.IGNORECASE)
WHY_DID_YOU = re.compile(r"\b(why|how come)\b (did |have |do |would |are |were )?you\b (just |always |keep )?"
                         r"(tell|told|say|said|saying|telling|answer|answered|give|gave|mention|mentioned|do|did|repeat|repeated|talk|talking|ask|asked|asking)\b", re.IGNORECASE)
WHAT_RUNS = re.compile(r".*\bwhat\b\W+(?:(?:is|are|s|re|we|you|we're|you're)\W+)*(?:(?:currently|still|now)\W+)?running(?:\W+(?:exactly|now|right now|at the moment|currently|jarvis))*\W*", re.IGNORECASE)
WHO = re.compile(orders.POLITE + r"who (?:else )?can i ask\W*", re.IGNORECASE)
STATUS = re.compile(orders.POLITE + r"(?:(?:what(?:'s| is)?|whats|how is|give me|giving|tell me|show me)\W+)?(?:(?:the|a|my|run|current)\W+)*status\b(?P<rest>.*)", re.IGNORECASE)
TELL_WORDS = re.compile(rf"\b(?:{orders.TELL}|(?:tell|inform|notify|alert|remind|warn) you|let you know)\b", re.IGNORECASE)
RUN_WORDS = [("start", r"start|launch|begin"), ("resume", r"resum\w*|continu\w*|unfreez\w*"), ("kill", r"kill|abort"), ("freeze", r"stop|freez\w*|paus\w*|halt"),
             ("save", r"save|checkpoint")]
# What he may name for Claude, besides files.
LAST_ANSWER = re.compile(r"\b(?:last|previous|latest|this|that|his|her|its|(?P<who>[\w-]+)'s)\W+(?:(?:last|full|long|short)\W+)?(?:answer|reply|response)\b"
                         r"|\bwhat\W+(?P<who2>(?:the\W+)?[\w-]+)\W+(?:just\W+)?(?:said|answered|wrote|told me)\b", re.IGNORECASE)
A_RUN = re.compile(r"\b(?:the|my|this|that|our|last|latest|current)\W+(?:(?:last|latest|current|running|frozen|crashed|failed|rl|ppo|training|new|old)\W+)*(?:run|job)\b"
                   r"|\b(?:last|latest|current) training\b", re.IGNORECASE)
THE_PLAN = re.compile(r"\b(?:the|that|this|his|my|our)\W+(?:(?:(?:the\W+)?planner's|last|whole|full)\W+)*plan\b", re.IGNORECASE)
MAKES_PLAN = re.compile(r"\b(?:make|write|create|draft)\W+(?:me\W+)?(?:the|a|my|our|this)\W+(?:\w+\W+)?plan\b", re.IGNORECASE)
MAKES_FILE = re.compile(r"\b(?:write|make|create|build|generate|save)\b", re.IGNORECASE)        # "write plot dot py": it isn't there yet
# "Save the plan in the notes", "save that answer", "write down what Qwen said": code copies the answer, no model writes it again.
_WHO = r"[\w-]+(?:\W+tutor)?"
SAVE_ANSWER = re.compile(orders.POLITE + r"(?:save|store|keep|write(?:\W+down)?|put|add|copy)\W+(?:"
                         rf"(?:(?:the|that|this|his|her|its|my)\W+)?(?:(?P<who>{_WHO})'s\W+)?(?:(?:last|latest|previous|full|whole|entire|complete|new)\W+)*"
                         rf"(?P<kind>plan|answer|reply|response|explanation|solution|review|verdict)\b(?:\W+(?:from|of|by)\W+(?:the\W+)?(?P<who2>(?!the\b|my\b|project\b){_WHO}))?"
                         rf"|what\W+(?:the\W+)?(?P<who3>{_WHO})\W+(?:just\W+)?(?:said|wrote|answered|told me)\b|(?P<bare>that|this|it)\b)(?P<rest>.*)", re.IGNORECASE | re.DOTALL)
SAVE_FILLER = set("in into to the my our your notes note of for from project down please jarvis now file dot md too as well and thanks thank you there with date this these that those".split())
NEW_PROJECT = re.compile(orders.POLITE + r"(?:make|create|start|set up|open|begin|add)\W+(?:me\W+)?(?:(?:a|an|the|my|another)\W+)?(?P<new>(?:new|fresh|empty|another)\W+)?project\b(?P<rest>.*)", re.IGNORECASE | re.DOTALL)
ITS_NAME = r"\W*(?:and\W+)?(?:call it|name it|(?:it's|it is|it should be)\W+(?:called|named)|called|named|with the name(?: of)?|the name is|its name is)\b\W*"
NO_PROJECT_NAME = re.compile(r"(?:new|project|projects|notes?|status|plan|answer|script|file|code|jarvis|claude|help|it|this|that|delete|save|stop|freeze|kill|resume|ask)", re.IGNORECASE)
# "Let me talk to the tutor": then everything goes to him, until "back to Jarvis" or goodbye.
TALK_TO = re.compile(orders.POLITE + r"(?:(?:let me|can i|could i|may i)\W+)?(?:please\W+)?(?:talk|speak|chat|switch|connect me|(?:have a )?(?:chat|word|talk))\W+(?:to|with)\W+(?:(?:the|my)\W+)?"
                     rf"(?P<name>{_WHO})\b(?P<rest>.*)", re.IGNORECASE | re.DOTALL)
_ME = r"(?:j[ae]r?v[ie]s|you)\b(?:\W+(?:please|now|again|sir|thanks|thank you))*\W*"
BACK = re.compile(rf"{orders.POLITE}(?:(?:(?:go|come|switch|get me|take me|bring me|let me (?:talk|speak|go)|talk|speak)\W+)(?:back\W+)?|back\W+)(?:to|with)\W+{_ME}", re.IGNORECASE)
BACK_AT_END = re.compile(r"\bback to j[ae]r?v[ie]s\W*$", re.IGNORECASE)
FOR_JARVIS = re.compile(orders.POLITE + r"(?:(?:write|make|take|add)\W+(?:a\W+|the\W+)?note\b|read\W+(?:it|that|this|the\W+(?:whole\W+|full\W+)?answer)\W+(?:all|whole|again|out)\b"
                        r"|read\W+(?:the\W+)?(?:whole|full)\W+(?:answer|thing)\b|cancel\W+(?:that|it|the question)\W*$)", re.IGNORECASE)
DELETE_A_FILE = re.compile(r"\b(?:file|script|checkpoints?|folder|dot \w+)\b", re.IGNORECASE)
FILE_NAME = re.compile(r"\b([\w-]+)\W?(?:\.|\bdot\b\W)\W?((?:p\W?y|s\W?h|ya?ml|json|m\W?d|txt|csv|toml|ipynb|log|cfg|ini|env|npy)\b)", re.IGNORECASE)
SOME_FILE = re.compile(r"\b(?:the|this|that|my|our)\W+(?:[\w-]+\W+){0,2}?(?:file|script|config)\b", re.IGNORECASE)
# "Is the run done?" or "my agent", but not "what does it mean if the reward is stuck?"
OWN_RUN = re.compile(r"\b(my|our)\b.*\b(runs?|training|job|agent|reward)\b"
                     r"|\b(the|this|that) (\w+ )?(run|training|job|reward)\b", re.IGNORECASE)
IN_GENERAL = re.compile(r"\b(if|when|whenever|means?|usually|generally|in general)\b", re.IGNORECASE)
ASKS_SOMEONE = re.compile(r"\b(ask|tell|let|model|models|helper|helpers|think|thinks|opinion)\b", re.IGNORECASE)
# "For Jarvis, save everything": one short word before his name is only the owner calling him ("Hey"). These words mean something:
CALLS_HIM = re.compile(r"^\W*(?!(?:n(?:o+|ope|ah|ay|ee|ein|one|ot)|undo|skip|if|did|once|don't|dont|yes|yeah|yep|yup|yea|ok|okay|sure|stop|wait|hold|kill|end|quit|exit|shut|save|run|ask|tell|call|read|open|back|bye|go|do|why|who|what|when|how)\b)[a-z']{1,4}\W+jarvis\s*,\s*(?=\w)", re.IGNORECASE)
CUT_OFF = re.compile(r"\s*(-+|–|—|\.\.+|…)\s*$")       # how Whisper writes a sentence that stops early


def fix_words(text, config):
    """Replace the words Whisper is known to get wrong."""
    text = CALLS_HIM.sub("", text)
    end = r"(?P<end>(?:\W+(?:please|jarvis|sir))*\W*)$"
    for section, after in (("heard_alone", end), ("heard_at_start", r"\b")):
        for wrong, right in config[section].items():
            text = re.sub(rf"^(?P<lead>{orders.POLITE}){re.escape(wrong)}{after}", lambda m: m["lead"] + right + m.groupdict().get("end", ""), text, flags=re.IGNORECASE)
    heard_as = config["heard_as"]
    for wrong in sorted(heard_as, key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(wrong)}\b", heard_as[wrong], text, flags=re.IGNORECASE)
    names = "|".join(map(re.escape, config["names"]))
    for wrong, right in config["heard_after_name"].items():
        text = re.sub(rf"(?<!\btell )\b({names})(,? ){re.escape(wrong)}\b", rf"\1\2{right}", text, flags=re.IGNORECASE)
    return text


# "Let the run finish", "You stopped the run!", "What is Claude?": who says that twice was misunderstood, and doesn't mean yes
NO_REPEAT = re.compile(rf"{orders.POLITE}(?!(?:what|how|why) (?:does|do|would|will|can|could) (?:you think )?claude \w)"
                       r"(?:let|leave|keep|you|i|it|he|she|they|we|there|who|what|how|why|when|where|which|is|are|was|were|did|does|do|has|have|if)\b", re.IGNORECASE)


def same_words(text):
    """A sentence without "please", commas and capitals, to see if he said it twice."""
    return [word for word in re.findall(r"[\w']+", text.lower()) if word not in ("please", "jarvis", "sir")]


def unclear(request, config):
    """True if Whisper itself was not sure. Typed text has no scores."""
    return (request.get("avg_logprob", 0) < config["min_avg_logprob"]
            or request.get("no_speech_prob", 0) > config["max_no_speech_prob"])


def new_file(folder, name):
    """Open a file that didn't exist before. Adds a number if the name is taken."""
    folder.mkdir(parents=True, exist_ok=True)
    stem, dot, ending = name.partition(".")
    for number in range(1, 1000):
        path = folder / (f"{stem}{dot}{ending}" if number == 1 else f"{stem}-{number}{dot}{ending}")
        try:
            return path, open(path, "x")                 # "x" refuses to overwrite
        except FileExistsError:
            pass
    raise OSError(f"too many files called {name}")


def read_notes(folder):
    """A project's NOTES.md. O_NOFOLLOW: a run can write in the project, so this could be a link to a secret file."""
    try:
        with open(os.open(folder / "NOTES.md", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as file:
            return clean(file.read()).strip()
    except (OSError, UnicodeDecodeError):
        return ""


def his_own(notes):
    """The notes without the answers from models that are saved in them: he must not take those for facts."""
    first, *answers = re.split(r"^## .*, answer from .*$", notes, flags=re.MULTILINE)
    return "\n".join([first.strip(), *re.findall(r"^- \d{4}-\d\d-\d\d: .*", "\n".join(answers), re.MULTILINE)]).strip()


def open_notes(folder):
    return open(os.open(folder / "NOTES.md", os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o664), "a")


def add_note(folder, note):
    with open_notes(folder) as file:
        file.write(f"- {datetime.date.today()}: {note}\n")


def add_answer(folder, who, question, full):
    """The model's full answer, word for word, under a line with the date and the model's name. False if it is there already."""
    if full.strip() in read_notes(folder):
        return False
    with open_notes(folder) as file:
        file.write(f"\n## {datetime.datetime.now():%Y-%m-%d %H:%M}, answer from {who}\n\nThe question: {' '.join(question.split())}\n\n{full}\n\n")
    return True


def runs_in():
    """The project folders that have a task.yaml, so a run can start there."""
    return [folder for folder in sorted(PROJECTS.iterdir()) if folder.is_dir() and not folder.is_symlink() and (folder / "task.yaml").is_file() and (folder / "task.yaml").stat().st_size]


def called(folder):
    """Other names for a project, from its task.yaml."""
    try:
        names = runs.load_task(folder).get("called") or []
        return [str(name) for name in names] if isinstance(names, list) else []
    except runs.Refused:
        return []


def sha256(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def coder_files():
    try:
        known = json.loads(CODER_FILES.read_text())
    except (OSError, ValueError, RecursionError):
        return {}
    return known if isinstance(known, dict) else {}      # damaged: then every script needs a new yes


def save_coder_files(known):
    new = CODER_FILES.with_suffix(".new")
    new.write_text(json.dumps(known, indent=1))
    new.replace(CODER_FILES)


def remember_code(path, about):
    save_coder_files({**coder_files(), sha256(path): {"file": str(path), "about": clean(about), "ok": False}})


class Brain:
    def __init__(self, config, save_event=lambda **event: None):
        self.config, self.save_event = config, save_event
        self.workers = workers.load_workers(config)
        self.replies = Replies()
        self.desk = workers.Desk(self.answer_ready)
        self.claude = workers.Worker("claude", "Claude", "Over the internet, and only if you begin with \"ask Claude\".", "claude", "", 0, True,
                                     ["Claude"], claude.Call)
        self.sure_numbers = set()                        # {("episodes", 20)}: strange numbers that he confirmed for the next start
        self.turns = []                                  # [{"user": ..., "assistant": ...}]
        self.wanted = None                               # "freeze" after "Stop what?"
        self.project = None                              # the project he talked about last, also by asking for its run
        self.place = None                                # the project he named or made last: notes and new code go there
        self.talking = None                              # the helper he is talking with: "let me talk to the tutor"
        self.asked_to_tell, self.told_run = False, ""    # "tell me when it is finished", and what he then said by himself
        self.told_about = []                             # the facts of the runs in his last answer
        self.started = None                              # the last start by voice, in case it was not what he meant
        self.last_turn = time.monotonic()
        self.pending = None                              # {"word", "do", "until"}: waits for the owner's yes
        self.screen = None                               # text for the screen that is too long for the ears
        self.prompt_n = None                             # how many tokens the last turn had to read
        try:
            self.pick_up()
        except (LookupError, TypeError, AttributeError, ValueError, RecursionError) as error:      # a damaged file must not stop him from starting
            print(f"where.json: {type(error).__name__}: {error}", flush=True)
            self.desk.announce("the last time", "I can't tell you where we were, because my note about it is damaged.", True)
        for fact in runs.news():                         # ended while Jarvis was off: comes right after the greeting
            self.desk.announce(f"run {fact['number']}", runs.sentence(fact), fact["state"] != "finished")
            runs.mark_told(fact["number"])

    # --- memory and prompt ---------------------------------------------------------

    @property
    def call_me(self):
        """What to call the owner: config.yaml, unless a wish says otherwise."""
        name = self.config["call_me"]
        for wish in self.wishes():
            found = re.search(r"\bcall me (\w+)\W*$", wish, re.IGNORECASE)
            if found and not NO.search(wish):
                name = found[1]
        return name

    def wishes(self):
        try:
            return [line[2:] for line in WISHES.read_text(errors="replace").splitlines() if line.startswith("- ") and not orders.tell_me(line[2:])]
        except OSError:
            return []

    def rules(self):
        """Only things that rarely change, so llama-server doesn't have to read it again every turn."""
        on = ", ".join(w.name for w in self.workers.values() if w.on)
        off = ", ".join(w.name for w in self.workers.values() if not w.on)
        wishes = "\n".join(f"- {wish}" for wish in self.wishes())
        return RULES.format(
            names=f"Models and helpers that are on: {on}. These come later, but use ask_model for them too: {off}.",
            about=workers.about_me(),
            wishes=f"His wishes. Follow them; the lowest one counts most:\n{wishes}" if wishes else "")

    def remember(self, user, assistant):
        self.turns.append({"user": user, "assistant": assistant})
        if len(self.turns) > MOST_TURNS:
            del self.turns[:-KEPT_TURNS]

    def understand(self, heard, without=None):
        """The filled-in form for one sentence. `without`: an action that it may not choose."""
        actions = {"action": {"enum": [action for action in ACTIONS if action != without]}}
        schema = {**SCHEMA, "properties": {**SCHEMA["properties"], **actions}}
        facts = [f"It is {datetime.datetime.now():%A %d %B %Y, %H:%M}."] if ASKS_TIME.search(heard) else []
        # Not here: which question is still open. With that line he took 5 of 12 normal questions for a new one to Qwen.
        if not self.turns:
            facts.append("This is his first sentence since you were switched on. You don't remember anything from before.")
        last = self.desk.last
        if last and last["waits"]:
            facts.append(f"{last['worker'].name} asked him: {last['question'][-300:]} "
                         "If his sentence can be an answer to that, the action is follow_up.")
        folder = self.named_project(heard)
        notes = his_own(read_notes(folder)) if folder else ""
        if notes:
            older = "The older ones are left out here. " if len(notes) > 3000 else ""
            facts.append(f"The notes of his project {folder.name}. {older}{notes[-3000:]}\n")
        if CUT_OFF.search(heard):
            facts.append("His sentence may have been cut off.")
        messages = [{"role": "system", "content": self.rules()}]
        for turn in self.turns:
            messages += [{"role": "user", "content": turn["user"]}, {"role": "assistant", "content": turn["assistant"]}]
        messages.append({"role": "user", "content": f"({' '.join(facts)})\n{heard}" if facts else heard})
        reply = models.call("/v1/chat/completions", {
            "model": "jarvis", "temperature": 0, "max_tokens": 400, "messages": messages,
            "response_format": {"type": "json_schema", "json_schema": {"name": "turn", "strict": True, "schema": schema}}})
        self.prompt_n = reply.get("timings", {}).get("prompt_n")
        if reply["choices"][0]["finish_reason"] == "length":
            return {"action": "clarify", "target": [], "details": "", "say": ""}
        return json.loads(reply["choices"][0]["message"]["content"])

    # --- one turn -----------------------------------------------------------------------

    def turn(self, request):
        """What the owner said -> {"heard", "say", "action"}, and "full" if there is more for the screen."""
        said = str(request.get("text", "")).strip()
        heard = clean(fix_words(said, self.config))
        pending, self.pending = self.pending, None       # every other answer means no
        self.screen = self.prompt_n = None
        if request.get("cut"):                           # he didn't hear the end, so he can't answer it
            self.close_question()
        if NOTHING_ASKED.fullmatch(said) or THANKS.fullmatch(said):
            if not (YEAH.match(said) and self.model_waits()):
                self.close_question()                    # "okay" is never an answer for a model
        if not heard or unclear(request, self.config):
            form = {"action": "unclear", "say": f"{self.call_me.capitalize()}, I didn't catch that. Please say it again."}
            if pending and pending.get("kind"):
                self.pending = pending                   # the order is still open
        elif NOTHING_ASKED.fullmatch(said) and not pending and not self.model_waits() and not self.jarvis_asked():
            return {"heard": heard, "action": "nothing", "say": ""}
        else:
            form = self.decide(pending, heard)
        if self.pending and "again" not in self.pending:  # the same sentence once more is a yes, but only to "Shall I ...?"
            self.pending["again"] = same_words(heard) if form["say"].startswith("Shall I ") and not NO_REPEAT.match(heard) else None
        began, self.last_turn, news = self.last_turn, time.monotonic(), []
        if form["say"] and form["action"] not in ("unclear", "goodbye") and self.last_turn - began > self.config["session_silence"]:
            news = self.run_news()                       # a new talk begins: like a greeting
        say = form["say"] if form["action"] in ("read_all", "goodbye") else self.replies.limit_sir(form["say"], self.call_me)
        if form["action"] != "unclear":
            # "Going along with your question: ..." is not for his memory: the small model copied it into the next question
            seen = None if form["action"] in ("ask_model", "follow_up", "ask_claude", "talk") else self.screen
            self.remember(heard, json.dumps({"action": "answer", "target": [], **form, "details": seen or form.get("details", ""), "say": say}))
        if news:                                         # remembered on its own, or he would copy it into his next answer
            say = " ".join([say, *news])
            self.remember("(News about his runs, already told.)", json.dumps({"action": "status", "target": [], "details": "", "say": " ".join(news)}))
        return {"heard": heard, "action": form["action"], "say": say, **({"full": self.screen} if self.screen else {})}

    def model_waits(self):
        """Did a model ask him something that is still open?"""
        return bool(self.desk.last and self.desk.last["waits"])

    def jarvis_asked(self):
        """Did Jarvis himself just ask him something?"""
        return bool(self.turns) and not self.turns[-1]["user"].startswith("(") and (
            json.loads(self.turns[-1]["assistant"])["say"].rstrip().endswith("?"))

    def spoke_of_runs(self):
        """The numbers of the runs in Jarvis's last sentence, for "And how long did it take?"."""
        say = json.loads(self.turns[-1]["assistant"])["say"] if self.turns else ""
        known = runs.numbers()
        return [] if " says: " in say else list(dict.fromkeys(n for n in map(int, re.findall(r"\brun (\d+)\b", say, re.IGNORECASE)) if n in known))

    def close_question(self):
        for exchange in list(self.desk.exchanges.values()):
            exchange["waits"] = False
        if self.desk.last:
            self.desk.last["waits"] = False

    def close_model(self, heard):
        """ "Close Qwen", "shut the planner", "leave it", "back to Jarvis". None if he means something else."""
        found = CLOSE.fullmatch(heard)
        if not found:
            return None
        words = re.findall(r"[\w']+", found["what"].lower())
        name = " ".join(word for word in words if word not in CLOSE_FILLER)
        worker = workers.find_worker({**self.workers, "claude": self.claude}, name)[0] if name else None
        if name and (not worker or "back" in words + found[0].lower().split()):       # "back to Qwen" is the opposite
            return None
        if not worker:                                   # no name: only if he was talking with a model
            to_jarvis = "jarvis" in words and "back" in found[0].lower()
            if not (to_jarvis or self.model_waits()):
                return None
            worker = self.desk.last["worker"] if self.desk.last else None
        self.close_question()
        if not worker:
            return "Okay."
        self.talking = None if worker is self.talking else self.talking
        self.desk.cancel(worker.name)                    # or a closed model would still start talking later
        return f"Okay, {worker.name} is closed."

    def decide(self, pending, heard):
        """The form for one sentence, with what Jarvis will say."""
        if GOODBYE.fullmatch(heard):
            hour, self.talking = datetime.datetime.now().hour, None
            return {"action": "goodbye", "say": f"{'Good night' if hour >= 21 or hour < 5 else 'Goodbye'}, {self.call_me}."}
        self.place = self.named_project(heard) or self.place
        self.project = self.named_project(heard) or self.project
        if pending and pending.get("kind"):
            say = self.safely(lambda: self.continue_order(pending, heard))
            if say:
                return {"action": pending["action"], "say": say}
        elif pending:
            say = self.check_yes(pending, heard)
            if say:
                return {"action": "yes or no", "say": say}
        if CUT_OFF.search(heard) and len(heard.split()) <= 6:
            return {"action": "clarify", "say": f"I only heard \"{CUT_OFF.sub('', heard)}\". What was the rest?"}
        asks = self.claude_order(heard)
        if asks:
            return {"action": "ask_claude", "say": asks}
        made = self.project_order(heard)
        if made:
            return {"action": "new_project", "say": made}
        saved = self.save_order(heard)
        if saved:
            return {"action": "save_note", "say": saved}
        talk = self.talk_order(heard)
        if talk:
            return {"action": "talk", "say": talk}
        if self.talking and not self.for_jarvis(heard):
            return {"action": "talk", "say": self.to_helper(heard)}
        tell = orders.tell_me(heard)
        if tell:
            return {"action": "tell_me", "say": self.tell_me(tell, heard)}
        say = self.safely(lambda: self.objection(heard))
        if say:
            return {"action": "start_task", "say": say}
        run = self.run_order(heard)
        if run:
            return run
        closed = self.close_model(heard)
        if closed:
            return {"action": "close", "say": closed}
        if THANKS.fullmatch(heard):
            return {"action": "answer", "say": "You're welcome."}
        if WHY_NOT.search(heard) and WHY_NOT_WORDS.search(heard):
            return {"action": "answer", "say": self.why_not(heard)}
        if WHY_DID_YOU.search(heard):
            return {"action": "answer", "say": self.why()}
        if orders.names_first(heard, self.project_names()):
            say = self.half_order(heard)                 # "The rl-lab with 50,000 episodes": the verb is missing
            if say:
                return {"action": "clarify", "say": say}
        status = STATUS.fullmatch(heard)
        if WHAT_RUNS.fullmatch(heard) or status and orders.only_filler(status["rest"], self.project_names()):
            return {"action": "status", "say": self.status({}, heard)}
        if WHO.fullmatch(heard):
            return {"action": "who", "say": self.who({}, heard)}
        fact = self.safely(lambda: facts.answer(self, heard))
        if fact:
            return dict(zip(("action", "say"), fact)) if isinstance(fact, tuple) else {"action": "answer", "say": fact}
        form, first = self.understand(heard), self.asked_first(heard)
        if first:                                        # "ask the tutor to explain run 6" is no status
            both = [workers.find_worker(self.workers, name)[0] for name in form["target"]]
            form = {**form, "action": "ask_model", "target": form["target"] if first in both else [first.key],
                    "details": form["details"] if form["action"] == "ask_model" else ""}
        if form["action"] == "ask_model" and not ASKS_SOMEONE.search(heard) and not any(
                self.named_in(worker, heard) for worker in self.workers.values()):
            form = self.understand(heard, without="ask_model")       # it only copied his last question to a model
        if DELETE_ORDER.match(heard):                    # the model sometimes says "I can't"; this only asks for a yes
            form["action"] = "delete_files"
        say = self.act(form, heard)                      # may change the action
        return {**form, "say": say}

    def check_yes(self, pending, heard):
        """Code decides if this was a yes. None if the owner is talking about something else."""
        words, word = re.findall(r"[\w']+", heard.lower()), pending["word"]
        no = NO.search(re.sub(rf"\b{word or 'yes'}\b", "", heard, flags=re.IGNORECASE))
        plain = orders.YES.fullmatch(heard)              # "yes please", "do it"
        first = next((one for one in words if one not in AROUND_YES), "")
        strange = [one for one in words if one not in YES_WORDS | AROUND_YES]
        # "Yes, delete it, please", but not "Do I have to say yes delete?" or "Yes, delete the other one"
        whole = "yes" in words and word in ["", *words] and re.fullmatch(rf"\W*(?:(?:{orders.LEAD}|i said|do|it|that|them|this|the (?:run|files?|script)|{word or 'yes'})\b[^\w?]*)+", heard, re.IGNORECASE)
        nearly = first in YES_WORDS and len(strange) == 1 and not MEANT.fullmatch(strange[0])
        if not no and (whole or plain or first in YES_WORDS and len(words) <= 4):
            if time.monotonic() > pending["until"]:
                return "That was too long ago, so I did nothing. Please ask me again."
            if whole or word in ("", "run") and (plain or nearly):       # the closed box can't break anything, so there a plain yes is enough
                return pending["do"]()
            self.pending = {**pending, "until": time.monotonic() + YES_EXPIRES}
            return f"I'm not sure that I heard you right. Say yes {'' if word == 'run' else word + ', '}or no." if word else "Is that a yes, or a no?"
        if len(words) <= 4 and ({"yes", "no", "yeah", "okay", "don't"} & set(words)):
            hint = f" To do it, ask again and then say: yes {pending['word']}".replace("yes run", "yes") + "." if "no" not in words and pending["word"] else ""
            return "I did nothing." + hint
        return None

    def ask_yes(self, word, do):
        self.pending = {"word": word, "do": do, "until": time.monotonic() + YES_EXPIRES}

    def act(self, form, heard):
        """Do what the form says, if the code agrees. Returns what to say."""
        if form["action"] == "ask_claude" and not re.search(r"\bclaude\b", heard, re.IGNORECASE):
            named = [w.key for w in self.workers.values() if self.named_in(w, heard)]
            form.update(action="ask_model" if named else "clarify", target=named[:2])      # "coder" is not Claude Code
        if form["action"] == "ask_model" and any(re.search(r"\bclaude\b", name, re.IGNORECASE) for name in form["target"]) and re.search(r"\bclaude\b", heard, re.IGNORECASE):
            form["action"] = "ask_claude"
        if form["action"] in ("start_task", "clarify", "ask_claude") and not ASKS_SOMEONE.search(heard):
            say = self.half_order(heard, form["action"] != "ask_claude")      # "Claude, the rl-lab with 10,000 episodes" was "Start the rl-lab ..."
            if say:
                form["action"] = "clarify"
                return say
        action = form["action"]
        if action in LATER:
            return LATER[action]
        if action in RUN_ACTIONS.values():               # the model thinks so, but orders.py found no clear order
            form["action"] = "clarify"
            if orders.YES.fullmatch(heard):
                return "No order is open. Please say the whole order again."
            return self.offer(next(what for what, name in RUN_ACTIONS.items() if name == action), heard)
        if action == "ask_claude":                       # it was no clear order, so nothing is sent without a yes
            form["action"] = "clarify"
            return self.offer_claude(heard)
        if action in ("answer", "clarify"):
            return self.talk(form, heard)
        return getattr(self, action)(form, heard)

    def talk(self, form, heard):
        say = form["say"]
        kept = self.hidden_order(say, heard)
        if kept:
            form["action"] = "clarify"
            return kept
        if any(map(OFFER.search, sentences(say))):       # a question that no code stands behind: he never asks that
            say = form["say"] = " ".join(s for s in sentences(say) if not OFFER.search(s))
            if not say:
                form["action"] = "clarify"
                return "I'm not sure what you mean. Please say it another way."
        guesses = re.search(r"\b(or|like|such as|for example|maybe)\b", say)
        if form["action"] == "clarify" and (guesses or "?" not in say):
            if len(heard.split()) > 6:
                return "I'm not sure what you mean. Please say it another way."
            return f"I heard \"{heard.rstrip('.?!')}\", but I don't know what you want me to do. Please say it another way."
        if (OWN_RUN.search(heard) or orders.run_number(heard)) and not IN_GENERAL.search(heard) and RUN_CLAIM.search(say):
            form["action"] = "status"
            return self.status(form, heard)              # the model can't know that; the files do
        if facts.made_up(self, say, heard):
            return facts.NOT_KNOWN
        return self.replies.tidy(say, self.call_me)

    def why(self):
        """The reason for the last answer is the sentence before it, if they fit. There is never another reason."""
        turns = [turn for turn in self.turns if not turn["user"].startswith("(")]
        if not turns:
            return "I haven't said anything yet."
        asked, said = turns[-1]["user"], json.loads(turns[-1]["assistant"])["say"]
        reply = models.call("/v1/chat/completions", {
            "model": "jarvis", "temperature": 0, "max_tokens": 100,
            "messages": [{"role": "user", "content":
                          f"He said: {asked}\nThe assistant answered: {said}\n\n"
                          "fits: true if the answer is a normal reaction to what he said, about the same thing. "
                          "False if he didn't ask for it, or if it is about something else.\n"
                          "reason: what he said, retold to him in at most 15 words. It starts with \"you asked\" or \"you said\". "
                          "Examples: \"you asked what a policy is\", \"you asked me to open a file\", \"you said that the test was good\"."}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "why", "strict": True, "schema": {
                "type": "object", "additionalProperties": False, "required": ["fits", "reason"],
                "properties": {"fits": {"type": "boolean"}, "reason": {"type": "string"}}}}}})
        if reply["choices"][0]["finish_reason"] == "length":
            return f'Because you said: "{asked}"'
        answer = json.loads(reply["choices"][0]["message"]["content"])
        if not answer["fits"] or NOTHING_ASKED.fullmatch(asked):
            return "That was a mistake."
        reason = " ".join(answer["reason"].split()).rstrip(".")
        if not re.match(r"you (asked|said|told|wanted)\b", reason, re.IGNORECASE):
            return f'Because you said: "{asked}"'
        return f"Because {reason[0].lower()}{reason[1:]}."

    def why_not(self, heard):
        """ "Why didn't you tell me?" There are only three answers, and none of them is an excuse."""
        said = [turn["user"] for turn in self.turns if not turn["user"].startswith("(")]
        if re.search(r"\b(tell|told|inform|notify|warn|remind|let me know|heads)\b", heard, re.IGNORECASE) and orders.TELL_WHAT.search(heard):
            if self.told_run:
                return f"I did tell you. I said: {self.told_run}"
            return NOT_ASKED_BUT if self.asked_to_tell or any(map(orders.tell_me, said)) else "I don't remember that you asked me to do that."
        if not said:
            return "I don't remember that you asked me to do that."
        listed = "\n".join(f"{number}. {text}" for number, text in enumerate(said, 1))
        reply = models.call("/v1/chat/completions", {
            "model": "jarvis", "temperature": 0, "max_tokens": 100,
            "messages": [{"role": "user", "content":
                          f"Someone said these sentences to his assistant:\n{listed}\n\nNow he complains: {heard}\n\n"
                          "number: which sentence is the order to do exactly the thing that he misses now? 0 if none of them orders that thing."}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "why_not", "strict": True, "schema": {
                "type": "object", "additionalProperties": False, "required": ["number"], "properties": {"number": {"enum": list(range(len(said) + 1))}}}}}})
        if json.loads(reply["choices"][0]["message"]["content"])["number"]:
            return NOT_ASKED_BUT
        return "I don't remember that you asked me to do that."

    # --- asking others ------------------------------------------------------------------

    def named_in(self, worker, heard):
        """Did the owner really say this name, or something close to it?"""
        words = re.findall(r"[\w']+", heard.lower())
        spoken = words + [" ".join(pair) for pair in zip(words, words[1:])]
        return any(difflib.get_close_matches(alias.lower(), spoken, 1, 0.7) for alias in worker.heard_as)

    def ask_model(self, form, heard):
        chosen, notes = [], []
        for name in form["target"]:
            if re.search(r"\bclaude\b", name, re.IGNORECASE):
                continue                                 # act() and claude_order() care for him
            worker, exact = workers.find_worker(self.workers, name)
            if not worker:
                return f"I don't know anyone called {name}. You can say: who can I ask?"
            if not self.named_in(worker, heard):
                continue                                 # the model made this name up
            if not worker.on:
                return "That helper comes later."
            if not exact:
                notes.append(f" I took that as {worker.name}.")
            if worker not in chosen:
                chosen.append(worker)
        if not chosen and self.desk.last and re.search(r"\b(ask|tell|let) (it|him|her|them|that one)\b", heard, re.IGNORECASE):
            form["action"] = "follow_up"
            return self.follow_up(form, heard)
        if not chosen:
            return "Which model should I ask? You can say: who can I ask?"
        names, his_words = self.his_words(chosen, heard)
        if his_words and orders.taken_back(his_words):
            return "Okay, I asked nobody."
        try:
            earlier, named = self.things_for_model(heard, notes)
        except claude.NotSent as problem:
            return str(problem)
        question = (named and his_words) or form["details"].strip() or his_words or heard      # with a file or a run his own words are clear enough
        # "how is he?" is about the model that is asked
        self.desk.ask(chosen, (his_words and workers.speak_to(his_words, names)) or workers.speak_to(question, names) or question, earlier)
        return f"One moment, {self.call_me}." + "".join(notes)

    def his_words(self, chosen, heard):
        """(all names of these models, what he said after "ask the tutor")"""
        names = [name for worker in chosen for name in (worker.name.removeprefix("the "), *worker.heard_as)]
        names.sort(key=len, reverse=True)                # "socratic tutor" before "tutor"
        found = re.search(rf"\b(?:ask|tell)\W+(?:(?:the|and)\W+|(?:{'|'.join(map(re.escape, names))})\b\W+)+(.*)", heard, re.IGNORECASE)
        return names, found[1] if found else ""

    def asked_first(self, heard):
        """The model or helper right after "ask" or "tell". Only its exact name counts, and "socratic tutor" is not "tutor"."""
        found = re.match(rf"{orders.POLITE}(?:ask|tell)\W+(?:(?:the|my)\W+)?([\w-]+)(?:\W+([\w-]+))?", heard, re.IGNORECASE)
        if not found:
            return None
        names = {alias.lower(): worker for worker in self.workers.values() for alias in worker.heard_as}
        return names.get(f"{found[1]} {found[2]}".lower()) or names.get(found[1].lower())

    # --- talking with a helper -----------------------------------------------------------------

    def talk_order(self, heard):
        """ "Let me talk to the tutor", "back to Jarvis". None if it is neither."""
        if self.talking:
            closes = CLOSE.fullmatch(heard)
            leaves = closes and re.search(r"\b(?:talk|talking|conversation|chat|session)\b", closes["what"], re.IGNORECASE)
            if BACK.fullmatch(heard) or BACK_AT_END.search(heard) and not orders.NOT.search(heard) or leaves:
                worker, self.talking = self.talking, None
                self.close_question()
                self.desk.cancel(worker.name)            # or he would still start talking later
                return "Okay, you are back with me."
        found = TALK_TO.fullmatch(heard)
        if not found or found["name"].lower() in ("me", "you", "him", "her", "it", "them", "someone", "somebody", "anyone", "jarvis"):
            return None
        worker, _ = workers.find_worker({**self.workers, "claude": self.claude}, found["name"])
        if not worker:
            return f"I don't know anyone called {found['name']}. You can say: who can I ask?"
        if not worker.on:
            return "That helper comes later."
        if worker.mode != "talk":
            return f"{worker.name[0].upper()}{worker.name[1:]} answers one question at a time. Please begin your question with: ask {worker.name}."
        self.close_question()
        self.talking = worker
        now = f"You are talking with {worker.name} now. To come back, say: back to Jarvis."
        first = re.sub(r"^\W*(?:(?:please|now|again|jarvis|for a (?:moment|while|bit|minute)|and|(?:ask|tell) (?:him|her|it|them))\b\W*)+|^\W+", "", found["rest"], flags=re.IGNORECASE)
        return f"{now} {self.to_helper(first)}" if len(first.split()) > 1 else now

    def for_jarvis(self, heard):
        """While he talks with a helper: is this still a clear order for Jarvis?"""
        names, other = self.project_names(), self.asked_first(heard)
        status, closes = STATUS.fullmatch(heard), CLOSE.fullmatch(heard)
        name = " ".join(word for word in re.findall(r"[\w']+", closes["what"].lower()) if word not in CLOSE_FILLER) if closes else ""
        just_started = self.turns and json.loads(self.turns[-1]["assistant"])["action"] == "start_task"
        return bool(facts.is_for_code(heard) or other and other is not self.talking or orders.ASK_IT.match(heard) or orders.tell_me(heard) == "end"
                    or not orders.LONE.fullmatch(heard) and (orders.find(heard, names) or orders.stop_and_start(heard, names) or self.coder_file(heard) or self.that_script(heard))
                    or just_started and orders.OBJECTION.search(heard) or WHAT_RUNS.fullmatch(heard) or WHO.fullmatch(heard)
                    or status and orders.only_filler(status["rest"], names) or FOR_JARVIS.match(heard)
                    or DELETE_ORDER.match(heard) and DELETE_A_FILE.search(heard) or name and workers.find_worker(self.workers, name)[0])

    def to_helper(self, heard):
        """One sentence in a talk. The helper gets the talk before it, and what the owner names now."""
        worker = self.talking
        text = self.his_words([worker], heard)[1] if self.asked_first(heard) is worker else heard
        try:
            things, _ = self.things_for_model(heard, notes := [], strict=False)
        except claude.NotSent as problem:
            return str(problem)
        if worker.key in self.desk.exchanges:
            self.desk.exchanges[worker.key]["waits"] = False

        def earlier():                                   # only when it is his turn: his last answer may still be on its way
            before = self.desk.exchanges.get(worker.key, {"messages": []})["messages"]
            new = [message for i, message in enumerate(things) if things[i - i % 2] not in before]
            return [*before, *new]
        self.desk.ask([worker], text or heard, earlier)
        return f"One moment, {self.call_me}." + "".join(notes)

    def follow_up(self, form, heard):
        """Goes back to the same model, with the earlier question and its full answer."""
        last = self.desk.last
        for name in form["target"]:
            worker, _ = workers.find_worker(self.workers, name)
            if worker and self.named_in(worker, heard):
                last = self.desk.exchanges.get(worker.key)
                if not last:
                    return self.ask_model(form, heard)
        if not last:
            return "No model has answered anything yet."
        if last["worker"] is self.claude:                # over the internet: only a clear order, or a yes
            if orders.ASK_IT.match(heard):
                return self.to_claude(heard, more=True)
            return self.offer_claude(heard, more=True)
        try:
            things, _ = self.things_for_model(heard, notes := [])
        except claude.NotSent as problem:
            return str(problem)
        self.desk.project = last.get("project") or self.desk.project
        question = heard if last["waits"] else heard + MORE
        last["waits"] = False
        self.desk.ask([last["worker"]], question, [*last["messages"], *things])
        return f"One moment, {self.call_me}." + "".join(notes)

    # --- Claude: the only one outside this PC -------------------------------------------------

    def claude_order(self, heard):
        """What Jarvis says if the sentence is a clear order to ask Claude, or None. Code decides, and code takes the owner's own words."""
        last = self.desk.last
        if last and last["worker"] is self.claude and orders.ASK_IT.match(heard):
            if orders.taken_back(orders.ASK_IT.sub("", heard, count=1)):
                return "Okay, I sent nothing to Claude."
            return self.to_claude(heard, more=True)
        found = orders.ask_claude(heard)
        if found and orders.taken_back(found[1]):
            return "Okay, I sent nothing to Claude."
        if not found:
            return self.offer_claude(heard) if orders.FOR_CLAUDE.fullmatch(heard) else None
        if CUT_OFF.search(heard):
            return "I only heard a part of that, so I sent nothing to Claude. Please say it again."
        before, question = found
        others = []
        if before:
            worker, _ = workers.find_worker(self.workers, before)
            if not worker or not worker.on:
                return f"I don't know anyone called {before}, so I asked nobody. You can say: who can I ask?"
            others = [worker]
        after = re.match(r"and\W+(?:the\W+)?([\w-]+)\W+(.+)", question, re.IGNORECASE)          # "ask Claude and Qwen if ..."
        if after:
            worker, exact = workers.find_worker(self.workers, after[1])
            if worker and exact and worker.on:
                others, question = [worker], after[2]
        if "claude" in self.desk.exchanges and not others and orders.MORE_OF_IT.match(question):
            return self.to_claude(question, more=True)
        return self.to_claude(question, others)

    def offer_claude(self, heard, more=False):
        return self.ask_order("run", "Shall I send that to Claude?", None, [], lambda: self.to_claude(heard, more=more), action="ask_claude")

    def to_claude(self, question, others=(), more=False):
        """Collect what the owner named, look for secrets, and ask. Only these parts leave the PC, never the rest of the talk."""
        if len(question.split()) < 2:                    # "Ask Claude why."
            if "claude" not in self.desk.exchanges or not question:
                return "What should I ask Claude? Please say it in one sentence."
            more = True
        last = self.desk.exchanges.get("claude") if more else None
        if more and not last:
            return "Claude has not answered anything yet."
        earlier = list(last["messages"]) if last else []
        try:
            parts = self.named_things(question)
            claude.check([("your question", question, 1), *parts])
            claude.check_text(claude.as_text(earlier), "the earlier question or answer")
            if sum(len(text) for _, text, _ in parts) > (MOST_NOTES if others else claude.MOST_LETTERS):
                raise claude.NotSent("That is too much text for one question, so I sent nothing. Please name only a part of it.")
            claude.check_limit()
        except (claude.NotSent, runs.Refused) as problem:
            return str(problem)
        if parts:
            earlier.append({"role": "user", "content": "\n\n".join(claude.with_head(*part) for part in parts)})
            if others:
                earlier.append({"role": "assistant", "content": OKAY})
        if last:
            question = question if last["waits"] else question + MORE
            last["waits"] = False
        question = workers.speak_to(question, ["Claude"]) or question[0].upper() + question[1:]
        self.screen = "Going to Claude: " + ", ".join(["your question", *(["the earlier question and answer"] if last else []), *(name for name, _, _ in parts)]) + "."
        self.desk.project = self.place and self.place.name
        self.desk.ask([*others, self.claude], question, earlier)
        return f"One moment, {self.call_me}."

    def things_for_model(self, heard, say, strict=True):
        """(messages, was anything named?) for a model on this PC: the same things as for Claude, plus the notes of a project he names.

        Nothing leaves the PC, so there is no check for secrets. `say` gets what the owner must hear about it. Raises NotSent."""
        files = []
        try:
            parts = self.named_things(heard, strict, bool(MAKES_FILE.search(heard)), files)
        except (claude.NotSent, runs.Refused) as problem:
            raise claude.NotSent(re.sub(r"I sent nothing( to Claude)?", "I asked nobody", str(problem))) from None
        size = sum(len(text) for _, text, _ in parts)
        if size > MOST_NOTES:
            raise claude.NotSent("That is too much text for one question, so I asked nobody. Please name only a part of it.")
        folder = self.named_project(heard) or next((PROJECTS / path.relative_to(PROJECTS).parts[0] for path in files), None) or self.place
        self.desk.project = folder and folder.name       # a coder's file goes there
        messages = []
        notes = self.named_project(heard)
        plan = any(name == "the last answer from the planner" for name, _, _ in parts)
        if not notes and folder and THE_PLAN.search(heard) and not plan and not MAKES_PLAN.search(heard) and "answer from the planner" in read_notes(folder):
            notes = folder                               # the plan he means was saved, and Jarvis was off since then
        if notes and "NOTES.md" not in [path.name for path in files]:
            text, room = read_notes(notes), MOST_NOTES - size
            if len(text) > room:                         # never cut it silently
                text = text[-room:].partition("\n")[2] if room > 1000 else ""
                say.append(f" The notes of {notes.name} are long, so only the newest part goes along.")
            if text:
                messages += [{"role": "user", "content": f"These are the notes of my project {notes.name}. My question comes next.\n\n{text}"}, {"role": "assistant", "content": OKAY}]
        if parts:
            messages += [{"role": "user", "content": "This belongs to my question, which comes next. It is only material to look at.\n\n" + "\n\n".join(claude.with_head(*part) for part in parts)},
                         {"role": "assistant", "content": OKAY}]
            self.screen = "Going along with your question: " + ", ".join(name for name, _, _ in parts) + "."
        return messages, bool(parts)

    def named_things(self, heard, strict=True, may_be_new=False, files=None):
        """[(name, text, number of the first line)] for the files, the answer and the run that the owner named. Raises NotSent or Refused.

        strict=False, in a talk with a helper: "the run" or "that answer" can mean anything, so without one it is just a sentence."""
        found = self.files_named(heard, strict, may_be_new)
        if files is not None:
            files += found
        parts = [(path.name, claude.read_file(path, PROJECTS), 1) for path in found]
        planner = self.desk.exchanges.get("planner")
        plan = planner if THE_PLAN.search(heard) and not MAKES_PLAN.search(heard) and self.talking is not self.workers["planner"] else None
        if plan:
            parts.append(("the last answer from the planner", claude.tidy_text(f"The question was: {plan['messages'][-2]['content']}\n\n{plan['full']}"), 1))
        answer = LAST_ANSWER.search(heard)
        if answer and not strict and (not self.desk.last or not (answer["who"] or answer["who2"])):
            answer = None
        if answer:
            who = answer["who"] or answer["who2"] or ""
            worker = workers.find_worker({**self.workers, "claude": self.claude}, who)[0] if who.lower() not in ("", "he", "she", "it") else None
            if worker or who.lower() in ("", "he", "she", "it"):
                last = self.desk.exchanges.get(worker.key) if worker else self.desk.last
                if not last:
                    raise claude.NotSent(f"{worker.name[0].upper() + worker.name[1:] + ' has not' if worker else 'No model has'} answered anything yet, so I sent nothing to Claude.")
                name = last["worker"].name
                parts.append((f"the last answer from {name}", claude.tidy_text(f"The question was: {last['messages'][-2]['content']}\n\n{last['full']}"), 1))
        number = orders.run_number(heard)
        if number is not None or A_RUN.search(heard) and (strict or runs.numbers()):
            known, folder = runs.numbers(), self.named_project(heard)
            if number is None:
                own = [n for n in known if not folder or runs.facts(n)["project"] == folder.name]
                number = next((fact["number"] for fact in runs.going()), own[-1] if own else None)
            if number not in known:
                raise claude.NotSent(self.unknown_run() + " I sent nothing to Claude.")
            fact = runs.facts(number)
            result = " ".join(runs.judge(fact)) if fact["state"] == "finished" else " ".join(fact["failed"])
            first, output = runs.output_end(number, 50, 20_000)
            parts.append((f"the numbers of run {number}", claude.tidy_text(f"{runs.exact(fact)} {result}"), 1))
            if output:
                parts.append((f"the output of run {number}", claude.tidy_text(output), first))
        return parts

    def files_named(self, heard, strict=True, may_be_new=False):
        """The files in the projects that the owner named: "frozenlake dot py", "the frozenlake script", "the notes of rl-lab"."""
        spell = lambda words: r"[\W_]*".join(map(re.escape, words))
        found = []                                       # (start, end, path)
        for top, folders, names in os.walk(PROJECTS):
            folders[:] = [name for name in folders if not name.startswith((".", "__"))]
            for name in names:
                stem, _, ending = name.rpartition(".")
                words = re.findall(r"[a-z]+|\d+", (stem or name).lower())
                if name.startswith(".") or not words:
                    continue
                kind = r"(?:file|script|config|code)"
                ways = [rf"\b{spell(words)}\W+{kind}\b", rf"\b{kind}\W+(?:called\W+|named\W+)?{spell(words)}\b"]
                if stem:
                    ways.append(rf"\b{spell(words)}\W*(?:dot\W*)?{spell(ending.lower())}\b")
                if name == "NOTES.md":
                    project = orders.named([Path(top).name, *called(Path(top))])
                    ways.append(rf"\b(?:{project})(?:'s)?\W+(?:project\W+)?notes\b|\bnotes\W+(?:of|for|from|in)\W+(?:(?:the|my|project)\W+)*(?:{project})\b")
                found += [(match.start(), match.end(), Path(top) / name) for way in ways for match in re.finditer(way, heard, re.IGNORECASE)]
        # "coder plot rewards dot py" also has "rewards dot py" in it: the longest name counts
        found = [one for one in found if not any(o[0] <= one[0] and one[1] <= o[1] and o[1] - o[0] > one[1] - one[0] for o in found if o[2] != one[2])]
        inside = lambda match: any(start < match.end() and match.start() < end for start, end, _ in found)
        for match in FILE_NAME.finditer(heard):
            if not inside(match) and not may_be_new:
                raise claude.NotSent(f"I found no file called {match[1]} dot {re.sub(chr(92) + 'W', '', match[2])} in the projects, so I sent nothing to Claude.")
        folder = self.named_project(heard) or self.place or self.project
        paths = []
        for match in SOME_FILE.finditer(heard):
            if not inside(match):
                script = self.training_script(folder) if re.search(r"\btrain\w*\W+script\b", match[0], re.IGNORECASE) else (
                    self.newest_code(folder) if match[0].lower().endswith("script") and folder and not may_be_new else None)
                if not script and (may_be_new or not strict):
                    continue
                if not script:
                    raise claude.NotSent("I don't know which file you mean, so I sent nothing to Claude. Please say its full name, with the dot and the ending.")
                paths.append(script)
        for spot in sorted({(start, end) for start, end, _ in found}):
            same = [path for start, end, path in found if (start, end) == spot]
            same = [path for path in same if folder and path.is_relative_to(folder)] or same
            if len(set(same)) > 1:
                places = " and ".join(sorted({str(path.parent.relative_to(PROJECTS)) for path in same})[:3])
                raise claude.NotSent(f"There is more than one file with that name, in {places}. I sent nothing to Claude. Please say the project too.")
            paths.append(same[0])
        return list(dict.fromkeys(paths))

    def training_script(self, folder):
        """The script in the command of the project's task.yaml, or None."""
        try:
            command = runs.load_task(folder)["command"].split() if folder else []
        except runs.Refused:
            return None
        return next((folder / part for part in command if part.endswith(".py") and (folder / part).is_file()), None)

    def answer_ready(self, job):
        """Runs when an answer arrives, before it is spoken."""
        code = re.findall(r"```(\w*)[^\n]*\n(.*?)```", job.get("code", ""), re.DOTALL)
        if code:
            folder = PROJECTS / job["project"] if job.get("project") else self.project_in(job["question"])
            try:
                path = self.save_code(folder, job["file"], code)
                job["saved"] = str(path)
                remember_code(path, job["about"])
                job["say"] += f" I saved it in {folder.name}, as {path.stem.replace('-', ' ')}."
            except OSError as error:
                print("saving failed:", error, flush=True)
                job["say"] += f" I couldn't save the code in {folder.name}."
        self.save_event(who=job["names"], question=job["question"], full=job["full"],
                        failed=job["failed"], **({"saved": job["saved"]} if "saved" in job else {}))

    def save_code(self, folder, name, found):
        """The coder's longest piece of code, as a new file. Nothing here ever runs it.

        The name starts with "coder-": Python can't import a name with a dash, so no other script loads it by accident.
        """
        language, code = max(found, key=lambda block: len(block[1]))
        ending = {"python": ".py", "py": ".py", "bash": ".sh", "sh": ".sh", "yaml": ".yaml", "json": ".json"}.get(language.lower(), ".txt")
        stem = re.sub(r"\.\w{1,4}$", "", name.strip().lower().split("/")[-1])
        words = [word for word in re.findall(r"[a-z0-9]+", stem) if word != "coder"]
        path, file = new_file(folder, "coder-" + ("-".join(words)[:40].strip("-") or "script") + ending)
        with file:
            file.write(code)
        return path

    def project_in(self, text):
        """The project folder that is named in the text, or the one he named or made last, or projects/scratch."""
        return self.named_project(text) or self.place or PROJECTS / "scratch"

    def named_project(self, text):
        names = [(folder.name, folder) for folder in PROJECTS.iterdir() if folder.is_dir() and not folder.is_symlink()]
        names += [(name, folder) for folder in runs_in() for name in called(folder)]          # other names, from its task.yaml
        found = [(name, folder) for name, folder in names if re.search(rf"\b(?:{orders.named([name])})\b", text, re.IGNORECASE)]
        return max(found, key=lambda one: len(re.findall(r"[a-z0-9]", one[0].lower())), default=(None, None))[1]     # "port scan two" is not "port scan"

    def news(self):
        """An answer that is ready to be spoken, or only how many are still open."""
        watched = runs.watched()                         # "tell me when it is finished"
        for number in sorted({*watched, *runs.fresh()}):
            fact = runs.facts(number)
            if fact["state"] in (runs.ENDED | {"frozen"} if number in watched else {"crashed", "unknown"}) or fact["full"]:
                say, output = self.run_words(fact)
                self.desk.announce(f"run {number}", say, fact["state"] != "finished", runs.exact(fact) + output)
                runs.mark_told(number)
        job = self.desk.next()
        if not job:
            return {"open": self.open()}
        if "opened" not in job:                          # asked again if the client didn't get it: count it once
            job.update(opened=True, say=self.replies.opening(job["say"], self.call_me))
        return {"open": self.open(), "id": job["id"], "say": job["say"], "full": job["full"]}

    def told(self, number):
        """The owner's side starts to speak answer `number`."""
        job = self.desk.told(number)
        if job:
            if "?" in job["say"]:                        # a yes after this is for that question, not for an older one
                self.pending = None
            if job["names"].startswith("run ") and self.asked_to_tell:
                self.told_run = job["say"].removeprefix(f"{self.call_me.capitalize()}, ")
            if job.get("retry"):
                self.ask_yes("", lambda again=self.desk.again: self.ask_again(again))
            self.remember(f"(The answer from {job['names']} arrived.)",
                          json.dumps({"action": "answer", "target": [], "details": "", "say": job["say"]}))
            self.save_event(say=job["say"])
        return {"open": self.open()}

    def open(self):
        """How many things the owner's side must keep asking for: answers, and runs whose end he wants to hear."""
        return self.desk.open() + len({*runs.watched(), *runs.fresh()})

    def ask_again(self, again):
        self.desk.ask(*again)
        return f"One moment, {self.call_me}."

    def read_all(self, form, heard):
        if not self.desk.last:
            return "There is no answer to read yet."
        return plain_speech(self.desk.last["full"]) or "There is only code or a table on your screen."

    def cancel(self, form, heard):
        names = self.desk.cancel()
        return f"Cancelled. {' and '.join(names)} won't answer." if names else "Nothing is open, so there is nothing to cancel."

    def who(self, form, heard):
        """Names for the ears, the whole list for the screen."""
        def lines(on):
            return [f"- {w.name[0].upper()}{w.name[1:]}: {w.about}" for w in self.workers.values() if w.on == on]
        self.screen = "\n".join(["You can ask:", *lines(True), f"- Claude: {self.claude.about}", "", "These come later:", *lines(False)])
        names = [*(w.name for w in self.workers.values() if w.on), "Claude"]
        return f"You can ask {', '.join(names[:-1])} and {names[-1]}."

    # --- facts, notes, wishes, files ------------------------------------------------------

    def status(self, form, heard):
        """Only facts that code reads at this moment."""
        parts = [f"{job['names']} has been working on your question for {time.time() - job['asked']:.0f} seconds."
                 for job in self.desk.working()]
        parts = [part[0].upper() + part[1:] for part in parts]
        if re.search(r"\b(gpu|memory|loaded|llm|model)\b", heard, re.IGNORECASE):
            names = {"jarvis": "my own model", **{w.model: w.name for w in self.workers.values() if w.key == w.model}}
            parts.append("Loaded now: " + " and ".join(names.get(name, name) for name in models.running()) + ".")
            free = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                  capture_output=True, text=True, check=True).stdout
            parts.append(f"{int(free.split()[0]) / 1024:.1f} gigabytes of GPU memory are free.")
        else:
            parts += self.run_status(heard)
        return " ".join(parts)

    # --- runs: code reads the sentence, and code reads the files ---------------------------------

    def project_names(self):
        return [name for folder in PROJECTS.iterdir() if folder.is_dir() for name in (folder.name, *called(folder))]

    def run_order(self, heard):
        """The finished form if the sentence is an order for a run, or None. The model has no say in this."""
        wanted, self.wanted = self.wanted, None
        names = self.project_names()
        lone = orders.LONE.fullmatch(heard)
        if lone:
            word = (lone[1] or lone[2]).lower()
            if word in ("run", "start", "launch") and self.that_script(heard):
                return {"action": "start_task", "say": self.start_code(self.that_script(heard))}
            if word == "cancel" and self.desk.working():
                return None
            return {"action": "clarify", "say": self.ask_what(word)}
        both = orders.stop_and_start(heard, names)
        if both:
            return {"action": "start_task", "say": self.safely(lambda: self.stop_and_start(*both))}
        what, problem = (wanted, "") if wanted and orders.only_a_run(heard, names) else orders.find(heard, names) or (None, "")
        if not what:
            path = self.coder_file(heard) or self.that_script(heard)
            return {"action": "start_task", "say": self.start_code(path)} if path else None
        if problem == "not now":
            say = "I can only do that right away, not later or under a condition. So I did nothing."
        elif problem == "two":
            say = "Those are two orders. Please give me one at a time. So far I did nothing."
        else:
            try:
                say = getattr(self, f"{what}_run")(heard)
            except runs.Refused as problem:
                say = str(problem)
        return {"action": RUN_ACTIONS[what], "say": say}

    def ask_what(self, word):
        self.wanted = {"stop": "freeze", "freeze": "freeze", "pause": "freeze", "end": "freeze", "kill": "kill", "resume": "resume",
                       "continue": "resume", "start": "start", "launch": "start", "begin": "start", "save": "save"}.get(word)
        return f"{word.capitalize()} what?"

    # What orders.py doesn't recognise can still be an order. Then code builds it, checks it, keeps it and asks. The model never asks that itself.

    def offer(self, what, heard):
        """ "Let's zoom run 3" -> "Shall I resume run 3?", with the order kept for his yes."""
        if orders.NOT.search(heard):
            return "Okay, I did nothing with your runs."
        try:
            if what == "start":
                folder = self.named_project(heard) or self.usual_project()
                return self.begin(folder, self.said_numbers(heard), sure=False) if folder else self.start_run(heard)
            if what == "kill" and re.search(r"\b(?:kill|abort|terminate|destroy|without)\b", heard, re.IGNORECASE):
                return self.kill_run(heard)              # that one needs "yes stop". "Stop" alone always means save and freeze
            if what == "resume":
                number = self.frozen_run(heard)
                runs.can_resume(number)
                return self.ask_order("run", f"Shall I resume run {number}?", None, [], lambda: self.resume_run(f"run {number}"), action="resume_task")
            number = self.which_run(heard)["number"]
            if what == "save":
                return self.ask_order("run", f"Shall I save a checkpoint of run {number}?", None, [], lambda: self.save_run(heard), action="save_run")
            return self.ask_order("run", f"Shall I save run {number} and stop it?", None, [], lambda: self.freeze_run(f"run {number}"), action="freeze_task")
        except runs.Refused as problem:
            return str(problem)

    def hidden_order(self, say, heard):
        """The model promises something, or asks if it should do it. Build the real order from that, or None."""
        said = " ".join(s for s in sentences(say) if PROMISE.search(s) or OFFER.search(s))
        if not said or orders.YES.fullmatch(heard):
            return None
        names = self.project_names()
        if TELL_WORDS.search(heard) and re.search(rf"\b{orders.END}\b", heard, re.IGNORECASE) or (
                TELL_WORDS.search(said) and orders.speaks_of_run(said + " " + heard, names) and re.search(rf"\b{orders.END}\b", said, re.IGNORECASE)):
            return self.offer_tell(heard)
        what = next((what for what, words in RUN_WORDS if re.search(rf"\b(?:{words})\b", said, re.IGNORECASE)), None)
        if what and (orders.speaks_of_run(said + " " + heard, names) or self.half_numbers(heard)) and not IN_GENERAL.search(heard):
            return self.offer(what, heard)
        for worker in self.workers.values():
            if worker.on and re.search(r"\bask", said, re.IGNORECASE) and self.named_in(worker, said) and self.named_in(worker, heard):
                return self.ask_order("run", f"Shall I ask {worker.name} that?", None, [],
                                      lambda: self.ask_model({"target": [worker.key], "details": heard}, heard), action="ask_model")
        if re.search(r"\b(?:note|write|remember)\b", said, re.IGNORECASE) and re.search(r"\b(?:note|write|remember)\b", heard, re.IGNORECASE):
            return self.ask_order("run", f"Shall I write that in the notes of {self.project_in(heard).name}?", None, [],
                                  lambda: self.save_note({"details": heard}, heard), action="save_note")
        return None

    def half_numbers(self, heard):
        """Do the owner's numbers fit the usual project? "20 episodes" does, "20 minutes" doesn't."""
        said, folder = self.said_numbers(heard), self.named_project(heard) or self.usual_project()
        try:
            return bool(said and folder and runs.plan(folder, said)[2]["bound"])
        except runs.Refused:
            return False

    def usual_project(self):
        """The project he talked about last, or the only one that can start."""
        known = runs_in()
        return self.project if self.project in known else known[0] if len(known) == 1 else None

    def which_run(self, heard):
        """The run that is going and that the owner means. Raises Refused if there is none."""
        number, folder, alive = orders.run_number(heard), self.named_project(heard), runs.going()
        if number is not None:
            if number not in runs.numbers():
                raise runs.Refused(self.unknown_run())
            if number not in [fact["number"] for fact in alive]:
                raise runs.Refused(f"Run {number} isn't going. {runs.sentence(runs.facts(number))}")
            alive = [fact for fact in alive if fact["number"] == number]
        if not alive:
            raise runs.Refused("No run is going.")
        if folder and alive[0]["project"] != folder.name:
            raise runs.Refused(f"No run of {folder.name} is going. Run {alive[0]['number']} of {alive[0]['project']} is.")
        return alive[0]

    def unknown_run(self):
        known = runs.numbers()
        return "I don't know that job. " + (f"The last run is {known[-1]}." if known else "There are no runs yet.")

    def freeze_run(self, heard):
        number = self.which_run(heard)["number"]
        say = runs.freeze(number)
        self.screen = runs.exact(runs.facts(number))
        return say

    def stop_and_start(self, what, first, second):
        """ "Stop the run and run 20,000 episodes": one order. Everything that needs a question comes before the stop."""
        if runs.going():
            self.which_run(first)                        # "stop run 2" while run 3 is going: refused
        folder = self.named_project(second) or self.named_project(first)
        if not folder:
            alive = runs.going()
            folder = next((f for f in runs_in() if alive and f.name == alive[0]["project"]), None) or self.usual_project()
        return self.begin(folder, self.said_numbers(second), stop=what) if folder else self.start_run(second)

    def kill_run(self, heard, then=None):
        fact = self.which_run(heard)
        step = runs.saved_at(fact)
        lost = f"Its last checkpoint is from {runs.count(step, fact['unit'])}, everything after that is lost" if step is not None else "It has no checkpoint, so everything is lost"
        self.ask_yes("stop", lambda: f"{runs.kill(fact['number'])} {self.safely(then) if then and not runs.going() else ''}".strip())
        return f"This kills run {fact['number']} of {fact['project']} without saving. {lost}. Say yes stop, or no."

    def frozen_run(self, heard):
        """The number of the run that the owner wants to go on with. Raises Refused."""
        number, folder = orders.run_number(heard), self.named_project(heard)
        if number is None:
            facts = [runs.facts(n) for n in runs.numbers()]
            waiting = [fact["number"] for fact in facts if fact["state"] == "frozen" and (not folder or fact["project"] == folder.name)]
            waiting = [n for n in waiting if not runs.is_closed(n)] or waiting       # a closed one only if there is no other
            if not waiting:
                raise runs.Refused(f"No run{' of ' + folder.name if folder else ''} is frozen.")
            return waiting[-1]
        if number not in runs.numbers():
            raise runs.Refused(self.unknown_run())
        return number

    def resume_run(self, heard):
        number = self.frozen_run(heard)
        say = runs.resume(number)
        self.screen = runs.exact(runs.facts(number))
        return say

    def start_run(self, heard):
        if self.coder_file(heard):
            return self.start_code(self.coder_file(heard))
        folder, said = self.named_project(heard), self.said_numbers(heard)
        if folder and folder not in runs_in() and self.newest_code(folder):
            return self.start_code(self.newest_code(folder))         # a new project: only the coder's script can be meant
        if not folder:
            other = re.search(r"\b(?!(?:this|the|that|my|new|a|our|same)\b)([a-z][\w-]*) project\b", heard, re.IGNORECASE) or re.search(
                r"\brun (?:of|for|in) (?:the |my )?(?!(?:it|this|that|mine)\b)([a-z][\w-]*)", heard, re.IGNORECASE)
            if other:
                return f"I don't know a project called {other[1]}."
            known = runs_in()
            if said and self.project in known:
                known = [self.project]                   # numbers without a name: the project he just talked about
            elif said and not orders.speaks_of_run(heard, self.project_names()):
                return self.ask_order("project", "Start what?", None, said)
            if len(known) != 1:
                if known:
                    self.ask_order("project", "", None, said)
                return f"Which project? I can start {' and '.join(f.name for f in known)}." if known else "No project has a task dot yaml yet, so there is nothing to start."
            folder = known[0]
        return self.begin(folder, said)

    def said_numbers(self, heard):
        """The numbers the owner wants. The ones in "I didn't say 10 seeds" don't count."""
        wanted, _ = orders.clauses(heard)
        return orders.numbers(wanted) + ([(1, ["agents"])] if orders.ONLY_ONE.search(wanted) else [])

    def ask_order(self, kind, question, folder, said, do=None, sure=True, stop=None, action="start_task", choice=()):
        """Ask the owner something, and keep the whole order until he answers. Every question about an order must come from here or from ask_yes."""
        self.pending = {"word": "", "kind": kind, "question": question, "folder": folder, "said": said, "do": do, "sure": sure, "stop": stop, "action": action, "choice": choice,
                        "until": time.monotonic() + YES_EXPIRES}
        return question

    def begin(self, folder, said, sure=True, stop=None):
        """Start a run with the owner's numbers, or ask the one thing that is still open. stop: he also ordered to "freeze" or "kill" the run that is going."""
        self.project = folder
        task, mismatch, found = runs.plan(folder, said)
        bound, took = found["bound"], found["took"] + " " if found["took"] else ""
        said = [(value, [name]) for name, value in bound.items()]            # from here on with the real names
        agents, what = task["numbers"].get("seeds", 1), runs.describe(task["numbers"])
        odd = self.odd_number(folder, bound)
        if odd:
            question, *choice = odd
            return took + self.ask_order("size", question, folder, said, sure=sure, stop=stop, choice=choice)
        if "first-seed" in bound and "seeds" not in bound and agents > 1:
            seed = bound["first-seed"]
            return took + self.ask_order("agents", f"Only seed {seed}, or {agents} agents starting at seed {seed}?", folder, said, sure=sure, stop=stop)
        launch = lambda: self.launch(folder, task, said, stop)
        unknown = self.not_approved(folder, task["command"])
        if unknown:
            return self.ask_code(unknown, launch)
        if mismatch:
            self.ask_yes("config", lambda: self.safely(launch))
            return f"{mismatch} Which one? To start with the number in the file, say yes config. For yours, change the file first."
        alive = runs.going()
        if alive and stop == "kill":
            return took + self.kill_run(f"run {alive[0]['number']}", launch)
        if alive and not stop:
            run = alive[0]
            now = f"Run {run['number']} of {run['project']} is already going" + (f": {runs.describe(run['task']['numbers'])}." if run["task"].get("numbers") else ".")
            if run["project"] == folder.name and run["task"].get("numbers") == task["numbers"]:
                return took + now + " That is what you asked for."
            return took + self.ask_order("replace", f"{now} Shall I stop it and start a new one of {folder.name} with {what or 'its usual command'}?",
                                         folder, said, lambda: self.launch(folder, task, said, "freeze"))
        if not sure:
            return took + self.ask_order("start", f"Shall I start a run of {folder.name}{' with ' + what if what else ''}?", folder, said, launch, sure=False, stop=stop)
        return took + launch()

    def launch(self, folder, task, said, stop=None):
        """Really start it. If the owner wants that, save and stop the run that is going first."""
        alive, before, stopped_for_new = runs.going(), "", None
        if stop and alive:
            number = alive[0]["number"]
            stopped = runs.freeze(number)
            if runs.going():
                return stopped
            stopped_for_new = number
            before = f"Run {number} is stopped{' and saved' if runs.has_checkpoint(number) else ''}. "
        elif stop == "freeze":
            before = "No run was going. "
        try:
            say = runs.start(folder, task)
        except runs.Refused as problem:
            return before + str(problem)
        if stopped_for_new:
            runs.close(stopped_for_new)
        self.sure_numbers.clear()
        self.started = {"number": runs.numbers()[-1], "folder": folder, "said": said, "at": time.monotonic()}
        return before + say

    def odd_number(self, folder, bound):
        """("20 or 20,000 episodes?", "episodes", 20, 20000) if a number is 100 times away from the last run and from the usual number in task.yaml.
        None if all are fine."""
        last, usual = runs.last_numbers(folder.name), runs.plan(folder, [])[0]["numbers"]
        for name, value in bound.items():
            before = last.get(name, 0)
            known = [number for number in (before, usual.get(name, 0)) if number > 0]
            near = lambda number: any(one / 100 < number < one * 100 for one in known)
            if before <= 0 or name.endswith("seed") or (name, value) in self.sure_numbers or near(value):
                continue
            word = "agents" if name == "seeds" else name.replace("-", " ").replace("_", " ")
            other = value * 1000 if value < before else value / 1000
            if type(value) is int and value > 0 and other == int(other) and near(other):
                return f"{value:,} or {int(other):,} {word}?", name, value, int(other)
            return f"Really {value:,} {word}? The last run had {before:,}.", name, value
        return None

    def right_size(self, pending, heard, new):
        """The owner's answer to "20 or 20,000 episodes?". None if it isn't one."""
        folder, said, (name, value, *other) = pending["folder"], pending["said"], pending["choice"]
        choices = [value, *other]
        chosen = next((number for number, words in new if number in choices or name in words or not words), None)
        if chosen is None and len(choices) == 2:
            small, big = sorted(choices)
            for words, choice in ((r"first", choices[0]), (r"second", choices[1]), (r"small\w*|less", small), (r"big\w*|larg\w*|more", big)):
                if re.search(rf"\b(?:{words})\b", heard, re.IGNORECASE):
                    chosen = choice
        if chosen is None and len(choices) == 1 and orders.YES.fullmatch(heard):
            chosen = value
        if chosen is None or "?" in heard:
            return None
        if chosen in choices:
            self.sure_numbers.add((name, chosen))
        rest = [(number, words) for number, words in new if number != chosen]
        return self.begin(folder, [one for one in said if one[1] != [name]] + [(chosen, [name])] + rest, pending["sure"], pending["stop"])

    def continue_order(self, pending, heard):
        """The owner's answer to a question about a start. None if he talks about something else."""
        kind, folder, said = pending["kind"], pending["folder"], pending["said"]
        yes, okay = orders.YES.fullmatch(heard), NOTHING_ASKED.fullmatch(heard)
        if time.monotonic() > pending["until"]:
            return "That was too long ago, so I did nothing. Please say the order again." if yes else None
        if pending["do"] and pending.get("again") == same_words(heard):
            return pending["do"]()                       # he said the same sentence once more
        if orders.NO.fullmatch(heard) and not okay:
            alive = runs.going() if kind == "replace" else []
            return f"Okay, run {alive[0]['number']} goes on." if alive else "Okay, I did nothing."
        found = orders.find(heard, self.project_names())
        if found and not (kind == "project" and found == ("start", "")):
            return None                                  # a whole new order
        if kind == "name" and not yes and not okay:
            name = re.sub(rf"^{ITS_NAME}", "", heard, flags=re.IGNORECASE)
            other = "?" in heard or STATUS.fullmatch(heard) or re.match(rf"{orders.POLITE}(?:ask|tell|make|create|read|write|who|what|how|why|let)\b", heard, re.IGNORECASE)
            return None if other or len(name.split()) > 6 else self.make_project(name)
        new = self.said_numbers(heard)
        if kind == "project":
            named = self.named_project(heard)
            return self.begin(named, said + new, pending["sure"], pending["stop"]) if named and len(heard.split()) <= 10 and "?" not in heard else None
        if kind == "size":
            say = self.right_size(pending, heard, new)
            if say:
                return say
        elif kind == "agents":
            task, _, _ = runs.plan(folder, said)
            agents, seed = task["numbers"]["seeds"], task["numbers"]["first-seed"]
            count = next((value for value, words in new if {"agent", "agents", "seeds"} & set(words)), None)
            if count is None and (any(value == agents for value, _ in new) or re.search(r"\b(all|the second)\b", heard, re.IGNORECASE)):
                count = agents
            if count is None and (re.search(r"\b(only|just|one|the first|single)\b", heard, re.IGNORECASE) or any(value == seed for value, _ in new)):
                count = 1
            if count and "?" not in heard:
                return self.begin(folder, [*said, *(n for n in new if n[0] not in (count, seed, agents)), (count, ["agents"])], pending["sure"], pending["stop"])
        elif yes and pending["do"]:
            return pending["do"]()
        if yes or okay:                                  # not an answer yet, so the order stays open
            self.pending = {**pending, "until": time.monotonic() + YES_EXPIRES}
            return pending["question"] if kind in ("agents", "size", "name") else "Is that a yes? " + pending["question"]
        if folder and new and "?" not in heard:          # "No, 20,000 episodes."
            try:
                return self.begin(folder, said + new, sure=False, stop=pending["stop"])
            except runs.Refused:
                return None
        return None

    def objection(self, heard):
        """ "I didn't say 10 seeds", right after a start: first say what is going, then offer to stop it and start the right one."""
        start, names = self.started, self.project_names()
        needs = orders.I_NEED.search(heard) and self.half_numbers(heard)      # "I told you I need 20 episodes"
        if not start or time.monotonic() - start["at"] > OBJECTS_WITHIN or not (orders.OBJECTION.search(heard) or needs) or heard.rstrip().endswith("?"):
            return None
        found, short = orders.find(heard, names), len(heard.split()) <= 6
        if found and found[0] != "start":
            return None
        alive = [fact for fact in runs.going() if fact["number"] == start["number"]]
        _, refused = orders.clauses(heard)
        new, about_agents = self.said_numbers(heard), re.search(r"\b(seeds?|agents?)\b", refused, re.IGNORECASE)
        if not alive or not (new or about_agents or found or orders.numbers(refused) or orders.START_WORD.search(heard)
                             or short and re.search(r"^\W*no\W*$|\b(wrong|not what|not right|not correct|incorrect|say that)\b", heard, re.IGNORECASE)):
            return None
        said = start["said"] + new
        try:
            _, _, plan = runs.plan(start["folder"], said)
            _, _, latest = runs.plan(start["folder"], new)
            if "first-seed" in plan["bound"] and "seeds" not in latest["bound"] and ("seeds" not in plan["bound"] or about_agents):
                said = [*said, (1, ["agents"])]          # he named one seed, so he means one agent
            task, _, _ = runs.plan(start["folder"], said)
            if task["numbers"] != alive[0]["task"].get("numbers"):
                return self.begin(start["folder"], said)
        except runs.Refused:
            pass                                         # a word nobody knows: ask below
        run = alive[0]
        return self.ask_order("replace", f"Run {run['number']} of {run['project']} is already going: {runs.describe(run['task'].get('numbers') or {})}. "
                              "Shall I stop it? Or tell me the right numbers.", start["folder"], start["said"], lambda: runs.freeze(run["number"]))

    def half_order(self, heard, model_agrees=False):
        """Numbers that fit a project, but no clear order: ask, and keep the order. None if it is something else."""
        wanted, _ = orders.clauses(heard)
        said, folder = self.said_numbers(heard), self.named_project(heard)
        if not said or heard.rstrip().endswith("?") or not (
                folder or orders.START_WORD.search(wanted) or model_agrees and self.half_numbers(heard)):
            return None
        folder = folder or self.usual_project()
        if folder not in runs_in():
            return None
        try:
            return self.begin(folder, said, sure=False)
        except runs.Refused:
            return None

    def tell_me(self, what, heard):
        """ "Tell me when run 2 is finished." Only promises what news() really does."""
        self.asked_to_tell, self.told_run = True, ""
        if what == "other":
            say, alive = "I can't do that yet. I can only tell you when a run has ended.", runs.going()
            if re.search(r"\bremind\b", heard, re.IGNORECASE) or not alive:
                return say
            return f"{say} {self.offer_tell(heard)}"
        number, folder, alive = orders.run_number(heard), self.named_project(heard), runs.going()
        if number is not None and number not in runs.numbers():
            return self.unknown_run()
        chosen = [f for f in alive if (number is None or f["number"] == number) and (not folder or f["project"] == folder.name)]
        if not chosen:
            return " ".join(self.run_status(heard)) if number is not None else "No run is going, so there is nothing to wait for."
        runs.watch(chosen[0]["number"])
        return f"Okay. I'll tell you when run {chosen[0]['number']} has ended."

    def offer_tell(self, heard):
        """The model promised to tell him something. The only thing that Jarvis can really tell is the end of a run."""
        alive = [fact["number"] for fact in runs.going() if orders.run_number(heard) in (None, fact["number"])]
        if not alive:
            return self.tell_me("end", heard)
        return self.ask_order("run", f"Shall I tell you when run {alive[0]} has ended?", None, [],
                              lambda: self.tell_me("end", f"run {alive[0]}"), action="tell_me")

    def safely(self, do):
        try:
            return do()
        except runs.Refused as problem:
            return str(problem)

    def save_run(self, heard):
        """ "Save everything, I'll be back later." Only says so if the files are really there."""
        if orders.run_number(heard) is not None or self.named_project(heard) and not re.search(r"\beverything\b", heard, re.IGNORECASE):
            self.which_run(heard)                        # raises Refused if that one isn't going
        wrote, problem = "", ""
        if re.search(r"\b(?:everything|all|later|back)\b", heard, re.IGNORECASE):
            try:
                place = self.place or self.project
                wrote = f"I wrote down where we are{': ' + place.name if place else ''}. " if self.write_down() else ""
            except OSError as error:
                print("writing down failed:", error, flush=True)
                problem = "I couldn't write down where we are. The reason is in my log. "
        saved, problems, alive = [], [], runs.going()
        for fact in alive:
            step = runs.save(fact["number"])
            fact = runs.facts(fact["number"])
            if step is None and fact["state"] not in ("running", "may be stuck"):
                saved.append(runs.sentence(fact))        # it ended by itself in this moment
            elif step is None:
                problems.append(f"Run {fact['number']} did not save, so I can't promise anything. {runs.sentence(fact)}")
            else:
                add_note(Path(fact["task"]["folder"]), runs.note(fact))
                saved.append(f"Everything is saved at {runs.count(step, fact['unit'])}. You can close me now.")
        if not alive:
            frozen = [fact for fact in map(runs.facts, runs.numbers()) if fact["state"] == "frozen" and not runs.is_closed(fact["number"])]
            if frozen:
                add_note(Path(frozen[-1]["task"]["folder"]), runs.note(frozen[-1]))
                step = runs.saved_at(frozen[-1])
                at = f" at {runs.count(step, frozen[-1]['unit'])}" if step is not None else ""
                return problem + wrote + f"No run is going. Run {frozen[-1]['number']} is already saved{at}. You can close me now."
            return problem + (f"{wrote}No run is going. You can close me now." if wrote else "No run is going, so there is nothing to save. You can close me now.")
        return problem + wrote + " ".join(problems + saved)

    def run_status(self, heard):
        """Sentences about the runs the owner asks for, failures first."""
        number, folder, known = orders.run_number(heard), self.named_project(heard), runs.numbers()
        if number is not None and number not in known:
            return [self.unknown_run()]
        found = [runs.facts(number)] if number is not None else [f for f in runs.going() if not folder or f["project"] == folder.name]
        if number is None:
            news = [f for f in runs.news() if not folder or f["project"] == folder.name]
            last = [f for f in map(runs.facts, reversed(known)) if f["state"] != "not started" and (not folder or f["project"] == folder.name)][:1]
            found = news + found or last
        if not found:
            return [f"{folder.name} has no runs yet." if folder else "No run is going."]
        return self.tell(found)

    def tell(self, found):
        """The sentences for the ears. The exact numbers and the end of a crash go on the screen. Marks what ended as told."""
        self.screen = "\n".join(filter(None, [self.screen, *map(runs.exact, found)])) or None
        self.told_about = found
        for fact in found:
            self.project = Path(fact["task"]["folder"])
            self.screen += self.run_words(fact)[1]
            if fact["state"] not in ("running", "may be stuck"):
                runs.mark_told(fact["number"])
        return [self.run_words(fact)[0] for fact in found]

    def run_words(self, fact):
        """(the sentence, the end of its output for the screen). A script without progress and numbers has only its output to show."""
        output = clean(runs.last_output(fact["number"]))
        plain = fact["state"] == "finished" and not fact["progress"] and output.strip()
        if not plain and fact["state"] not in ("crashed", "unknown", "failed a check"):
            return runs.sentence(fact), ""
        return runs.sentence(fact) + (" Its output is on your screen." if plain else ""), f"\n\nThe end of the output of run {fact['number']}:\n\n{output}"

    def run_news(self):
        return self.tell(runs.news())

    # code that a model wrote: only in the box, and the first time only after the owner's yes

    def coder_file(self, heard):
        """The coder's file that the owner wants to run: "run the script plot rewards"."""
        words = re.findall(r"[a-z0-9]+", heard.lower())
        if not re.match(rf"{orders.POLITE}(run|start|execute|launch|try)\b", heard, re.IGNORECASE) or "?" in heard or orders.NOT.search(heard) or not {"script", "code", "coder", "file", "program"} & set(words):
            return None
        found = [path for path in PROJECTS.glob("*/coder-*") if path.is_file() and not path.is_symlink() and path.suffix in CODE_ENDINGS
                 and set(re.findall(r"[a-z0-9]+", path.stem.lower())) - {"coder"} <= set(words)]
        return max(found, key=lambda path: len(path.stem), default=None)

    def newest_code(self, folder):
        """The last script that the coder wrote in this project, or None."""
        found = [path for path in folder.glob("coder-*") if path.is_file() and not path.is_symlink() and path.suffix in CODE_ENDINGS]
        return max(found, key=lambda path: path.stat().st_mtime, default=None)

    def that_script(self, heard):
        """ "Run the coder's script", "run it in the box": the newest one of the project he is in."""
        folder = self.named_project(heard) or self.place
        script = re.fullmatch(rf"{orders.POLITE}(?:run|start|execute|launch|try)\W+(?:(?:the|that|this|his|its|new|last|latest|coder's)\W+)*(?P<what>script|code|program|it|that|this)\b"
                              rf"(?:\W+(?:in|inside|the|closed|box|sandbox|now|please|again|jarvis|of|for|project|{orders.named(self.project_names())})\b)*\W*", heard, re.IGNORECASE)
        if not folder or not script or script["what"].lower() in ("it", "that", "this") and folder in runs_in():
            return None                                  # "run it" in rl-lab can mean its training
        return self.newest_code(folder)

    def start_code(self, path):
        folder, venv, shared = path.parent, path.parent / ".venv/bin/python", runs.wrapper.PYTHON / "bin/python"
        program = "/usr/bin/bash" if path.suffix == ".sh" else str(venv) if venv.exists() else str(shared) if shared.exists() else "/usr/bin/python3"

        def start():
            say = runs.start(folder, {"goal": f"Run {path.name}", "command": [program, path.name], "done_when": [{"exit_code": 0}]})
            runs.watch(runs.numbers()[-1])               # often over in a second, and he waits for the result
            return say
        if self.not_approved(folder, [path.name]):
            return self.ask_code(path, start)
        return self.safely(start)

    def not_approved(self, folder, command):
        """The first file in the command that a model wrote and that the owner hasn't said yes to. A changed file needs a new yes."""
        known, root = coder_files(), folder.resolve()
        inside = [path for path in folder.glob("coder-*") if path.stem in " ".join(command)]          # "python3 -m coder-scan", "bash -c ..."
        for path in [*(folder / part for part in command), *inside]:
            if path.is_file() and path.resolve().is_relative_to(root) and ".venv" not in Path(os.path.normpath(path)).relative_to(folder).parts:
                entry = known.get(sha256(path))
                if (entry or path.name.startswith("coder-")) and not (entry and entry["ok"]):
                    return path
        return None

    def ask_code(self, path, start):
        asked = sha256(path)
        about = coder_files().get(asked, {}).get("about", "")
        first = re.split(r"(?<=[.!?])\s", about)[0]
        says = f"The coder says: {first}" if about else "I don't know what it does, because it was changed after the coder wrote it."

        def yes():
            if sha256(path) != asked:
                return "The file changed after my question, so I started nothing. Please ask again."
            known = coder_files()
            known[asked] = {"file": str(path), "about": about, "ok": True}
            save_coder_files(known)
            return self.safely(start)
        self.ask_yes("run", yes)
        return f"This runs {path.name}, which a model wrote, in the closed box. {says} Say yes or no."

    # --- projects, and where they both are ------------------------------------------------------

    def project_order(self, heard):
        """ "Make a new project called port scan." What Jarvis says, or None if it is something else."""
        found = NEW_PROJECT.fullmatch(heard)
        if not found or not found["new"] and not re.match(ITS_NAME, found["rest"], re.IGNORECASE):
            return None
        if orders.taken_back(found["rest"]):
            return "Okay, I made nothing."
        name = re.sub(rf"^{ITS_NAME}|^\W+", "", found["rest"], flags=re.IGNORECASE)
        if re.match(r"(?:for|about|to|in|on|that|with|where|and|so|please|now|jarvis|one day|some\w*|soon|later|today|tomorrow|next|like|folder)\b", name, re.IGNORECASE):
            name = ""                                    # "a new project for scanning ports" has no name yet
        return self.make_project(name)

    def new_project(self, form, heard):                  # the model thinks so, but he gave no clear name
        if orders.NOT.search(heard):
            return "Okay, I made nothing."
        if heard.rstrip().endswith("?"):                 # "How do I make one?"
            return "To make a new project, begin with: make a new project called, and then its name."
        return self.make_project("")

    def make_project(self, said):
        """A folder with git and NOTES.md. Never overwrites anything. Says the name back, because it can be heard wrong."""
        name, *rest = re.split(r"[.!?;,]+(?:\s+|$)", said.strip(), maxsplit=1)
        rest = re.sub(r"\b(?:please|jarvis|thanks|thank you|sir|now)\b|\W", "", " ".join(rest), flags=re.IGNORECASE)
        words = [word for word in re.findall(r"[a-z0-9]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", re.sub(r"['’]", "", name)).lower()) if word not in ("dash", "hyphen", "please")]
        words = words[1:] if words[:1] in (["the"], ["a"]) else words
        words = words[:-1] if words[-1:] == ["project"] else words
        again = lambda why: self.ask_order("name", f"{why}What should the new project be called?", None, [], action="new_project")
        if not words:
            return again("")
        if len(words) > 4 or len("-".join(words)) > 40:
            return again("That name is too long, so I made nothing. ")
        name, plain = "-".join(words), "".join(words)
        if len(plain) < 2 or orders.only_filler(" ".join(words), []) or (len(words) == 1 and NO_PROJECT_NAME.fullmatch(name)) or workers.find_worker({**self.workers, "claude": self.claude}, plain)[1]:
            return again(f"I can't use the name {name}, because I would mix it up with other words. ")
        same = next((path.name for path in PROJECTS.iterdir() if plain in ["".join(re.findall(r"[a-z0-9]+", one.lower())) for one in (path.name, *(called(path) if path.is_dir() else []))]), None)
        if same:
            return f"There is already something called {same} in the projects. I changed nothing."
        folder = PROJECTS / name
        folder.mkdir()                                   # fails if it is there, so nothing is ever overwritten
        try:
            with open(folder / "NOTES.md", "x") as file:
                file.write(f"# Notes of {name}\n\n")
            for command in (["init", "-q"], ["add", "NOTES.md"], ["commit", "-q", "-m", "New project, made by Jarvis"]):
                subprocess.run(["git", "-C", str(folder), "-c", "user.name=jarvis", "-c", "user.email=jarvis@localhost", *command], check=True, capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError) as error:
            shutil.rmtree(folder, ignore_errors=True)    # half made, a moment ago
            print("new project:", error, flush=True)
            return f"Something went wrong with the new project {name}. The reason is in my log."
        self.place = self.project = folder
        return f"I made a new project called {name}, with git and notes." + (" I did only that. Please say the rest again." if rest else "")

    def save_order(self, heard):
        """ "Save the plan in the notes", "save that answer". What Jarvis says, or None if it is something else."""
        if self.wanted == "save" and not re.match(rf"{orders.POLITE}save\b", heard, re.IGNORECASE):
            heard = f"save {heard}"                      # the answer to "Save what?"
        found = SAVE_ANSWER.fullmatch(heard)
        if not found:
            return None
        rest = re.sub(rf"\b(?:{orders.named(self.project_names())})\b", " ", found["rest"].lower())
        if set(re.findall(r"[a-z0-9]+", rest)) - SAVE_FILLER or found["bare"] and "note" not in rest:
            return None
        self.wanted, who = None, (found["who"] or found["who2"] or found["who3"] or "").lower()
        return self.save_answer(heard, "" if who in ("he", "she", "it") else who, found["kind"] or "answer")

    def save_answer(self, heard, who="", kind="answer"):
        """Code copies the full answer into NOTES.md, word for word."""
        worker = workers.find_worker({**self.workers, "claude": self.claude}, who)[0] if who else self.workers["planner"] if kind.lower() == "plan" else None
        if who and not worker:
            return f"I don't know anyone called {who}, so I saved nothing. You can say: who can I ask?"
        if worker and any(worker.name in job["names"] for job in self.desk.working()):
            return f"{worker.name[0].upper()}{worker.name[1:]} is still working on it. Please ask me again when the answer is there."
        last = self.desk.exchanges.get(worker.key) if worker else self.desk.last
        if not last and not who:
            last = self.desk.last                        # "the plan" can be from Qwen
        if not last:
            return f"{worker.name[0].upper() + worker.name[1:] + ' has not' if who else 'No model has'} answered anything yet, so there is nothing to save."
        worker = last["worker"]
        folder = self.named_project(heard) or self.place or (PROJECTS / last["project"] if last.get("project") else PROJECTS / "scratch")
        model = self.workers[worker.model].name if worker.model in self.workers and worker.key != worker.model else ""
        what = f"{worker.name}'s {'plan' if worker.key == 'planner' else 'answer'}"
        try:
            folder.mkdir(exist_ok=True)
            new = add_answer(folder, worker.name + (f" ({model})" if model else ""), last["messages"][-2]["content"], last["full"])
        except OSError as error:
            print("saving an answer failed:", error, flush=True)
            return f"I couldn't write in the notes of {folder.name}. The reason is in my log."
        return f"I saved {what} in the notes of {folder.name}, word for word." if new else f"{what[0].upper()}{what[1:]} is already in the notes of {folder.name}."

    def write_down(self):
        """Where they both are, for the next start: the project, the last answer, and the runs that are going or frozen. False if there is nothing."""
        last, place = self.desk.last, self.place or self.project
        numbers = [fact["number"] for fact in map(runs.facts, runs.numbers()) if fact["state"] in ("running", "may be stuck", "frozen") and not runs.is_closed(fact["number"])]
        path = workers.ANSWERS.with_name("where.json")
        if not (last or place or numbers):
            return False
        answer = {**last, "worker": last["worker"].key, "waits": False} if last else None
        new = path.with_suffix(".new")
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
            json.dump({"project": place and place.name, "runs": numbers, "answer": answer}, file)
        new.replace(path)
        return True

    def pick_up(self):
        """At the start: what write_down() kept, in one or two sentences, once. Every fact is read again from the files."""
        path = workers.ANSWERS.with_name("where.json")
        try:
            text = path.read_text()
            path.unlink()
            kept = json.loads(text)
        except OSError:
            return
        folder, answer = PROJECTS / kept["project"] if kept["project"] else None, kept["answer"]
        if folder and folder.is_dir():
            self.place = self.project = folder
        else:
            folder = None
        worker = answer and {**self.workers, "claude": self.claude}.get(answer["worker"])
        if worker:                                       # so "save that answer" and "ask it to explain more" still work
            self.desk.last = self.desk.exchanges[worker.key] = {**answer, "worker": worker}
        facts = [runs.facts(number) for number in kept["runs"] if number in runs.numbers() and not runs.is_closed(number)]
        facts = [fact for fact in facts if fact["state"] in ("running", "may be stuck", "frozen")]        # what ended since then is news, and comes by itself
        was = [f"we worked on {folder.name}"] if folder else []
        was += [f"the last answer was from {worker.name}"] if worker else []
        say = [f"Last time {' and '.join(was)}."] if was else []
        if facts:
            fact = next((fact for fact in reversed(facts) if fact["state"] != "frozen"), facts[-1])
            say.append(f"Run {fact['number']} of {fact['project']} is " + (f"frozen{runs.at(fact)}." if fact["state"] == "frozen" else f"still going{runs.at(fact, ', at ')}."))
        if say:
            full = [*map(runs.exact, facts), *([f"The question was: {answer['messages'][-2]['content']}\n\n{answer['full']}"] if worker else [])]
            self.desk.announce("the last time", " ".join(say), False, "\n\n".join(full))
        for fact in facts:
            if fact["state"] == "frozen":
                runs.mark_told(fact["number"])           # or he says it twice

    def save_note(self, form, heard):
        found = SAVE_ANSWER.fullmatch(heard)
        if found and not found["bare"] and self.desk.last:       # nearly "save the plan": no model may write it again in its own words
            who = (found["who"] or found["who2"] or found["who3"] or "").lower()
            return self.ask_order("run", f"Shall I save the last {(found['kind'] or 'answer').lower()} in the notes of {self.project_in(heard).name}?", None, [],
                                  lambda: self.save_answer(heard, "" if who in ("he", "she", "it") else who, found["kind"] or "answer"), action="save_note")
        note = " ".join(form["details"].split()) or heard
        folder = self.project_in(heard)
        folder.mkdir(exist_ok=True)
        add_note(folder, note)
        return f"I wrote it in the notes of {folder.name}."

    def wish(self, form, heard):
        if not WISH.search(heard):
            return self.talk({**form, "action": "clarify", "say": ""}, heard)
        if DELETE.search(heard) or re.search(r"\bkill\b", heard, re.IGNORECASE):
            return "I never delete a file or kill a run without your yes."
        if NOT_MY_VOICE.search(heard) or re.search(r"\b(?:runs?|training|finish\w*)\b", heard, re.IGNORECASE) or not ABOUT_TALKING.search(heard):
            return "I can't do that yet, so I didn't write it down. I can only change how I answer you."
        if len(self.wishes()) >= 30:
            return "I already keep thirty wishes, so I didn't save this one. The file is wishes dot M D."
        with open(WISHES, "a") as file:
            file.write(f"- {' '.join(heard.split())[:300]}\n")
        return "Noted."

    def delete_files(self, form, heard):
        """Finds real files by name in the projects, and asks. A yes moves them to the trash folder."""
        if not DELETE.search(heard):
            return self.talk({**form, "action": "clarify", "say": ""}, heard)
        words = set(re.findall(r"[a-z0-9]+", heard.lower()))
        found = [path for path in PROJECTS.glob("*/**/*")
                 if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(PROJECTS.resolve())
                 and not any(part.startswith(".") for part in path.relative_to(PROJECTS).parts)
                 and set(re.findall(r"[a-z0-9]+", path.stem.lower())) <= words]
        most = max((len(re.findall(r"[a-z0-9]+", path.stem.lower())) for path in found), default=0)
        found = [path for path in found if len(re.findall(r"[a-z0-9]+", path.stem.lower())) == most]     # the closest name
        if not found:
            return "I found no file with that name in the projects. Nothing was deleted."
        size = sum(path.stat().st_size for path in found)
        names = ", ".join(f"{path.name} from {path.relative_to(PROJECTS).parts[0]}" for path in found[:3])
        more = f" and {len(found) - 3} more" if len(found) > 3 else ""
        same = {path: path.stat() for path in found}
        self.ask_yes("delete", lambda: self.move_to_trash(same))
        return (f"This deletes {len(found)} file{'s' if len(found) > 1 else ''}, {size / 1000:.1f} kilobytes: "
                f"{names}{more}. Say yes delete, or no.")

    def move_to_trash(self, found):
        """found: {path: how it was at the question}. A run could have put another file or a link there since then."""
        folder = TRASH / f"{datetime.datetime.now():%Y-%m-%d_%H-%M-%S}"
        for path, before in found.items():
            now = path.lstat() if path.exists() else None
            if not now or (now.st_ino, now.st_size, now.st_mtime_ns) != (before.st_ino, before.st_size, before.st_mtime_ns) or not path.resolve().is_relative_to(PROJECTS.resolve()):
                return f"{path.name} changed after my question, so I deleted nothing. Please ask again."
        for path in found:
            place = folder / path.relative_to(PROJECTS)
            place.parent.mkdir(parents=True, exist_ok=True)
            path.rename(place)
        self.save_event(deleted=[str(path) for path in found], trash=str(folder))
        return f"Moved {len(found)} file{'s' if len(found) > 1 else ''} to the trash folder."
