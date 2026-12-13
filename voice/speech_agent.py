"""
Speech Agent: the one front door for all spoken output.

JARVIS (the AI) decides what to say. This agent decides how it sounds.
It cleans the text, picks the language, loads one speech engine on
demand, speaks in the background through that engine, and stops at once
when asked. Whisper (hearing) stays where it is; this file is only
about speaking.

Engines sit behind a small shared interface (`SpeechEngine`). Piper is
the one working engine today and stays the fallback. A future engine
(VoxCPM2, Maya 2, ...) joins this registry only when it is written,
installed and tested. Nothing here claims an engine exists before that.

Live streaming: `SpeechStream` turns incoming text chunks into whole
sentences, in order, holding back a sentence that ends exactly at a
chunk edge, a number such as 3.14, an abbreviation such as Dr., and any
text inside an unfinished code fence. The agent's stream session
queues those sentences and speaks them in a background worker while
the rest of the reply is still arriving. Stop cancels the session:
the queue is dropped and no old sentence plays after a new reply.
"""

import queue
import re
import threading
import time

from voice.speech_text import clean_speech_text


class SpeechEngine:
    """Shared interface every speech engine follows.

    An engine speaks already-cleaned text. Cleaning happens once, in
    the agent, so every engine hears the same natural sentences.
    """

    engine_id = "base"

    def languages(self):
        """Language codes this engine can speak, for example ["en"]."""
        return []

    def load(self):
        """Load the engine now. Raises on failure. Safe to call twice."""
        return True

    def unload(self):
        """Free what load() took. Safe when never loaded."""
        return True

    @property
    def loaded(self):
        return False

    def speak(self, text, language=None):
        """Speak cleaned text. True only when sound was played."""
        return False

    def stop(self):
        """Stop the sound playing now, if any."""
        return None

    def set_voice(self, language, voice_id):
        """Pick a voice for one language. False when not supported."""
        return False

    def preview_voice(self, language, voice_id):
        """Play one sample with a voice. False when not supported."""
        return False


class PiperEngine(SpeechEngine):
    """The existing Piper speaker behind the engine interface.

    Piper voice files load lazily, one per language, on first use.
    unload() drops the loaded voices, so memory is really freed.
    """

    engine_id = "piper"

    def __init__(self, speaker=None, speaker_factory=None):
        self._speaker = speaker
        self._speaker_factory = speaker_factory

    def _get_speaker(self):
        if self._speaker is None:
            if self._speaker_factory is not None:
                self._speaker = self._speaker_factory()
            else:
                from voice.speaker import Speaker

                self._speaker = Speaker()
        return self._speaker

    @property
    def speaker(self):
        """The wrapped speaker, or None before first use (no load yet)."""
        return self._speaker

    @property
    def loaded(self):
        speaker = self._speaker
        return bool(speaker is not None and getattr(speaker, "_voices", None))

    def languages(self):
        try:
            return list(self._get_speaker().registry.languages())
        except Exception:
            return []

    def load(self):
        self._get_speaker()
        return True

    def unload(self):
        speaker = self._speaker
        if speaker is None:
            return True
        try:
            speaker.stop()
        except Exception:
            pass
        voices = getattr(speaker, "_voices", None)
        if isinstance(voices, dict):
            voices.clear()
        return True

    def speak(self, text, language=None):
        return bool(self._get_speaker().speak(text, language=language))

    def stop(self):
        speaker = self._speaker
        if speaker is not None and hasattr(speaker, "stop"):
            speaker.stop()

    def set_voice(self, language, voice_id):
        speaker = self._get_speaker()
        if not hasattr(speaker, "set_voice"):
            return False
        return bool(speaker.set_voice(language, voice_id))

    def preview_voice(self, language, voice_id):
        speaker = self._get_speaker()
        if not hasattr(speaker, "preview_voice"):
            return False
        return bool(speaker.preview_voice(language, voice_id))


# ----------------------------------------------------------------------
# Streaming readiness: chunks in, complete sentences out, in order.
# ----------------------------------------------------------------------

_SENTENCE_END = re.compile(r"([.!?।…]+)([\"\'”’)\]]*)\s*")
_WORD_BEFORE = re.compile(r"([A-Za-z]+)$")
_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "st", "prof", "sr", "jr", "etc", "vs",
    "approx", "dept", "fig", "no", "vol", "rev", "hon",
}
_FENCE_ANY = re.compile(r"```.*?```", re.DOTALL)


