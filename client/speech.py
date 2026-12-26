"""Speech to text, voice, and playing sound. Used by jarvis.py and ears.py."""
import collections
import os
import re
import threading
import time
import wave
from pathlib import Path

import numpy

HOME = Path.home() / ".local/share/jarvis-client"
LINES = HOME / "lines"
SPEECH = Path(os.environ.get("JARVIS_SPEECH", Path.home() / ".local/share/jarvis-voice"))
RATE = 16000                 # what Whisper and the wake word need, samples a second
WINDOW = 1200                # Whisper always listens to 30 seconds, even for "yes". 12 are enough (1200 pieces of 10 ms)
VOLUME = 0.7                 # loudest point. At 100% the sound server's own conversion clips
KOKORO = ["af_heart", "af_bella", "am_michael", "am_fenrir", "bm_george", "bm_fable"]
PIPER = ["en_GB-northern_english_male-medium", "en_US-lessac-medium", "en_US-ryan-high"]        # ryan has a hiss inside the voice itself
VOICES = KOKORO + PIPER


# --- speech to text ----------------------------------------------------------

def load_whisper(name, threads=6):
    from faster_whisper import WhisperModel

    class ShortWhisper(WhisperModel):
        """The same model, but it leaves out most of the silence that is added to fill 30 seconds.

        On the owner's 60 recordings it made the same mistakes in 0.62 instead of 1.46 seconds (26 December 2026).
        """

        def encode(self, features):
            return super().encode(features[..., :used(features)])

    # tiny.en only listens for "stop". That was never tested with less sound, so it keeps its 30 seconds
    return (ShortWhisper if name == "small.en" else WhisperModel)(
        str(SPEECH / f"whisper-{name}"), device="cpu", compute_type="int8", cpu_threads=threads, local_files_only=True)


