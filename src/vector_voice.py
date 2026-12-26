"""A voice of his own for vector_claude_bridge.py, in place of Vector's robot voice.

The words are turned into speech on this computer, with the open Kokoro speech
model, and played through Vector's speaker over Wi-Fi. WirePod still runs the
conversation and the animations. Each sentence it gets is only commands and a
full stop, so his built-in voice has nothing to say.

Needs vector_body.py next to this file, and:
  pip install grpcio numpy sherpa-onnx espeakng-loader
  python vector_voice.py install                 downloads the model (350 MB)
  python vector_voice.py say sidekick "Hello!"    writes hello.wav here, to listen to
"""
import array
import concurrent.futures
import contextlib
import ctypes
import functools
import hashlib
import os
import queue
import re
import sys
import tarfile
import threading
import time
import urllib.request
import wave

import vector_body

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voice")
MODEL = "kokoro-multi-lang-v1_0"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{MODEL}.tar.bz2"
# What is used from that archive, with each file's SHA256. The archive's own changes whenever it is packed again.
MODEL_FILES = {"model.onnx": "b40f62b166ac8164b0627ef48a0b358eda0985e272fb03ef5252e7206305da11",
               "voices.bin": "1c5a5b983d3d50d8586d437a51f3faa2da7919ce76a013c081e65671a3447c29",
               "tokens.txt": "6ebb6bb288f20f3ae8d004d3c2ca27697da27c037d75e81a60e2a6a663f95425"}
VOICE_SIZE = 510 * 256  # numbers that describe one of the model's voices

# Each voice blends speakers, by their place in the model, has an accent for eSpeak plus
# changes to it, a speed, a pitch and how metallic it is. Accents the model wasn't trained on, such as eSpeak's
# Scottish one, make it sound odd.
# American rhythm and r, with British t and a.
BETWEEN = ("ɜː", "ɜɹ"), ("ːɹ", "ɹ"), ("ː", ""), ("ɾ", "t"), ("æ", "a")
LILT = BETWEEN + ((" ənd ", " ən "), ("ʌv ðə", "əv ðə"))
VOICES = {
    # A quick, warm woman: Nova and Isabella, with some of Heart, made lower with a little of Onyx, a man.
    "sidekick": (((7, 0.42), (22, 0.30), (3, 0.23), (17, 0.05)), "en-us", LILT, 1.08, 1, 0),
    # A calm, deep villain with metal in his voice: Onyx with the British George and Lewis.
    "villain-metal": (((26, 0.40), (17, 0.35), (27, 0.25)), "en-us", LILT, 0.96, 0.93, 0.55),
}
SHORT = 24  # characters. Sentences shorter than this sound rushed, so they get more time

RATE = 16000  # the fastest Vector takes is 16025
aloud = None  # gives him his volume back if he is muted, see vector_snore.py
CHUNK = 1024  # bytes, the most Vector takes at once
LEAD_SECONDS = 1.5  # sound sent ahead, to ride out Wi-Fi hiccups. Vector holds about 6
HANDOVER_SECONDS = 1.2  # how long WirePod takes to get him ready to speak
LONGEST = 300  # phonemes the model says well in one go

COMMAND_RE = re.compile(r"\{\{.*?\}\}", re.S)
# WirePod stops the answer at these, so they have to wait until he has finished speaking.
LAST_COMMAND_RE = re.compile(r"\{\{(?:newVoiceRequest|getImage)\b.*?\}\}", re.S)
SENTENCE_END_RE = re.compile(r"[.!?…]+[\"')]*(?=\s)")
MONEY_RE = re.compile(r"([£$€])(\d[\d,]*)(?:\.(\d+))?((?: ?(?:thousand|million|billion|trillion))?)\b")
MONEY = {"£": "pound", "$": "dollar", "€": "euro"}
PAUSE_RE = re.compile(r"[,;:](?=\s)")
NOT_AN_END_RE = re.compile(r"\b(Dr|Mr|Mrs|Ms|Prof|St|vs|etc|approx|e\.g|i\.e|[A-Za-z])\.$")


class VoiceError(Exception):
    """His own voice can't be used right now."""


# --- Turning words into sound ------------------------------------------------

