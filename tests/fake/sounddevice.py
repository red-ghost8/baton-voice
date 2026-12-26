"""A pretend sound card for tests: a microphone and speaker that run in real time."""
import threading
import time

import numpy

class CallbackStop(Exception):
    pass

lock = threading.Lock()
to_say = numpy.zeros(0, numpy.float32)      # what the pretend owner is about to say, 16 kHz
air = numpy.zeros(0, numpy.float32)         # what comes out of the speaker, 16 kHz
echo = 0.0                                  # how much of the speaker the microphone hears
muted = False
played = []                                 # everything played, to check it afterwards

def say(sound):
    global to_say
    with lock:
        to_say = numpy.concatenate([to_say, sound])

class InputStream:
    def __init__(self, callback, blocksize, **_):
        self.callback, self.size, self.on = callback, blocksize, False
    def start(self):
        self.on = True
        threading.Thread(target=self.run, daemon=True).start()
    def close(self):
        self.on = False
    def run(self):
        global to_say, air
        noise = numpy.random.default_rng(1)
        due = time.monotonic()
        while self.on:
            due += self.size / 16000
            time.sleep(max(0, due - time.monotonic()))
            block = noise.normal(0, 0.0005, self.size).astype(numpy.float32)
            with lock:
                part, to_say = to_say[:self.size], to_say[self.size:]
                loud, air = air[:self.size], air[self.size:]
            block[:len(part)] += part
            block[:len(loud)] += echo * loud
            if muted:
                block[:] = 0
            self.callback((block.clip(-1, 1) * 32767).astype(numpy.int16).reshape(-1, 1), self.size, None, None)

class OutputStream:
    def __init__(self, samplerate, callback, finished_callback, **_):
        self.rate, self.callback, self.finished = samplerate, callback, finished_callback
    def start(self):
        threading.Thread(target=self.run, daemon=True).start()
    def close(self):
        pass
    def run(self):
        global air
        frames, due, stop = self.rate // 50, time.monotonic(), False
        while not stop:
            out = numpy.empty((frames, 1), numpy.float32)
            try:
                self.callback(out, frames, None, None)
            except CallbackStop:
                stop = True
            played.append(out[:, 0].copy())
            low = numpy.interp(numpy.arange(320) * self.rate / 16000, numpy.arange(frames), out[:, 0])
            with lock:
                air = numpy.concatenate([air, low.astype(numpy.float32)])[-16000:]
            due += 0.02
            time.sleep(max(0, due - time.monotonic()))
        self.finished()