def used(features):
    """How much of the sound Whisper has to look at: 12 seconds, or more if the owner talked longer. What was added is exactly 0."""
    sound = numpy.flatnonzero(numpy.any(features, axis=tuple(range(features.ndim - 1))))
    end = int(sound[-1]) + 1 if len(sound) else 0
    return min(features.shape[-1], max(WINDOW, -(-end // 100) * 100))


def transcribe(whisper, audio, vocabulary):
    """Text plus Whisper's own confidence, from 16 kHz int16 audio."""
    parts, _ = whisper.transcribe(
        audio.astype(numpy.float32) / 32768, language="en", vad_filter=True,
        condition_on_previous_text=False, initial_prompt=vocabulary)
    parts = list(parts)
    if not parts:
        return {"text": ""}
    return {"text": " ".join(p.text.strip() for p in parts),
            "avg_logprob": min(p.avg_logprob for p in parts),
            "no_speech_prob": max(p.no_speech_prob for p in parts)}


# --- voice ---------------------------------------------------------------------

def fixed_lines(call_me):
    """Short lines that are saved as sound files, so they play at once."""
    sir = call_me
    return [f"Yes {sir}.", f"Hey {sir}.", f"{sir.capitalize()},", f"One moment, {sir}.",
            f"Good morning, {sir}.", f"Good afternoon, {sir}.", f"Good evening, {sir}.",
            f"{sir.capitalize()}, I could not start.",
            f"{sir.capitalize()}, I didn't catch that. Please say it again.", "One moment."]


def line_file(voice_name, text):
    return LINES / voice_name / (re.sub(r"\W+", "-", text.lower()).strip("-") + ".wav")


def read_wav(path):
    with wave.open(str(path), "rb") as file:
        samples = numpy.frombuffer(file.readframes(file.getnframes()), numpy.int16)
        return samples.astype(numpy.float32) / 32768, file.getframerate()


def write_wav(path, samples, rate):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes((samples * 32767).astype(numpy.int16).tobytes())


def can_be_spoken(text):
    return isinstance(text, str) and bool(re.search(r"[A-Za-z0-9]", text))


def split(text):
    """Sentences. A long first one is cut where a speaker would pause, so the sound starts sooner."""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    if sentences and len(sentences[0]) > 45:
        first = sentences[0]
        pauses = [m.end() for m in re.finditer(r"[,;:] | (?=(?:and|but|because|which|that|so|to|for|with) )", first)]
        good = [p for p in pauses if 12 <= p <= 50 and len(first) - p >= 12]
        if good:
            sentences[:1] = [first[:good[0]].strip(), first[good[0]:].strip()]
    return sentences


class Voice:
    """One Kokoro or Piper voice."""

    def __init__(self, name, call_me="sir"):
        self.name = name
        if name in KOKORO:
            import onnxruntime
            from kokoro_onnx import Kokoro
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 6
            session = onnxruntime.InferenceSession(
                str(SPEECH / "kokoro/kokoro-v1.0.onnx"), options, providers=["CPUExecutionProvider"])
            self.model = Kokoro.from_session(session, str(SPEECH / "kokoro/voices-v1.0.bin"))
            self.rate = 24000
        else:
            from piper_tts import PiperVoice
            self.model = PiperVoice.load(SPEECH / "piper" / f"{name}.onnx")
            self.rate = self.model.config.sample_rate
        self.lines = {}
        for text in fixed_lines(call_me):
            path = line_file(name, text)
            if not path.exists():
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                write_wav(path, tidy(self.make(text), self.rate), self.rate)
            self.lines[text] = read_wav(path)[0]

    def make(self, text):
        """The sound of one sentence."""
        if self.name in KOKORO:
            return self.model.create(text, self.name, lang="en-gb" if self.name[0] == "b" else "en-us")[0]
        return numpy.concatenate([c.audio_float_array for c in self.model.synthesize(text)])

    def pieces(self, text):
        """The sound of a reply, piece by piece. The opening ("Yes sir") is already saved."""
        if text in self.lines:
            yield self.lines[text]
            return
        for line, sound in list(self.lines.items())[:3]:
            opening = re.match(rf"{re.escape(line[:-1])}[.,!]?\s+", text, re.IGNORECASE)
            if opening:
                yield sound
                text = text[opening.end():]
                break
        for sentence in split(text):
            if can_be_spoken(sentence):
                yield tidy(self.make(sentence), self.rate)
                yield numpy.zeros(self.rate // 5, numpy.float32)       # a short breath


# --- playing ----------------------------------------------------------------------

def tidy(samples, rate):
    """Limit the volume and round off both ends, so nothing clips or clicks."""
    samples = numpy.array(samples, numpy.float32)
    samples *= min(1, VOLUME / max(abs(samples).max(initial=0), 1e-6))
    ramp = min(rate // 200, len(samples) // 2)                 # 5 ms
    if ramp:
        samples[:ramp] *= numpy.linspace(0, 1, ramp)
        samples[-ramp:] *= numpy.linspace(1, 0, ramp)
    return samples


class Player:
    """Plays pieces of sound without gaps.

    The sound card asks for samples through _fill. If the next sentence isn't
    ready yet it gets silence. Before, it got nothing at all, which can crackle.
    """

    def __init__(self, rate, pieces):
        import sounddevice
        self.stop_now = sounddevice.CallbackStop
        self.queue = collections.deque()
        self.made_all = self.cut_off = False
        self.first_sound = None
        self.finished = threading.Event()
        self.stream = sounddevice.OutputStream(
            samplerate=rate, channels=1, dtype="float32",
            callback=self._fill, finished_callback=self.finished.set)
        threading.Thread(target=self._make, args=(pieces,), daemon=True).start()
        self.stream.start()

    def _make(self, pieces):
        try:
            for piece in pieces:
                if self.cut_off:
                    break
                self.queue.append(piece)
        finally:
            self.made_all = True

    def _fill(self, out, frames, *_):
        last = self.made_all             # read this before the queue
        out[:] = 0
        filled = 0
        while filled < frames and self.queue:
            piece = self.queue.popleft()
            part = piece[:frames - filled]
            out[filled:filled + len(part), 0] = part
            filled += len(part)
            if len(part) < len(piece):
                self.queue.appendleft(piece[len(part):])
        if filled and self.first_sound is None:
            self.first_sound = time.monotonic()
        if self.cut_off:
            out[:, 0] *= numpy.linspace(1, 0, frames)          # fade out instead of a click
            raise self.stop_now
        if last and not filled:
            raise self.stop_now

    def busy(self):
        if not self.finished.is_set():
            return True
        self.stream.close()
        return False

    def cut(self):
        self.cut_off = True

    def wait(self):
        self.finished.wait()
        self.stream.close()


def play_line(voice_name, text):
    """Play a saved line without loading the voice. None if it isn't saved yet."""
    path = line_file(voice_name, text)
    if not path.exists():
        return None
    samples, rate = read_wav(path)
    return Player(rate, [samples])