def _fence_spans(buffer):
    """Spans of code fences, including one still open at the end."""
    spans = [match.span() for match in _FENCE_ANY.finditer(buffer)]
    fences = [match.start() for match in re.finditer(r"```", buffer)]
    if len(fences) % 2 == 1:
        spans.append((fences[-1], len(buffer)))
    return spans


def _inside_spans(position, spans):
    return any(start < position <= stop for start, stop in spans)


def _safe_cut(buffer):
    """End index of the first whole sentence, or None.

    A cut is safe only when more text follows it in the buffer. A
    sentence ending exactly at the buffer edge is held, because the
    next chunk may continue it. Decimals (3.14), abbreviations (Dr.)
    and initials (A.) never cut. Cuts inside a code fence never happen.
    """
    spans = _fence_spans(buffer)
    for match in _SENTENCE_END.finditer(buffer):
        end = match.end()
        if end >= len(buffer):
            continue
        if _inside_spans(end - 1, spans):
            continue
        punct = match.group(1)
        before = buffer[:match.start(1)]
        if punct.startswith("."):
            if before[-1:].isdigit() and buffer[end:end + 1].isdigit():
                continue
            word = _WORD_BEFORE.search(before)
            if word:
                name = word.group(1).lower()
                if name in _ABBREVIATIONS:
                    continue
                if len(name) == 1 and word.group(1).isupper():
                    continue
                tail = before[:-len(name)].lower()
                if tail.endswith("e.g") or tail.endswith("i.e"):
                    continue
            # A lone capital letter ending a short fragment is an
            # initial, not a sentence end ("A. Khan"). The sentence
            # continues, so keep scanning for a later real cut.
            fragment = before.strip()
            if (
                len(fragment) == 1
                and fragment.isupper()
                and fragment.isalpha()
            ):
                continue
        return end
    return None


class SpeechStream:
    """Buffer that turns reply chunks into whole, cleaned sentences.

    feed() returns the sentences that became whole. Text without a
    safe ending stays in the buffer, so a half sentence, a number, an
    abbreviation or an open code fence is never spoken early. Emitted
    sentences leave the buffer, so one stream can never speak the
    same sentence twice. flush() ends the stream.
    """

    def __init__(self):
        self._buffer = ""

    def feed(self, chunk):
        self._buffer += str(chunk or "")
        sentences = []
        while True:
            cut = _safe_cut(self._buffer)
            if cut is None:
                break
            raw = self._buffer[:cut]
            self._buffer = self._buffer[cut:]
            cleaned = clean_speech_text(raw)
            if cleaned:
                sentences.append(cleaned)
        return sentences

    def flush(self):
        cleaned = clean_speech_text(self._buffer)
        self._buffer = ""
        return [cleaned] if cleaned else []

    @property
    def pending(self):
        return self._buffer


# ----------------------------------------------------------------------
# The agent itself.
# ----------------------------------------------------------------------