class Phonemes:
    """How words are pronounced, from eSpeak, in the symbols the model was trained on."""

    # The symbols are adapted from Misaki (Apache 2.0), see NOTICE.

    SWAPS = (("ʔˌn̩", "tᵊn"), ("ʔn̩", "tᵊn"), ("ʔn", "tn"), ("ʔ", "t"),
             ("a^ɪ", "I"), ("a^ʊ", "W"), ("e^ɪ", "A"), ("ɔ^ɪ", "Y"), ("ə^ʊ", "Q"), ("o^ʊ", "O"),
             ("d^ʒ", "ʤ"), ("t^ʃ", "ʧ"), ("ə^l", "ᵊl"), ("ɚ", "əɹ"), ("ʲo", "jo"), ("ʲə", "jə"),
             ("ʲ", ""), ("ɬ", "l"), ("^", ""), ("r", "ɹ"), ("x", "k"), ("ɐ", "ə"),
             # Said lightly, as people do.
             ("ʌvðə", "ʌv ðə"), ("ɒvðə", "ɒv ðə"), (" ænd ", " ənd "))

    def __init__(self, known, accent, swaps):
        import espeakng_loader
        self.known, self.swaps = known, self.SWAPS + swaps
        self.lib = ctypes.CDLL(str(espeakng_loader.get_library_path()))
        self.lib.espeak_TextToPhonemes.restype = ctypes.c_char_p
        self.lib.espeak_TextToPhonemes.argtypes = [ctypes.POINTER(ctypes.c_char_p), ctypes.c_int, ctypes.c_int]
        if self.lib.espeak_Initialize(2, 0, os.fsencode(espeakng_loader.get_data_path()), 0) < 0:
            raise VoiceError("eSpeak did not start")
        if self.lib.espeak_SetVoiceByName(accent.encode()):
            raise VoiceError(f"eSpeak has no {accent} accent")

    def _clause(self, text):
        left, out = ctypes.c_char_p(text.encode()), []
        while left.value:
            # UTF-8 in, IPA out, with ^ joining the letters of one sound.
            found = self.lib.espeak_TextToPhonemes(ctypes.byref(left), 1, 0x02 | 0x80 | ord("^") << 8)
            out.append((found or b"").decode())
        return re.sub(r"\([a-z-]+\)", "", " ".join(out)).strip()

    def of(self, text):
        """The text as a list of phoneme strings, each short enough to say in one go."""
        out = ""
        for i, part in enumerate(re.split(r"([,.!?;:]+)(?=\s|$)", text)):
            if i % 2:
                out += part[-1]
            elif part.strip():
                out += (" " if out else "") + self._clause(part)
        for sound, symbol in self.swaps:
            out = out.replace(sound, symbol)
        out = re.sub(r"(^|[.!?] )I(?= )", r"\1ˌI", out)  # or the model swallows the I in "I could"
        out = "".join(symbol for symbol in out if symbol in self.known)
        pieces = []
        while len(out) > LONGEST:
            cut = max(out.rfind(", ", 0, LONGEST) + 1, 0) or out.rfind(" ", 0, LONGEST)
            cut = cut if cut > 0 else LONGEST
            pieces.append(out[:cut])
            out = out[cut:].lstrip()
        return pieces + ([out] if out else [])


