"""Hands-free listening: waits for "Hey Jarvis", then takes turns with the owner.

Sound lives in memory only, for as long as one sentence. Nothing here writes or
sends audio; only the text of what the owner said to Jarvis goes to jarvisd.
"""
import collections
import datetime
import queue
import re
import time
from concurrent.futures import ThreadPoolExecutor

import numpy

import speech

BLOCK = 1280                 # 80 ms, the size the wake word model wants
SPEAKING = 0.5               # voice detector: from here on someone is talking
EARLY = 0.25                 # seconds of silence before we start transcribing on a guess
SHORTEST = 3                 # blocks of speech; less than this is a click or a cough
LONGEST = 60                 # seconds in one turn
UNFINISHED = 2.5             # seconds of silence to wait if the text stops in the middle: "how-"
THINKING = 1.6               # and if it ends with a word like "and" or "called": he is probably looking for the next one
NEWS_EVERY = 1               # seconds between questions to jarvisd, only while an answer is open
PAUSE = 1                    # seconds without talk before Jarvis may speak an answer by himself
FOLLOW_UP = 15               # seconds to listen after that, if he was waiting for his name
DEAF_AFTER = 0.3             # seconds after Jarvis spoke, so the room's echo is not heard as the owner
TALKS_OVER = 10              # blocks of the owner's voice (0.8 s) that make Jarvis stop and listen
AS_LOUD = 0.3                # quieter than this share of the owner's usual voice is not the owner, but sound from his headphones

# "j...s" because a short "Jarvis" is often heard as Jervis or Jarvs
CUT_OFF = re.compile(r"(-|–|—|\.\.|…)\s*$")            # how Whisper writes that
MORE_COMES = re.compile(r"\b(and|or|but|because|with|to|the|an?|of|if|than|from|called|named|my|your)[\s,.]*$", re.IGNORECASE)
STOP = re.compile(r"\W*((okay|ok|hey|please|no|j\w+s)\W+){0,3}(stop|quiet|be quiet|enough)"
                  r"(\W+(it|please|talking|jarvis|stop))*\W*", re.IGNORECASE)
NAME = re.compile(r"\W*(hey|hi|hello|okay|ok)?\W*jarvis\b\W*", re.IGNORECASE)
WAKE_UP = re.compile(r"(please )?wake up\W*", re.IGNORECASE)
THATS_ALL = re.compile(r"\W*((okay|ok|and|so|alright|no)\W+){0,3}((yeah|well)\W+(?=.*\ball\b))?(that's|that is|thats) (all|it)"
                       r"(\W+(for now|for today|thanks|thank you|jarvis))*\W*", re.IGNORECASE)
GOODBYE = re.compile(r"\W*((okay|ok|and|so|well|alright|thanks|thank you)\W+(jarvis\W+)?){0,3}"
                     r"((good ?)?bye|good ?night|see you( later| tomorrow| soon)?)"
                     r"(\W+(bye|jarvis|sir|for now|now|good ?night))*\W*", re.IGNORECASE)
NOTHING_ASKED = re.compile(r"\W*(okay|ok|all ?right|right|i see|got it|h?mm+|mhm|yeah|yep|cool|nice|good|fine|great|perfect)"
                           r"(\W+(okay|ok|right|yeah|cool|nice|good|fine|great|perfect|jarvis))*\W*", re.IGNORECASE)


def loudness(block):
    return float(numpy.sqrt(numpy.mean(block.astype(numpy.float32) ** 2)))


class Microphone:
    """Blocks of 16 kHz sound. A muted or missing headset gives silence, not an error."""

    def __init__(self):
        self.blocks = queue.Queue(maxsize=250)          # 20 seconds
        self.stream = None
        self.open()

    def open(self):
        import sounddevice
        if self.stream:
            self.stream.close()
        self.stream = sounddevice.InputStream(samplerate=speech.RATE, channels=1, dtype="int16",
                                              blocksize=BLOCK, callback=self._heard)
        self.stream.start()

    def _heard(self, data, *_):
        try:
            self.blocks.put_nowait(data[:, 0].copy())
        except queue.Full:
            pass

    def read(self):
        try:
            return self.blocks.get(timeout=2)
        except queue.Empty:
            self.open()                                 # the headset may have been unplugged
            return numpy.zeros(BLOCK, numpy.int16)

    def drain(self):
        while not self.blocks.empty():
            self.blocks.get_nowait()