class SpeechAgent:
    """One agent, one active engine, shared by chat and HUD.

    The agent owns: text cleaning, language pass-through, lazy engine
    load, fallback to Piper on failure, the speaking flag, stop, and
    the last error text. VoiceService keeps the microphone and Whisper
    parts and calls this agent for every sound it makes.
    """

    def __init__(
        self,
        engine=None,
        engines=None,
        active_engine="piper",
        auto_fallback=True,
        speaker=None,
        speaker_factory=None,
    ):
        self._lock = threading.RLock()
        self._engines = dict(engines or {})
        if engine is not None:
            self._engines[engine.engine_id] = engine
        if speaker is not None or speaker_factory is not None:
            self._engines.setdefault(
                "piper", PiperEngine(speaker=speaker, speaker_factory=speaker_factory)
            )
        if "piper" not in self._engines:
            self._engines["piper"] = PiperEngine(speaker_factory=speaker_factory)
        if "maya" not in self._engines:
            try:
                from voice.maya_engine import MayaEngine, engine_ready

                if engine_ready():
                    self._engines["maya"] = MayaEngine()
            except Exception:
                pass
        self._active_id = active_engine if active_engine in self._engines else "piper"
        self.auto_fallback = bool(auto_fallback)
        self.enabled = True
        self._speaking = False
        self.last_error = ""
        self._stream_lock = threading.Lock()
        self._stream = None
        self._last_stream = None

    # -- engine facts ---------------------------------------------------

    def available_engines(self):
        """Engines actually written and registered here. Piper today."""
        return sorted(self._engines)

    @property
    def active_engine_id(self):
        return self._active_id

    @property
    def engine(self):
        return self._engines[self._active_id]

    @property
    def speaking(self):
        with self._lock:
            return self._speaking

    @property
    def loaded(self):
        return bool(self.engine.loaded)

    def set_engine(self, engine_id):
        """Switch the active engine. False keeps the current engine.

        An unknown name is reported in last_error, never faked.
        The old engine is unloaded first, so both engines are never
        loaded at the same time.
        """
        if engine_id in self._engines:
            previous = self._engines[self._active_id]
            if previous.engine_id != engine_id:
                try:
                    previous.unload()
                except Exception:
                    pass
            with self._lock:
                self._active_id = engine_id
                self.last_error = ""
            return True
        self.last_error = f"No speech engine named {engine_id} is installed."
        return False

    def status(self):
        engine = self.engine
        return {
            "engine": self._active_id,
            "engines": self.available_engines(),
            "languages": engine.languages() if self.loaded else [],
            "loaded": self.loaded,
            "speaking": self.speaking,
            "enabled": self.enabled,
            "last_error": self.last_error,
        }

    # -- speaking ---------------------------------------------------------

    def speak(self, text, language=None):
        """Clean then speak one reply. True only when sound was played.

        The caller's text is never changed. On failure the active
        engine is marked with last_error and, when fallback is on,
        Piper gets its turn before False is returned.
        """
        if not self.enabled:
            self.last_error = "Speech is turned off."
            return False

        cleaned = clean_speech_text(text)
        if not cleaned:
            return False

        order = [self._active_id]
        if self.auto_fallback and self._active_id != "piper":
            order.append("piper")

        with self._lock:
            self._speaking = True
        try:
            for engine_id in order:
                engine = self._engines[engine_id]
                try:
                    engine.load()
                    if engine.speak(cleaned, language=language):
                        self.last_error = ""
                        return True
                    self.last_error = f"The {engine_id} engine made no sound."
                except Exception as error:
                    self.last_error = f"The {engine_id} engine failed: {error}"
            return False
        finally:
            with self._lock:
                self._speaking = False

    # -- live streaming session -----------------------------------------
    #
    # One session owns one background worker. Sentences arrive cleaned
    # from SpeechStream, wait in a queue, and are spoken in order while
    # the rest of the reply streams in. The worker generates the next
    # sentence only after the previous one finished playing, so audio
    # never overlaps and order never changes. Cancelling drops the
    # queue and stops the engine, so old audio cannot play later.

    def stream_begin(self, language=None):
        """Start a streaming session. Lazy: loads nothing yet."""
        with self._stream_lock:
            old = self._stream
            session = {
                "stream": SpeechStream(),
                "queue": queue.Queue(),
                "cancel": threading.Event(),
                "done": threading.Event(),
                "language": language,
                "state": "waiting",
                "spoken": 0,
                "failed": 0,
                "sentences": [],
                "started_at": time.monotonic(),
                "first_audio_s": None,
                "sentence_times": [],
                "last_end": None,
                "pauses": [],
            }
            self._stream = session
        if old is not None:
            old["cancel"].set()
            try:
                self.engine.stop()
            except Exception:
                pass
            thread = old.get("thread")
            if thread is not None:
                thread.join(timeout=2.0)
        worker = threading.Thread(
            target=self._stream_worker, args=(session,),
            daemon=True, name="speech-stream",
        )
        session["thread"] = worker
        worker.start()
        return True

    def stream_feed(self, chunk):
        """Add reply text. Returns the sentences queued by this chunk."""
        with self._stream_lock:
            session = self._stream
        if session is None or session["cancel"].is_set():
            return []
        sentences = session["stream"].feed(chunk)
        for sentence in sentences:
            session["queue"].put(sentence)
        return sentences

    def stream_finish(self):
        """End the input. True when a session was open."""
        with self._stream_lock:
            session = self._stream
        if session is None:
            return False
        for sentence in session["stream"].flush():
            session["queue"].put(sentence)
        session["queue"].put(None)
        return True

    def stream_cancel(self):
        """Drop queued audio and stop the current sound at once."""
        with self._stream_lock:
            session = self._stream
            self._stream = None
        if session is None:
            return False
        session["cancel"].set()
        session["state"] = "interrupted"
        with self._stream_lock:
            self._last_stream = session
        while True:
            try:
                session["queue"].get_nowait()
            except queue.Empty:
                break
        try:
            self.engine.stop()
        except Exception:
            pass
        with self._lock:
            self._speaking = False
        return True

    def stream_active(self):
        with self._stream_lock:
            return self._stream is not None

    def stream_status(self):
        """Facts about the live (or last) stream session."""
        with self._stream_lock:
            session = self._stream or self._last_stream
            active = self._stream is not None
        if session is None:
            return {
                "active": False, "state": "", "queue": 0, "spoken": 0,
                "failed": 0, "engine": self._active_id,
                "first_audio_s": None, "avg_sentence_s": None,
                "avg_pause_s": None, "ever": False,
            }
        times = session["sentence_times"]
        pauses = session["pauses"]
        return {
            "active": active,
            "state": session["state"],
            "queue": session["queue"].qsize(),
            "spoken": session["spoken"],
            "failed": session["failed"],
            "engine": self._active_id,
            "first_audio_s": session["first_audio_s"],
            "avg_sentence_s": (sum(times) / len(times)) if times else None,
            "avg_pause_s": (sum(pauses) / len(pauses)) if pauses else None,
            "ever": True,
        }

    def _stream_speak_one(self, session, sentence):
        """Speak one cleaned sentence on the active (or fallback) engine."""
        order = [self._active_id]
        if self.auto_fallback and self._active_id != "piper":
            order.append("piper")
        for engine_id in order:
            engine = self._engines[engine_id]
            try:
                engine.load()
                if engine.speak(sentence, language=session["language"]):
                    self.last_error = ""
                    return True
                self.last_error = f"The {engine_id} engine made no sound."
            except Exception as error:
                self.last_error = f"The {engine_id} engine failed: {error}"
        return False

    def _stream_worker(self, session):
        # The engine loads once for the whole reply, on the first
        # sentence. Nothing loads at stream_begin time.
        loaded_id = None
        try:
            while True:
                item = session["queue"].get()
                if item is None:
                    break
                if session["cancel"].is_set():
                    break
                now = time.monotonic()
                if session["last_end"] is not None:
                    session["pauses"].append(now - session["last_end"])
                session["state"] = "preparing"
                with self._lock:
                    self._speaking = True
                engine = self._engines[self._active_id]
                if loaded_id != self._active_id:
                    try:
                        engine.load()
                        loaded_id = self._active_id
                    except Exception:
                        loaded_id = None
                started = time.monotonic()
                ok = self._stream_speak_one(session, item)
                finished = time.monotonic()
                session["sentence_times"].append(finished - started)
                session["last_end"] = finished
                if ok:
                    session["spoken"] += 1
                    session["sentences"].append(item)
                    if session["first_audio_s"] is None:
                        session["first_audio_s"] = finished - session["started_at"]
                    session["state"] = "speaking"
                else:
                    session["failed"] += 1
                if session["cancel"].is_set():
                    break
        except Exception as error:
            self.last_error = f"Streaming speech failed: {error}"
            session["state"] = "error"
        finally:
            if session["cancel"].is_set():
                session["state"] = "interrupted"
            elif session["spoken"]:
                session["state"] = "completed"
            elif session["failed"]:
                session["state"] = "error"
            session["done"].set()
            with self._stream_lock:
                if self._stream is session:
                    self._stream = None
                # Only the newest session may be the last one. An old
                # worker finishing late must not overwrite the facts
                # of the session that replaced it.
                current = self._stream
                if current is None or current["started_at"] >= session["started_at"]:
                    self._last_stream = session
            with self._lock:
                self._speaking = False

    def stop(self):
        """Stop the current sound at once. True when speech was active."""
        was = self.speaking
        if self.stream_active():
            self.stream_cancel()
            return True
        try:
            self.engine.stop()
        except Exception:
            pass
        with self._lock:
            self._speaking = False
        return was

    def unload(self):
        """Stop and free the active engine. Safe when never loaded."""
        self.stop()
        try:
            self.engine.unload()
        except Exception as error:
            self.last_error = f"Could not unload the engine: {error}"
            return False
        return True

    # -- voice choice and preview (delegated, honest False) ---------------

    def set_voice(self, language, voice_id):
        try:
            return bool(self.engine.set_voice(language, voice_id))
        except Exception as error:
            self.last_error = f"Could not set the voice: {error}"
            return False

    def preview_voice(self, language, voice_id):
        if not self.enabled:
            self.last_error = "Speech is turned off."
            return False
        try:
            return bool(self.engine.preview_voice(language, voice_id))
        except Exception as error:
            self.last_error = f"Could not preview the voice: {error}"
            return False
