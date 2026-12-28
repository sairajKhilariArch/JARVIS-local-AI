"""Lazy faster-whisper transcription. The model loads once."""

import base64
import os
import tempfile
import wave


class SttError(RuntimeError):
    pass


class SpeechToText:
    def __init__(self, model_size="base", device="cpu", compute_type="int8"):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = None

    def _load(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                )
            except Exception as error:
                raise SttError(
                    f"The speech model is unavailable: {error}"
                ) from None
        return self._model

    def transcribe_pcm(self, pcm_b64, sample_rate=16000):
        try:
            raw = base64.b64decode(pcm_b64 or "")
        except Exception:
            raise SttError("The audio data is not valid base64.") from None

        if len(raw) < 2:
            return ""

        if len(raw) % 2:
            raw = raw[:-1]

        handle = tempfile.NamedTemporaryFile(
            suffix=".wav", delete=False
        )
        path = handle.name
        handle.close()

        try:
            with wave.open(path, "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(int(sample_rate or 16000))
                output.writeframes(raw)

            model = self._load()
            segments, _info = model.transcribe(path, vad_filter=True)
            words = []

            for segment in segments:
                text = str(getattr(segment, "text", "") or "").strip()
                if text:
                    words.append(text)

            return " ".join(words).strip()
        except SttError:
            raise
        except Exception as error:
            raise SttError(f"I could not transcribe that audio: {error}") from None
        finally:
            try:
                os.unlink(path)
            except Exception:
                pass