class Speaker:
    """Loads the voice, then turns text into sound that Vector can play."""

    def __init__(self, voice, warm_up=()):
        if voice not in VOICES:
            raise VoiceError(f"BRIDGE_VOICE must be off or one of {', '.join(VOICES)}")
        self.voice, self.ready = voice, False
        self.lock = threading.Lock()
        self.say = functools.lru_cache(maxsize=32)(self._say)
        self.warm_up = warm_up

    def load(self):
        import sherpa_onnx
        files = [os.path.join(FOLDER, name) for name in ("model.onnx", self._blend(), "tokens.txt")]
        with open(files[2], encoding="utf-8") as tokens:
            known = {line.rstrip("\n").rsplit(" ", 1)[0] for line in tokens}
        self.phonemes = Phonemes(known, *VOICES[self.voice][1:3])
        config = sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
            kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(model=files[0], voices=files[1], tokens=files[2]),
            num_threads=max(1, min(4, (os.cpu_count() or 2) - 1))))  # one is left for WirePod and Claude Code
        if not config.validate():
            raise VoiceError("the speech model's files are not right")
        self.make, self.settings = sherpa_onnx.OfflineTts(config), sherpa_onnx.GenerationConfig
        for text in self.warm_up:
            self.say(text)
        self.ready = True

    def start(self, log):
        """Load in the background. Until it's ready he keeps his built-in voice."""
        def run():
            began = time.monotonic()
            try:
                self.load()
                log(f"voice: {self.voice} is ready after {time.monotonic() - began:.1f}s")
            except Exception as err:
                log(f"voice: can't be used: {type(err).__name__}: {err}")
        threading.Thread(target=run, daemon=True).start()

    def _blend(self):
        """Write the blended voice in place of the model's first one."""
        name = f"{self.voice}.bin"
        if not os.path.exists(os.path.join(FOLDER, name)):
            table = array.array("f")
            with open(os.path.join(FOLDER, "voices.bin"), "rb") as source:
                table.frombytes(source.read())
            parts = [(table[at * VOICE_SIZE:(at + 1) * VOICE_SIZE], share) for at, share in VOICES[self.voice][0]]
            table[:VOICE_SIZE] = array.array("f", (
                sum(value * share for value, (_, share) in zip(values, parts))
                for values in zip(*(row for row, _ in parts))))
            with open(os.path.join(FOLDER, name + ".new"), "wb") as out:
                out.write(table.tobytes())
            os.replace(os.path.join(FOLDER, name + ".new"), os.path.join(FOLDER, name))
        return name

    def _say(self, text):
        """The text as 16-bit sound at RATE, or nothing if there are no words in it."""
        with self.lock:
            settings = self.settings()
            speed, pitch, metal = VOICES[self.voice][3:]
            settings.speed = speed / pitch * (0.96 if len(text) < SHORT else 1)
            settings.phoneme_codepoints = [[ord(symbol) for symbol in piece] for piece in self.phonemes.of(text)]
            if not settings.phoneme_codepoints:
                return b""
            made = self.make.generate("", settings)
        if not made.samples:
            raise VoiceError("the speech model made no sound")
        rate = int(made.sample_rate * pitch)  # played slower, it is deeper
        return for_vector(metallic(made.samples, rate, metal) if metal else made.samples, rate)


def metallic(samples, rate, amount):
    """Add close echoes and one that drifts, as if he spoke inside a metal shell."""
    import numpy
    samples = numpy.asarray(samples, dtype=numpy.float32)
    at = numpy.arange(len(samples))

    def late(seconds):
        return numpy.interp(at - seconds * rate, at, samples, left=0)

    drifting = late(0.009 + 0.0012 * numpy.sin(2 * numpy.pi * 0.7 * at / rate))
    return samples + amount * (0.55 * late(0.0031) - 0.40 * late(0.0053) + 0.45 * drifting)