class VoiceDetector:
    """Is someone talking? Silero VAD, the copy that comes with faster-whisper."""

    def __init__(self):
        import faster_whisper
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        path = faster_whisper.utils.get_assets_path() + "/silero_vad_v6.onnx"
        self.model = onnxruntime.InferenceSession(path, options, providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self):
        self.h = self.c = numpy.zeros((1, 1, 128), numpy.float32)
        self.rest = numpy.zeros(64, numpy.float32)      # it needs the 64 samples before each part

    def __call__(self, block):
        """Highest chance of speech in this block, 0 to 1."""
        self.rest = numpy.concatenate([self.rest, block.astype(numpy.float32) / 32768])
        best = 0.0
        while len(self.rest) >= 64 + 512:
            chance, self.h, self.c = self.model.run(
                None, {"input": self.rest[None, :576], "h": self.h, "c": self.c})
            best = max(best, float(chance.max()))
            self.rest = self.rest[512:]
        return best


class WakeWord:
    """Hears "Hey Jarvis"."""

    def __init__(self):
        from openwakeword.model import Model
        folder = speech.SPEECH / "wake"
        self.model = Model(wakeword_models=[str(folder / "hey_jarvis_v0.1.onnx")], inference_framework="onnx",
                           melspec_model_path=str(folder / "melspectrogram.onnx"),
                           embedding_model_path=str(folder / "embedding_model.onnx"))

    def __call__(self, block, threshold):
        if max(self.model.predict(block).values()) < threshold:
            return False
        self.model.reset()
        return True


