"""
Multilingual speech recognition for JARVIS.

The installed faster-whisper model (Whisper large-v3-turbo) already
understands English, Hindi and Marathi, so no second model is needed.  This
file detects the language, keeps the original script, and reports how sure
the model was.
"""

import numpy as np
from faster_whisper import WhisperModel

from config.settings import Settings
from speech.languages import (
    build_result,
    collapse_repeats,
    confidence_label,
    is_auto,
    language_name,
    normalise_spaces,
    resolve_language,
    supported_languages,
)


class SpeechRecognizer:

    def __init__(self, model=None):

        if model is not None:
            self.model = model
            return

        print("Loading JARVIS speech recognition...")

        self.model = WhisperModel(
            str(Settings.WHISPER_MODEL_PATH),
            device=Settings.WHISPER_DEVICE,
            compute_type=Settings.WHISPER_COMPUTE_TYPE,
        )

        print(
            "Speech recognition ready! Languages: "
            + supported_languages()
        )

    # ------------------------------------------------------------------

    def transcribe(self, audio_path, language=None):
        """
        Transcribe one recording.

        `language` may be a code ("hi"), a name ("Hindi"), or None / "auto"
        to let the model detect it.  The result keeps the spoken text in its
        own script and adds the detected language and a confidence label.
        """

        chosen = self._chosen_language(language)

        options = {
            "beam_size": Settings.SPEECH_BEAM_SIZE,
            "vad_filter": True,
        }

        if chosen is not None:
            options["language"] = chosen

        if Settings.SPEECH_INITIAL_PROMPT:
            options["initial_prompt"] = Settings.SPEECH_INITIAL_PROMPT

        audio = load_audio(audio_path)

        try:
            segments, info = self.model.transcribe(audio, **options)
        except Exception as error:
            raise RuntimeError(
                f"I could not read that recording: {error}"
            ) from error

        return self._build(segments, info, chosen)

    # ------------------------------------------------------------------

    def _chosen_language(self, language):
        """The forced language code, or None when the model must detect it."""

        if not is_auto(language):
            resolved = resolve_language(language)

            if resolved is not None:
                return resolved

            if language is not None and str(language).strip():
                # An unknown name: let the model try, do not guess.
                return None

        if not Settings.SPEECH_AUTO_DETECT:
            return resolve_language(Settings.SPEECH_DEFAULT_LANGUAGE)

        return None

    def _build(self, segments, info, chosen):
        pieces = []
        logprobs = []
        no_speech = []
        count = 0

        try:
            for segment in segments:
                text = getattr(segment, "text", "")

                if text and text.strip():
                    pieces.append(text.strip())
                    count += 1

                avg = getattr(segment, "avg_logprob", None)

                if isinstance(avg, (int, float)):
                    logprobs.append(float(avg))

                silent = getattr(segment, "no_speech_prob", None)

                if isinstance(silent, (int, float)):
                    no_speech.append(float(silent))
        except Exception:
            # A broken segment must not lose the words already collected.
            pass

        text = normalise_spaces(" ".join(pieces))

        if Settings.SPEECH_DEDUPE_REPEATS:
            text = collapse_repeats(text)

        detected = getattr(info, "language", None) if info else None

        language = detected or chosen or Settings.SPEECH_DEFAULT_LANGUAGE

        probability = (
            getattr(info, "language_probability", None) if info else None
        )

        avg_logprob = min(logprobs) if logprobs else None
        no_speech_prob = max(no_speech) if no_speech else None

        confidence = confidence_label(
            avg_logprob,
            no_speech_prob,
            Settings.SPEECH_MIN_AVG_LOGPROB,
            Settings.SPEECH_MAX_NO_SPEECH_PROB,
        )

        result = build_result(
            text=text,
            language=detected,
            probability=probability,
            avg_logprob=avg_logprob,
            no_speech_prob=no_speech_prob,
            confidence=confidence,
            fallback_language=Settings.SPEECH_DEFAULT_LANGUAGE,
            segment_count=count,
        )

        result["requested_language"] = chosen

        return result


def load_audio(audio_path, sample_rate=16000):
    """
    The recording as 16 kHz mono samples, or the path when it cannot be read.

    The samples are read with soundfile, which needs no video library, so a
    recording cannot fail because of the PyAV build.  faster-whisper still
    gets a normal path when soundfile cannot read the file.
    """

    try:
        import soundfile as sf

        data, rate = sf.read(
            str(audio_path), dtype="float32", always_2d=True
        )
    except Exception:
        return str(audio_path)

    if data.size == 0:
        return str(audio_path)

    mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
    mono = np.ascontiguousarray(mono, dtype=np.float32)

    if rate == sample_rate:
        return mono

    # Simple linear resampling: enough for speech, and no extra package.
    duration = mono.shape[0] / float(rate)
    target_count = max(1, int(round(duration * sample_rate)))
    target_times = np.linspace(0.0, duration, target_count, endpoint=False)
    source_times = np.arange(mono.shape[0]) / float(rate)

    return np.ascontiguousarray(
        np.interp(target_times, source_times, mono), dtype=np.float32
    )


def describe_result(result):
    """A short line for the console, or for a log file."""

    language = language_name(result.get("language"))
    confidence = result.get("confidence", "unknown")

    return f"{language} ({confidence} confidence)"


if __name__ == "__main__":

    recognizer = SpeechRecognizer()

    print(f"\nSupported languages: {supported_languages()}")
    print(f"Auto detect: {Settings.SPEECH_AUTO_DETECT}")

    print("\nTranscribing microphone-test.wav...")

    result = recognizer.transcribe("microphone-test.wav")

    print("\nDetected language:", describe_result(result))
    print("Recognized text:", result["text"])

    if result["warning"]:
        print("Warning:", result["warning"])
