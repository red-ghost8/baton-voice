"""Cleans what Jarvis is about to say. Code does this, because the small model doesn't count or remember."""
import re

# Sentences that say nothing. A whole sentence goes if it matches.
EMPTY = re.compile(
    r"how (can|may|could) i (help|assist)|what (can|would you like me to) (i )?do for you"
    r"|(i am|i'm) (here|ready|happy|glad|available) to (help|assist|answer|listen)"
    r"|(let me know|feel free|just (ask|say|tell me)) (if|to|when|what|and)\b"
    r"|is there (anything|something) else|(anything|something) else (i can|you)"
    r"|what (else )?(would|do) you (like|want|need) (to know|to do|help|me to|to (talk|discuss))", re.IGNORECASE)
# A normal answer does nothing, so it may not claim or promise that it did.
PROMISE = re.compile(r"\bnoted\b|\b(i will|i'll|i am going to|i'm going to)\b(?! (not|never)\b)"
                     r"|\bi(?:'ve| have)? (now |just )?(saved|deleted|removed|started|stopped|asked|frozen|changed|updated)\b",
                     re.IGNORECASE)
# He offers to do something: "Shall I ...?", "Do you want to stop the run?" Only code may ask that, because only code keeps the order for the yes.
OFFER = re.compile(r"^(?!\W*(?:what|which|where|how|who|when|why)\b).*\b(?:(?:do|did) you want(?: me)?|would you like(?: me)?|shall i|should i|want me|may i|can i|did you mean)\b.*\?"
                   r"|^\W*(?:start|stop|freeze|resume|continue|kill|save|launch|run)\b.*\?", re.IGNORECASE)
# The model never sees a run. If the owner asked about his own run and the answer says how it is doing, brain.py reads the files instead.
RUN_CLAIM = re.compile(r"\b((the|your|this) (\w+ )?(run|training|job|reward)s?|(run|job) (number )?\d+)( is| are| has| have| was)?( been)?( now| still| already)? "
                       r"(finished|done|complete\w*|running|going|stuck|crashed|stopped|improving|better|frozen)\b", re.IGNORECASE)
SIR_EVERY = 5                # "sir" at most once in this many answers


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def can_be_spoken(text):
    return bool(re.search(r"[A-Za-z0-9]", text))


def clean(text):
    """Remove control characters, but keep line breaks."""
    return "".join(c for c in str(text) if c.isprintable() or c == "\n")


def plain_speech(markdown):
    """A full answer for the ears: no code, tables or Markdown signs."""
    text = re.sub(r"```.*?(```|$)", "\nThere is code on your screen.\n", markdown, flags=re.DOTALL)
    text = re.sub(r"(^[ \t]*\|.*\n?)+", "There is a table on your screen.\n", text, flags=re.MULTILINE)
    text = re.sub(r"^[ \t]*(#+|[-*+]|>)[ \t]+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    lines = [re.sub(r"[*`_#]", "", line).strip() for line in text.splitlines()]
    return " ".join(line if line[-1] in ".!?:," else line + "." for line in lines if can_be_spoken(line))


class Replies:
    """Tidies what Jarvis says himself, and counts "sir". Other models' words never come through here."""

    def __init__(self):
        self.since_sir = 0               # answers since the last "sir", fixed lines included

    def tidy(self, text, call_me):
        """A normal answer."""
        text = " ".join(re.sub(r"[*#`]", "", clean(text)).split())
        real = [s for s in sentences(text) if not EMPTY.search(s)]
        kept = [s for s in real if not PROMISE.search(s) and not OFFER.search(s)]
        text = " ".join(kept) or ("Okay. I didn't change anything." if real else "I'm listening.")
        sir = re.escape(call_me)
        # an opening like "Yes sir," or "Sir," always goes; "Yes" itself may be the answer
        text = re.sub(rf"^(?:(?:hey|hello|hi)?,? ?{sir}\b[,.!]?\s+)+", "", text, flags=re.IGNORECASE)
        text = re.sub(rf"^(yes|no|understood|certainly),? {sir}\b", r"\1", text, flags=re.IGNORECASE)
        text = re.sub(r"^[\s,.!?]+", "", text)
        text = text[:1].upper() + text[1:]
        return text if can_be_spoken(text) else "I'm listening."

    def sir_allowed(self):
        """Call once for every answer. True if this one may have a "sir"."""
        self.since_sir += 1
        return self.since_sir >= SIR_EVERY

    def limit_sir(self, text, call_me):
        """Keep one "sir" if it is allowed now, and take out the others."""
        found = list(re.finditer(rf",? ?\b{re.escape(call_me)}\b", text, re.IGNORECASE))
        if self.sir_allowed() and found:
            self.since_sir = 0
            found = found[1:]
        if not found:
            return text
        for match in reversed(found):
            text = text[:match.start()] + text[match.end():]
        text = re.sub(r"^[\s,.!?]+", "", text)
        return text[:1].upper() + text[1:]

    def opening(self, text, call_me):
        """Put "Sir," before another model's answer, if it is allowed now. The answer itself stays as it is."""
        if not self.sir_allowed():
            return text
        self.since_sir = 0
        if re.match(r"(The|There|These) ", text):
            text = text[0].lower() + text[1:]
        return f"{call_me.capitalize()}, {text}"