def for_vector(samples, rate):
    """Fit sound to Vector's small speaker, at RATE and as loud as it can be without distortion."""
    import numpy

    def smooth(values, seconds):
        window = numpy.hanning(int(RATE * seconds) // 2 * 2 + 3)[1:-1]
        size = 1 << (len(values) + len(window)).bit_length()
        spread = numpy.fft.irfft(numpy.fft.rfft(values, size) * numpy.fft.rfft(window / window.sum(), size), size)
        return spread[len(window) // 2:len(window) // 2 + len(values)]

    def level(sound):  # of the words, without the gaps between them
        size = numpy.abs(sound)
        return max(1e-6, float(numpy.sqrt(numpy.mean(sound[size >= 0.02 * size.max()] ** 2))))

    samples = numpy.asarray(samples, dtype=numpy.float32)
    length = len(samples) * RATE // rate
    notes = numpy.fft.rfft(samples)[:length // 2 + 1]
    pitch = numpy.arange(len(notes)) * rate / len(samples)
    # Leave out the deep notes he can't play, and lift the higher ones that carry the words.
    notes *= numpy.clip((pitch - 110) / 110, 0, 1) * numpy.clip((7900 - pitch) / 300, 0, 1)
    lift = numpy.clip(numpy.log2(numpy.maximum(pitch, 1) / 700) / 1.5, 0, 1) * numpy.clip((7000 - pitch) / 2500, 0, 1)
    sound = numpy.fft.irfft(notes * 10 ** (lift * 4 / 20), length) * length / len(samples)
    # Bring the quiet parts up to the loud ones, then turn it all up and duck the peaks.
    sound /= level(sound)
    around = numpy.sqrt(numpy.maximum(smooth(sound * sound, 0.04), 1e-12))
    sound *= numpy.maximum(around, 0.15) ** -0.75
    sound *= 0.7 / level(sound)
    reach = 48  # samples each way, 3 ms
    peaks = numpy.lib.stride_tricks.sliding_window_view(numpy.pad(numpy.abs(sound), reach), 2 * reach + 1).max(1)
    sound = numpy.clip(sound * smooth(numpy.minimum(1, 0.97 / numpy.maximum(peaks, 1e-9)), 0.004), -1, 1)
    # He only starts once he has more than 0.2 seconds of sound, so never send less.
    quiet = numpy.zeros(max(RATE // 10, RATE // 2 - length), dtype=sound.dtype)
    return (numpy.concatenate([sound, quiet]) * 32000).astype("<i2").tobytes()


# --- Playing it through Vector -----------------------------------------------

class Line:
    """The sound connection to Vector, for one answer."""

    def __init__(self, pod, robot, volume=100, log=print, touch=True):
        self.volume, self.log, self.touch = volume, log, touch  # touch: whether that stops him
        self.requests, self.replies = queue.Queue(), queue.Queue()
        self.connected, self.interrupted = threading.Event(), threading.Event()
        self.speaking = self.broken = self.closed = False
        self.dismissed = False  # it was a touch that interrupted him
        self.heard = False  # he may have said something, all of it or a part
        self.channel = self.maker = None
        self.playing = threading.Lock()  # one sound at a time
        threading.Thread(target=self._run, args=(pod, robot), daemon=True).start()

    def _run(self, pod, robot):
        try:
            self.channel, auth = vector_body.open_channel(pod, robot)
            if self.closed:  # the answer was over before this connected
                self.channel.close()
                return
            threading.Thread(target=self._watch, args=(auth,), daemon=True).start()
            if aloud:
                aloud()
            stream = self.channel.stream_stream(vector_body.SERVICE + "ExternalAudioStreamPlayback",
                                                lambda b: b, lambda b: b)
            replies = stream(iter(self.requests.get, None), metadata=auth)
            self.connected.set()
            for raw in replies:
                self.replies.put(1 in vector_body.unpack(raw))  # 1 is "finished", the rest are failures
        except Exception as err:
            if not self.closed:
                self.log(f"voice: no connection to Vector: {type(err).__name__}: {err}")
        self.broken = True
        self.connected.set()

    def _watch(self, auth):
        """Stop when WirePod would: at a touch, or when someone says "Hey Vector"."""
        wanted = vector_body.pack((1, vector_body.pack((1, b"robot_state"), (1, b"wake_word"))),
                                  (3, b"vector-claude-voice"))
        stream = self.channel.unary_stream(vector_body.SERVICE + "EventStream", lambda b: b, lambda b: b)
        usual, touches = None, 0
        try:
            for raw in stream(wanted, metadata=auth):
                if not self.speaking:
                    continue
                event = vector_body.unpack(vector_body.unpack(raw).get(2, b""))
                if 10 in event:
                    touch = vector_body.unpack(vector_body.unpack(event[10]).get(17, b"")).get(1, 0)
                    usual = touch if usual is None else usual
                    touches = touches + 1 if touch > usual + 50 else 0
                # A wake word event is either 1, "Hey Vector" just now, or 2, his listening is over.
                # The second comes as he starts to answer, so only the first may stop him.
                called = 1 in vector_body.unpack(event.get(3, b""))
                if called or (self.touch and touches > 5):
                    self.log("voice: interrupted")
                    self.dismissed = not called
                    self.interrupted.set()
                    return
        except Exception:
            pass  # then he just can't be interrupted

    def _send(self, kind, message=b""):
        self.requests.put(vector_body.pack((kind, message)))

    def play(self, sound):
        """Returns when he has said it, or as soon as he is interrupted."""
        with self.playing:
            self._play(sound)

    def _play(self, sound):
        for _ in range(2):  # sound left over from a dropped connection makes the first try fail
            while not self.replies.empty():
                self.replies.get()
            self._send(1, vector_body.pack((1, RATE), (2, self.volume)))
            began = time.monotonic()
            for at in range(0, len(sound), CHUNK):
                early = at / (2 * RATE) - LEAD_SECONDS - (time.monotonic() - began)
                if early > 0:
                    self.interrupted.wait(early)
                if self.interrupted.is_set() or self.broken or not self.replies.empty():
                    break
                part = sound[at:at + CHUNK]
                self._send(2, vector_body.pack((1, len(part)), (2, part)))
            else:
                self._send(3)
            length, finished = len(sound) / (2 * RATE), None
            while not self.interrupted.is_set() and not self.broken and time.monotonic() < began + length + 6:
                with contextlib.suppress(queue.Empty):
                    finished = self.replies.get(timeout=0.05)
                    break
            took = time.monotonic() - began
            self.heard |= finished is not False
            if finished and took > length + 1.5:
                self.log(f"voice: {length:.1f}s of sound took him {took:.1f}s")
            if finished:
                return
            self._send(4)  # stop what is playing, if anything is
            if self.interrupted.is_set():
                return
            if self.broken or finished is None:  # not again without knowing why: he may have said it
                break
            self.log(f"voice: he could not play it, after {took:.1f}s")
        raise VoiceError("Vector did not play the sound")

    def close(self):
        """Hang up, and wait until nothing uses the answer any more."""
        self.closed = True
        self.requests.put(None)
        if self.channel:
            self.channel.close()
        if self.maker:
            self.maker.join()


# --- Speaking an answer ------------------------------------------------------

def opening(sentence):
    """Cut a long first sentence at a pause, so that he starts speaking sooner."""
    start = max(sentence.rfind("}}") + 2, 0) if sentence.startswith("{{") else 0
    if len(sentence) - start > 90 and "{{" not in sentence[start:]:
        pause = PAUSE_RE.search(sentence, start + 25, start + 90)
        if pause:
            return [sentence[:pause.end()], sentence[pause.end():].strip()]
    return [sentence]


def sentences(answer):
    """Split Claude's words into sentences as they arrive."""
    held, trouble, first = "", None, True
    try:
        for text in answer:
            held += text
            start = 0
            for end in SENTENCE_END_RE.finditer(held):
                if NOT_AN_END_RE.search(held[start:end.end()]):
                    continue
                sentence = held[start:end.end()].strip()
                yield from opening(sentence) if first else [sentence]
                start, first = end.end(), False
            held = held[start:]
    except RuntimeError as err:  # say what there is first
        trouble = err
    if held.strip():
        yield from opening(held.strip()) if first else [held.strip()]
    if trouble:
        raise trouble


def money(found):
    """£3.50 is said "3 pounds 50", not "pound 3 point 5 0"."""
    sign, whole, part, size = found.groups()
    if part and (size or len(part) != 2):  # £1.5 million
        whole, part = f"{whole}.{part}", ""
    name = MONEY[sign] + ("" if whole == "1" and not size else "s")
    return f"{whole}{size} {name}" + (f" {part}" if part and part != "00" else "")


def words_in(sentence):
    """What to say aloud: no commands and no symbols."""
    words = COMMAND_RE.sub(" ", sentence).replace("—", ", ").replace("’", "'")
    words = " ".join(re.sub(r"[{}|*#_`~^<>\[\]]", " ", words).split())
    return MONEY_RE.sub(money, words) if re.search(r"\w", words) else ""


def acknowledge(speaker, line, text):
    """Say something short at once, while he is still busy with what he was asked.

    WirePod isn't told, because it takes hold of him at the first words of an answer.
    """
    def run():
        try:
            sound = speaker.say(text)
            if line.connected.wait(3) and not line.broken:
                line.play(sound)
        except Exception as err:  # the answer itself comes later and has its own way out
            line.log(f"voice: {type(err).__name__}: {err}")
    threading.Thread(target=run, daemon=True).start()


def perform(answer, speaker, line):
    """Say the answer through Vector, and yield what WirePod should be sent and when.

    WirePod gets the words inside a command it doesn't know. It ignores that, but keeps
    it in its log and in the conversation it sends back with the next question, where the
    connector turns it back into words. The last thing it gets is a sentence with nothing
    to say, right before the end of the answer: it crashes if it has finished everything
    and only then hears that there is no more. So nothing here may wait after that.
    """
    made, stopped = queue.Queue(), threading.Event()

    def prepare():  # runs ahead, so the next sentence is ready when this one ends
        try:
            with concurrent.futures.ThreadPoolExecutor(1) as maker:
                for sentence in sentences(answer):
                    if stopped.is_set():
                        break
                    end = LAST_COMMAND_RE.search(sentence)
                    before = sentence[:end.start()] if end else sentence
                    words = words_in(before)
                    made.put((COMMAND_RE.findall(before), words, maker.submit(speaker.say, words) if words else None,
                              end[0] if end else ""))
                made.put(None)
        except Exception as err:
            made.put(err)
        finally:
            answer.close()

    line.maker = threading.Thread(target=prepare, daemon=True)
    line.maker.start()
    began, last = None, ""
    try:
        while not line.interrupted.is_set() and not last:
            waited = time.monotonic()
            item = made.get()
            waited = time.monotonic() - waited
            if began and waited > 1.5:
                line.log(f"voice: the next sentence came {waited:.1f}s late")
            if item is None:
                break
            if isinstance(item, Exception):
                if began:
                    yield "."
                raise item
            commands, words, sound, last = item
            if not words:
                if commands:
                    yield " ".join(commands) + " . "
                    began = began or time.monotonic()
                continue
            line.connected.wait(8)
            if line.broken or not line.connected.is_set():
                yield " ".join(commands + [words]) + " "
                began = began or time.monotonic()
                continue
            line.speaking = True
            yield " ".join(commands + ["{{said||" + words + "}} . "])
            began = began or time.monotonic()
            try:
                heard = sound.result()
                line.interrupted.wait(max(0, began + HANDOVER_SECONDS - time.monotonic()))
                if not line.interrupted.is_set():
                    line.play(heard)
            except Exception as err:
                line.log(f"voice: {type(err).__name__}: {err}")
                line.broken = True
                yield words + " "
        if began or last:
            yield (last + " ." if last and not line.interrupted.is_set() else ".")
    finally:
        stopped.set()


# --- Setting it up -----------------------------------------------------------

def install():
    os.makedirs(FOLDER, exist_ok=True)
    if all(os.path.exists(os.path.join(FOLDER, name)) for name in MODEL_FILES):
        return
    archive = os.path.join(FOLDER, "download.tar.bz2")
    done = 0
    if not os.path.exists(archive):
        with urllib.request.urlopen(MODEL_URL, timeout=60) as reply, open(archive + ".part", "wb") as out:
            total = int(reply.headers.get("Content-Length") or 0)
            while data := reply.read(1 << 20):
                out.write(data)
                done += len(data)
                if total:
                    print(f"\r  {100 * done // total}% of {total >> 20} MB", end="", flush=True)
        print()
        os.replace(archive + ".part", archive)
    try:
        unpack(archive)
    except VoiceError:
        os.remove(archive)
        raise
    os.remove(archive)


def unpack(archive):
    """Put the model's files in place, if they are exactly the ones this was made for."""
    fresh = {name: os.path.join(FOLDER, name + ".new") for name in MODEL_FILES}
    try:
        with tarfile.open(archive, "r:bz2") as packed:
            for name, expected in MODEL_FILES.items():
                digest = hashlib.sha256()
                with packed.extractfile(f"{MODEL}/{name}") as source, open(fresh[name], "wb") as out:
                    while data := source.read(1 << 20):
                        digest.update(data)
                        out.write(data)
                if digest.hexdigest() != expected:
                    raise ValueError(name)
        for name in MODEL_FILES:
            os.replace(fresh[name], os.path.join(FOLDER, name))
    except (tarfile.TarError, EOFError, KeyError, TypeError, ValueError, OSError) as err:
        if isinstance(err, OSError) and err.errno:  # such as a full disk, which says nothing about the download
            raise
        raise VoiceError("the speech model's download was damaged, or its files have changed. Run this again, and if that "
                         "doesn't help, get the newest version of this project") from None
    finally:
        for path in fresh.values():
            with contextlib.suppress(OSError):
                os.remove(path)


if __name__ == "__main__":
    if sys.argv[1:2] == ["install"]:
        install()
    elif len(sys.argv) == 4 and sys.argv[1] == "say" and sys.argv[2] in VOICES:
        speaker = Speaker(sys.argv[2])
        speaker.load()
        began = time.monotonic()
        sound = speaker.say(sys.argv[3])
        print(f"{len(sound) / 2 / RATE:.1f}s of speech made in {time.monotonic() - began:.1f}s")
        with wave.open("hello.wav", "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(sound)
    else:
        sys.exit(__doc__)