class Ears:
    """The listening loop. `jarvis` is the client: is_on(), start(), ask(), info, voice_name."""

    def __init__(self, jarvis, show=print):
        self.jarvis, self.show = jarvis, show
        self.microphone, self.wake_word, self.is_voice = Microphone(), WakeWord(), VoiceDetector()
        self.whisper = self.tiny = self.voice = self.player = None
        self.listen_pool, self.stop_pool = ThreadPoolExecutor(1), ThreadPoolExecutor(1)

    def run(self, awake=False, just_started=False):
        if awake:
            self.wake_up(just_started)
            self.converse(greeted=True)
        self.show("Waiting for \"Hey Jarvis\".")
        checked = last_talk = time.monotonic()
        while True:
            block, now = self.microphone.read(), time.monotonic()
            if self.wake_word(block, self.jarvis.info["wake_threshold"]):
                fresh = not (self.voice and self.jarvis.is_on())
                if not fresh or self.wake_up():
                    self.converse(greeted=fresh)
                self.show("Waiting for \"Hey Jarvis\".")
                continue
            if self.voice and self.jarvis.open:
                if self.is_voice(block) >= SPEAKING:
                    last_talk = now
                elif now - last_talk >= PAUSE and self.speak_news(now):
                    self.converse(greeted=True, silence=FOLLOW_UP)
                    self.show("Waiting for \"Hey Jarvis\".")
                    continue
            if self.voice and now - checked > 5:
                checked = now
                if not self.jarvis.is_on():             # jarvis stop: give the memory back
                    self.whisper = self.tiny = self.voice = None

    def wake_up(self, just_started=False):
        """Start whatever isn't running yet, then greet. False if that failed."""
        was_on, sir, name = self.jarvis.is_on(), self.jarvis.info["call_me"], self.jarvis.voice_name
        waiting = speech.play_line(name, f"One moment, {sir}.")
        with ThreadPoolExecutor() as pool:
            started = pool.submit(lambda: was_on or self.jarvis.start())
            whisper = pool.submit(speech.load_whisper, "small.en")
            tiny = pool.submit(speech.load_whisper, "tiny.en", 2)
            voice = pool.submit(speech.Voice, name, sir)
        if waiting:
            waiting.wait()
        if not started.result():
            sorry = speech.play_line(name, f"{sir.capitalize()}, I could not start.")
            if sorry:
                sorry.wait()
            return False
        self.whisper, self.tiny, self.voice = whisper.result(), tiny.result(), voice.result()
        speech.transcribe(self.whisper, numpy.zeros(speech.RATE, numpy.int16), None)
        hour = datetime.datetime.now().hour
        part = "morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 18 else "evening"
        self.say(f"Yes {sir}." if was_on and not just_started else f"Good {part}, {sir}.")
        return True

    def say(self, text):
        self.player = speech.Player(self.voice.rate, self.voice.pieces(text))

    asked_news = 0

    def speak_news(self, now):
        """Speak an answer that the owner is waiting for, if there is one. True if it did."""
        if not self.jarvis.open or now - self.asked_news < NEWS_EVERY:
            return False
        self.asked_news = now
        news = self.jarvis.news()
        if not news:
            return False
        self.show((news.get("full", "") + "\n\n" if news.get("full") else "") + f"Jarvis: {news['say']}", private=True)
        self.say(news["say"])
        return True

    # --- one conversation ------------------------------------------------------------

    def converse(self, greeted, silence=None):
        """Take turns until the owner says "that's all" or is quiet for a while."""
        info = self.jarvis.info
        self.show("Listening.")
        self.microphone.drain()
        self.is_voice.reset()
        before = collections.deque(maxlen=10)           # the 0.8 s before speech was noticed
        heard, spoken_blocks, guess = [], 0, None       # the turn the owner is in now
        now = quiet_since = time.monotonic()
        deaf_until = last_talk = 0
        answer_name_at = None if greeted else now + 0.7
        while True:
            block, now = self.microphone.read(), time.monotonic()
            if self.player:
                if self.player.busy():
                    if self.interrupted(block) and not self.player.cut_off:
                        self.player.cut()
                        self.show("(cut off)")
                        self.cut = True
                    continue
                self.player = None
                self.is_voice.reset()
                before.clear()
                before.extend(self.just_before)         # his first word may be in here already
                self.stop_blocks, self.stop_check = [], None
                quiet_since, deaf_until = now, now + DEAF_AFTER
                if self.over:                           # the owner is already talking: go on from his first word
                    heard, spoken_blocks, guess = self.over, self.over_talk, None
                    last_talk, deaf_until = now - self.over_quiet * BLOCK / speech.RATE, 0
                    answer_name_at = None
                self.over, self.over_talk, self.over_quiet = [], 0, 0
                self.just_before.clear()
            if now < deaf_until:
                before.append(block)
                continue
            talking = self.is_voice(block) >= SPEAKING
            if talking:
                self.levels.append(loudness(block))

            if not heard:
                before.append(block)
                if talking:
                    heard, spoken_blocks, guess = list(before), 1, None
                    last_talk, answer_name_at = now, None
                elif answer_name_at and now >= answer_name_at:
                    answer_name_at = None               # he only said the name
                    self.say(f"Yes {info['call_me']}.")
                elif now - quiet_since > (silence or info["session_silence"]):
                    return
                elif now - max(quiet_since, last_talk) >= PAUSE:
                    self.speak_news(now)
                continue

            heard.append(block)
            if talking:
                spoken_blocks += 1
                last_talk = now
            too_long = len(heard) * BLOCK > LONGEST * speech.RATE
            if talking and not too_long and guess:
                guess.cancel()                          # he goes on: nobody needs the early text any more
                guess = None
            quiet = now - last_talk
            if guess is None and (quiet >= EARLY or too_long):
                if spoken_blocks < SHORTEST:
                    heard = []
                    continue
                guess = self.listen_pool.submit(
                    speech.transcribe, self.whisper, numpy.concatenate(heard), info["vocabulary"])
            if not (guess and guess.done()):
                continue
            text = guess.result()["text"]
            wait = max(info["end_silence"], UNFINISHED if CUT_OFF.search(text) else THINKING if MORE_COMES.search(text) else 0)
            if quiet < wait and not too_long:
                continue

            result, heard, quiet_since = guess.result(), [], now
            before.clear()
            if not self.turn(result, last_talk):
                return
            silence = None                              # he talks again, so the normal time counts

    def turn(self, heard, stopped_talking):
        """Handle one thing the owner said. False ends the conversation."""
        sir = self.jarvis.info["call_me"]
        text_ready = time.monotonic()
        text = NAME.sub("", heard["text"], count=1) if NAME.match(heard["text"]) else heard["text"]
        if not heard["text"].strip():
            return True                                 # noise, no words
        if not text or WAKE_UP.fullmatch(text):
            self.say(f"Yes {sir}.")
            return True
        if THATS_ALL.fullmatch(text):
            self.say(f"Yes {sir}.")
            self.player.wait()
            self.player = None
            return False
        if STOP.fullmatch(text):                        # a "stop" that came a moment too late
            return True
        cut, self.cut = self.cut, False
        try:
            reply = self.jarvis.ask({**heard, "text": text, **({"cut": True} if cut else {})})
        except OSError as error:
            self.show(f"Jarvis did not answer: {error}")
            return False
        reply_ready = time.monotonic()
        say, full = reply.get("say", ""), reply.get("full")
        self.show("\n".join([f"You:    {reply.get('heard', '')}"] + ([f"{full}\n"] if full else [])
                            + ([f"Jarvis: {say}"] if say else [])), private=True)
        if not speech.can_be_spoken(say) and NOTHING_ASKED.fullmatch(text):
            self.is_voice.reset()
            return True
        if not speech.can_be_spoken(say):               # or the owner wouldn't notice that the microphone is still on
            self.show("Jarvis gave an empty answer.")
            return False
        self.say(say)
        while self.player.first_sound is None and self.player.busy():
            time.sleep(0.005)
        first_sound = self.player.first_sound or time.monotonic()
        timing = {"hear": text_ready - stopped_talking, "think": reply_ready - text_ready,
                  "speak": first_sound - reply_ready, "total": first_sound - stopped_talking}
        self.jarvis.log_timing({name: round(seconds, 2) for name, seconds in timing.items()})
        if GOODBYE.fullmatch(text):
            self.player.wait()
            self.player = None
            return False
        return True

    # --- while Jarvis speaks ---------------------------------------------------------------

    stop_blocks = []
    stop_check = None
    just_before = collections.deque(maxlen=3)
    levels = collections.deque(maxlen=100)              # how loud the owner was, the last 8 seconds of his voice
    over, over_talk, over_quiet = [], 0, 0              # what the owner says while Jarvis speaks
    cut = False                                         # the owner didn't hear the end of the last answer

    def interrupted(self, block):
        """True if the owner says "Hey Jarvis" or "stop" while Jarvis speaks, or starts a whole sentence."""
        # stricter than usual: Jarvis's own "Hey sir" once scored 0.92 in a test
        if self.wake_word(block, max(0.95, self.jarvis.info["wake_threshold"])):
            return True
        if self.stop_check and self.stop_check.done():
            text, self.stop_check = self.stop_check.result()["text"], None
            if STOP.fullmatch(text):
                self.over, self.over_talk, self.over_quiet = [], 0, 0
                return True
        talking = self.is_voice(block) >= SPEAKING
        speaks = talking and len(self.levels) >= SHORTEST and loudness(block) >= AS_LOUD * numpy.median(self.levels)
        if speaks or self.over:
            self.over = [*(self.over or self.just_before), block]
            self.over_talk += speaks
            self.over_quiet = 0 if speaks else self.over_quiet + 1
            if self.over_quiet >= 5 and self.over_talk < TALKS_OVER:         # only a short sound, like "mhm"
                self.over, self.over_talk, self.over_quiet = [], 0, 0
        if talking or self.stop_blocks:
            if not self.stop_blocks:
                self.stop_blocks = list(self.just_before)     # or "stop" loses its first letters
            self.stop_blocks.append(block)
        self.just_before.append(block)
        # a small, fast Whisper looks at each short piece of speech
        if self.stop_blocks and (not talking or len(self.stop_blocks) >= 15) and not self.stop_check:
            piece = numpy.concatenate([*self.stop_blocks, numpy.zeros(BLOCK * 3, numpy.int16)])
            self.stop_blocks = []
            self.stop_check = self.stop_pool.submit(speech.transcribe, self.tiny, piece, None)
        return self.over_talk >= TALKS_OVER
