"""
Shared backend services for the desktop application.

DesktopService owns the one JARVIS assistant and the one conversation store.
VoiceService owns microphone recording, Whisper transcription and Piper
speech. Both send their text through the same DesktopService.
"""

import queue
import threading
import time
from pathlib import Path

from agents import FileAgent
from app.assistant import JARVIS
from app.saarthi import (
    ConnectionStatus,
    SaarthiConfig,
    SaarthiConfigError,
    SaarthiConnectionWorker,
)
from app.text_chat import friendly_error
from app.ui.store import ConversationStore
from computer_control.folder_access import FolderAccessStore
from app.bounded_queue import DropOldQueue
from config.settings import Settings


HISTORY_LIMIT = 40

TOOL_LABELS = {
    "move_mouse": "Moving mouse",
    "drag_mouse": "Dragging mouse",
    "click_mouse": "Clicking",
    "double_click": "Double-clicking",
    "right_click": "Right-clicking",
    "scroll_mouse": "Scrolling",
    "get_mouse_position": "Reading mouse position",
    "get_screen_size": "Reading screen size",
    "type_text": "Typing text",
    "type_text_in_application": "Typing in application",
    "focus_application": "Switching application",
    "press_key": "Pressing a key",
    "press_shortcut": "Pressing a shortcut",
    "capture_screen": "Capturing screen",
    "capture_active_window": "Capturing window",
    "extract_screen_text": "Reading screen text",
    "list_directory": "Listing folder",
    "open_folder": "Opening folder",
    "search_files": "Searching files",
    "search_web": "Searching the web",
    "fetch_webpage": "Reading a web page",
    "summarize_webpage": "Summarising a web page",
    "get_current_weather": "Reading current weather",
    "list_calendar_events": "Reading your calendar",
    "add_calendar_event": "Adding to your calendar",
    "delete_calendar_event": "Deleting from your calendar",
    "get_weather_forecast": "Reading the forecast",
}


def tool_label(name):
    return TOOL_LABELS.get(str(name), str(name).replace("_", " ").capitalize())


class DesktopService:
    """One assistant, one store, one conversation at a time."""

    def __init__(
        self,
        assistant=None,
        store=None,
        events=None,
        folder_access=None,
        saarthi=None,
    ):

        if folder_access is None and assistant is not None:
            folder_access = getattr(
                getattr(assistant, "locations", None), "access", None
            )

        self.folder_access = (
            folder_access
            if folder_access is not None
            else (
                FolderAccessStore()
                if Settings.FOLDER_ACCESS_ENABLED
                else None
            )
        )

        self.assistant = (
            assistant if assistant is not None else JARVIS(folder_access=self.folder_access)
        )
        self.store = store if store is not None else ConversationStore()
        self.events = (
            events if events is not None else DropOldQueue(maxsize=500)
        )
        # Critical Saarthi events use their own bounded channel. An event is
        # put on exactly one channel, so a UI poll loop cannot see it twice.
        self.critical_events = DropOldQueue(maxsize=64)

        self._lock = threading.RLock()
        self._busy = False
        self._cancel = False
        self.current_id = None
        self.activity = "Ready"
        # The TurnTracker of the latest chat turn, for diagnostics and tests.
        self.last_turn = None
        self.current_turn_id = ""

        # The Task tab shows the live plan. The assistant runs in a
        # worker thread, so the plan travels as an event.
        planner = getattr(self.assistant, "planner", None)
        if planner is not None:
            planner.on_update = self._on_plan_update

        self.files = getattr(self.assistant, "files", None)
        self.background = None
        self.saarthi = None

        if Settings.BACKGROUND_AGENT_ENABLED and self.files is not None:
            self.background = FileAgent(
                manager=getattr(self.files, "files", None),
                on_complete=self._on_background_complete,
            )

        self._start_saarthi(saarthi)

        rows = self.store.all()
        conversation = rows[0] if rows else self.store.new()
        self.open_conversation(conversation["id"])

    # ------------------------------------------------------------------
    # conversation handling
    # ------------------------------------------------------------------

    def open_conversation(self, conversation_id):
        row = self.store.get(conversation_id)

        if row is None:
            return None

        with self._lock:
            self.assistant.reset()

            history = [
                message for message in row["messages"]
                if message.get("role") in ("user", "assistant")
            ][-HISTORY_LIMIT:]

            for message in history:
                self.assistant.conversation.append({
                    "role": message["role"],
                    "content": str(message.get("text", "")),
                })

            self.current_id = row["id"]

        return row

    def current(self):
        return self.store.get(self.current_id)

    def messages(self):
        row = self.current()

        return list(row["messages"]) if row else []

    def new_conversation(self):
        with self._lock:
            row = self.store.new()
            self.open_conversation(row["id"])

        return row

    def switch(self, conversation_id):
        return self.open_conversation(conversation_id)

    def rename(self, conversation_id, title):
        return self.store.rename(conversation_id, title)

    def set_pinned(self, conversation_id, pinned):
        return self.store.set_pinned(conversation_id, pinned)

    def clear(self, conversation_id):
        """Clear one conversation, even when it is not the open one."""

        if conversation_id is None:
            return False

        with self._lock:
            cleared = self.store.clear(conversation_id)

            if cleared and conversation_id == self.current_id:
                self.assistant.reset()

        return cleared

    def delete(self, conversation_id):
        removed = self.store.delete(conversation_id)

        if removed and conversation_id == self.current_id:
            rows = self.store.all()
            row = rows[0] if rows else self.store.new()
            self.open_conversation(row["id"])

        return removed

    def clear_current(self):
        return self.clear(self.current_id)

    # ------------------------------------------------------------------
    # message editing
    # ------------------------------------------------------------------

    def _rebuild_history(self):
        """Reset the assistant and replay the stored messages again."""

        row = self.store.get(self.current_id)
        messages = row["messages"] if row else []

        with self._lock:
            self.assistant.reset()

            history = [
                message for message in messages
                if message.get("role") in ("user", "assistant")
            ][-HISTORY_LIMIT:]

            for message in history:
                self.assistant.conversation.append({
                    "role": message["role"],
                    "content": str(message.get("text", "")),
                })

    def delete_message(self, index):
        """Delete one message from the open conversation."""

        if self._busy or self.current_id is None:
            return False

        removed = self.store.delete_message(self.current_id, index)

        if removed:
            self._rebuild_history()

        return removed

    def truncate_messages(self, index):
        """Remove a message and every later message from the conversation."""

        if self._busy or self.current_id is None:
            return False

        removed = self.store.truncate_messages(self.current_id, index)

        if removed:
            self._rebuild_history()

        return removed

    def regenerate(self, index):
        """Prepare an assistant reply for regeneration.

        Returns (status, text, source). A turn that ran a real action is
        never repeated silently: its status is "action" and the history
        stays unchanged.
        """

        if self._busy or self.current_id is None:
            return "busy", "", ""

        row = self.current()
        messages = list(row["messages"]) if row else []

        if not (0 <= index < len(messages)):
            return "invalid", "", ""

        if messages[index].get("role") != "assistant":
            return "invalid", "", ""

        user_index = None

        for position in range(index - 1, -1, -1):
            if messages[position].get("role") == "user":
                user_index = position
                break

        if user_index is None:
            return "invalid", "", ""

        user_message = messages[user_index]
        text = str(user_message.get("text", ""))

        if not text.strip():
            return "invalid", "", ""

        source = str(user_message.get("source") or "text")

        if source not in ("text", "voice"):
            source = "text"

        removed = messages[user_index:]
        action = any(
            message.get("role") == "tool"
            or message.get("source") == "screen"
            or bool(message.get("action"))
            for message in removed
        )

        if action:
            return "action", text, source

        if not self.store.truncate_messages(self.current_id, user_index):
            return "invalid", "", ""

        self._rebuild_history()
        return "ok", text, source

    def set_feedback(self, index, value):
        """Save thumbs up/down feedback on an assistant reply."""

        if self.current_id is None:
            return False

        return self.store.set_feedback(self.current_id, index, value)

    # ------------------------------------------------------------------
    # messages
    # ------------------------------------------------------------------

    @property
    def busy(self):
        return self._busy

    def _stream_should_stop(self):
        with self._lock:
            return bool(self._cancel)

    def cancel(self):
        """Stop the current answer now.

        Sets the stop flag the stream reader checks between chunks, so
        generation ends at once instead of after the full reply. The
        partial text is never kept in history.
        """

        with self._lock:
            was_busy = bool(self._busy)
            if self._busy:
                self._cancel = True

        self.activity = "Stopping"

    def audit_mark(self):
        return len(self._audit().records) if self._audit() is not None else 0

    def _audit(self):
        system = getattr(self.assistant, "tool_system", None)

        return getattr(system, "audit", None)

    def audit_since(self, mark):
        audit = self._audit()

        if audit is None:
            return []

        return list(audit.records[mark:])

    def _on_plan_update(self, plan):
        """Publish one plan change for the Task tab."""

        self.events.put({
            "type": "plan_update",
            "plan": plan,
            "conversation": self.current_id,
        })

    def _on_background_complete(self, job, result):
        """Append the background result to the conversation it belongs to."""

        conversation = (job.get("metadata") or {}).get("conversation") or self.current_id

        if conversation is None:
            return

        if result.get("status") == "ok":
            text = result.get("message") or "Done."
        else:
            text = (
                "I could not do that in the background: "
                + str(result.get("message") or "unknown error")
            )

        from tools.lifecycle import new_turn_id

        self.store.append(conversation, "assistant", text, source="background")
        self.events.put({
            "type": "reply",
            "role": "assistant",
            "text": text,
            "source": "background",
            "conversation": conversation,
            "turn_id": new_turn_id("bg"),
        })
        self.activity = "Ready"

    def send(self, text, source="text"):
        """Send one message. Safe to call from a worker thread."""

        message = " ".join(str(text if text is not None else "").split())

        if not message or self.current_id is None:
            return None

        with self._lock:
            if self._busy:
                return None

            self._busy = True
            self._cancel = False

        from tools.lifecycle import (
            CANCELLED,
            CLASSIFYING,
            FAILED,
            SUCCEEDED,
            TurnTracker,
        )

        # One turn id and one terminal reply guard for this user turn.
        turn = TurnTracker(message=message)
        turn.transition(CLASSIFYING)
        turn_id = turn.turn_id
        self.last_turn = turn
        with self._lock:
            self.current_turn_id = turn_id

        self.activity = "Thinking"
        # A Code Studio Ask JARVIS turn carries the open file as context.
        # Keep only the question in history, so a later chat turn does
        # not replay the file text or the context markers.
        stored_message = message
        if message.startswith("[Code Studio]"):
            question = message.rsplit("Question:", 1)[-1].strip()
            if question:
                stored_message = question
        self.store.append(
            self.current_id, "user", stored_message, source=source
        )

        # A write with explicit content is queued to the background agent so
        # the chat does not wait for the disk. The worker posts the result.
        job = None
        if (
            self.background is not None
            and self.files is not None
            and not message.startswith("[Code Studio]")
        ):
            try:
                job = self.background.make_job(message)
            except Exception:
                job = None

        if job is not None and self.background is not None:
            if not self.background.running:
                self.background.start()

            try:
                self.background.submit(
                    **job,
                    metadata={"conversation": self.current_id},
                )
            except Exception:
                job = None

        if job is not None and self.background is not None:
            reply = (
                "Working on that in the background\u2014I'll confirm when "
                "the file is written."
            )
            self.activity = "Working in background"
            with self._lock:
                self._busy = False
                self._cancel = False
            self.store.append(
                self.current_id, "assistant", reply, source=source,
                extra={"action": True},
            )
            turn.finish(
                SUCCEEDED, reply, capability="background_agent",
                operation="file_write",
            )
            if turn.mark_responded():
                self.events.put({
                    "type": "reply",
                    "role": "assistant",
                    "text": reply,
                    "source": source,
                    "conversation": self.current_id,
                    "turn_id": turn_id,
                })
            return reply

        snapshot = list(self.assistant.conversation)
        mark = self.audit_mark()
        role = "assistant"
        last_stream_at = [0.0]
        stream_text = [""]
        last_sent = [""]

        def _on_chunk(full):
            stream_text[0] = str(full or "")
            now = time.monotonic()
            # Buffer: at most one event per 80 ms. Small pieces still
            # feel live; the UI never repaints per token.
            if now - last_stream_at[0] < 0.08:
                return
            last_stream_at[0] = now
            last_sent[0] = stream_text[0]
            self.events.put({
                "type": "stream_chunk",
                "text": stream_text[0],
                "conversation": self.current_id,
                "turn_id": turn_id,
            })
            self.activity = "Generating"

        def _ask_with_stream():
            try:
                return self.assistant.ask(
                    message,
                    on_chunk=_on_chunk,
                    should_stop=self._stream_should_stop,
                    turn_id=turn_id,
                )
            except TypeError:
                pass
            try:
                return self.assistant.ask(
                    message,
                    on_chunk=_on_chunk,
                    should_stop=self._stream_should_stop,
                )
            except TypeError:
                # Older ask() fakes in tests take one argument. The
                # real JARVIS.ask accepts the streaming arguments.
                return self.assistant.ask(message)

        failure_category = ""

        try:
            reply = _ask_with_stream()
            reply = str(reply if reply is not None else "").strip()

            # Flush the last pieces once. The throttle above may hold
            # the tail; the final bubble must show every word.
            if stream_text[0] and stream_text[0] != last_sent[0]:
                self.events.put({
                    "type": "stream_chunk",
                    "text": stream_text[0],
                    "conversation": self.current_id,
                    "turn_id": turn_id,
                })

            if not reply:
                # A stopped stream also lands here with partial text.
                # Keep the stop honest: no fake empty-answer error.
                with self._lock:
                    was_cancelled = bool(self._cancel)
                if was_cancelled:
                    from app.llm_client import StreamStopped

                    raise StreamStopped()
                reply = "The model returned an empty answer."
                role = "error"
                failure_category = "empty_answer"
        except Exception as error:
            from app.llm_client import StreamStopped

            if isinstance(error, StreamStopped):
                with self._lock:
                    self._cancel = True
                # Fall through to the cancelled handling below.
                reply = ""
                role = "assistant"
                with self._lock:
                    cancelled = self._cancel
                    self._cancel = False
                    self._busy = False
                self.assistant.conversation = snapshot
                self.store.remove_last_user(self.current_id)
                self.activity = "Stopped"
                turn.finish(CANCELLED, "Stopped", error_category="cancelled")
                if turn.mark_responded():
                    self.events.put({"type": "stopped", "turn_id": turn_id})
                return None
            reply = friendly_error(error)
            role = "error"
            failure_category = "assistant_error"

        with self._lock:
            cancelled = self._cancel
            self._cancel = False
            self._busy = False

        if cancelled:
            # Put the brain back the way it was, so a stopped answer is
            # never part of the next request.
            self.assistant.conversation = snapshot
            self.store.remove_last_user(self.current_id)
            self.activity = "Stopped"
            turn.finish(CANCELLED, "Stopped", error_category="cancelled")
            if turn.mark_responded():
                self.events.put({"type": "stopped", "turn_id": turn_id})

            return None

        records = self.audit_since(mark)

        for record in records:
            self.store.append_tool(
                self.current_id,
                record.tool,
                record.status,
                record.message,
                record.duration,
            )

        action_ran = bool(records) or bool(
            getattr(self.assistant, "last_reply_was_local", False)
        )
        extra = {"action": True} if action_ran and role != "error" else None
        self.store.append(
            self.current_id, role, reply, source=source, extra=extra
        )
        self.activity = "Ready"
        turn.finish(
            FAILED if role == "error" else SUCCEEDED,
            reply,
            capability="chat",
            operation="reply",
            error_category=failure_category,
            retryable=(role == "error"),
        )
        if turn.mark_responded():
            self.events.put({
                "type": "reply",
                "role": role,
                "text": reply,
                "source": source,
                "conversation": self.current_id,
                "turn_id": turn_id,
            })

        return reply

    def _start_saarthi(self, saarthi=None):
        """Start the opt-in Saarthi worker without blocking JARVIS startup."""

        if saarthi is not None:
            self.saarthi = saarthi
            try:
                self.saarthi.start()
            except Exception:
                self.saarthi = None
            return

        try:
            config = SaarthiConfig.from_env()
        except SaarthiConfigError as error:
            # Bad optional integration settings must not stop JARVIS itself.
            self.events.put({
                "type": "saarthi_status",
                "status": ConnectionStatus(
                    error_category="configuration",
                    error_message=str(error),
                ).to_dict(),
            })
            return

        if not config.enabled:
            return

        self.saarthi = SaarthiConnectionWorker(
            config, events=self.events, critical_events=self.critical_events
        )
        try:
            self.saarthi.start()
        except Exception:
            self.saarthi = None

    def language(self):
        return getattr(self.assistant, "language", "en")

    def close(self):
        if self.saarthi is not None:
            try:
                self.saarthi.stop()
            except Exception:
                pass
        if self.background is not None:
            self.background.stop()
        try:
            self.agent.unload()
        except Exception:
            pass
        mcp_host = getattr(self.assistant, "mcp_host", None)
        if mcp_host is not None:
            try:
                mcp_host.close()
            except Exception:
                pass
        # The speech agent lives on VoiceService, which this service
        # does not own. Cross-reference, so a window that wired the
        # two together also frees the loaded engine (and with Maya,
        # its GPU memory) when the app closes.
        voice = getattr(self, "voice", None)
        if voice is not None:
            try:
                agent = voice.speech_agent()
                agent.stream_cancel()
                agent.unload()
            except Exception:
                pass
        self.store.save()


class VoiceService:
    """Microphone, Whisper and Piper, with one operation at a time."""

    def __init__(
        self,
        events=None,
        recorder=None,
        recognizer=None,
        speaker=None,
        recorder_factory=None,
        recognizer_factory=None,
        speaker_factory=None,
        agent=None,
        recording_path=None,
    ):

        self.events = (
            events if events is not None else DropOldQueue(maxsize=500)
        )

        self._recorder = recorder
        self._recognizer = recognizer
        self._speaker = speaker
        # Speech Agent: all spoken output goes through this one agent.
        # An injected speaker (tests) is wrapped by the agent, so there
        # is still exactly one speech path and one Piper instance.
        self.agent = agent
        if self.agent is None:
            from voice.speech_agent import SpeechAgent

            self.agent = SpeechAgent(
                speaker=speaker, speaker_factory=speaker_factory
            )

        self._recorder_factory = recorder_factory
        self._recognizer_factory = recognizer_factory
        self._speaker_factory = speaker_factory

        self.recording_path = (
            Path(recording_path)
            if recording_path is not None
            else Path(Settings.RECORDING_PATH)
        )

        self._lock = threading.RLock()
        self._recording = False
        self._speaking = False
        self._stop_event = threading.Event()
        self._finish_event = threading.Event()
        # True once the recorder heard sound above its threshold. The
        # recorder itself only returns a file or False, so this flag is
        # set by the speech callback below when the recorder gives one.
        self._speech_heard = False
        # Last text sent onward, so the same words are not sent twice.
        self._last_sent_text = ""
        self._last_sent_at = 0.0
        self._stream_reported = False
        self._recording_serial = 0
        self._diagnostics = {}

    # ------------------------------------------------------------------

    @property
    def recording(self):
        return self._recording

    @property
    def speaking(self):
        return self._speaking

    def _get_recorder(self):
        if self._recorder is None:
            if self._recorder_factory is not None:
                self._recorder = self._recorder_factory()
            else:
                from speech.recorder import VoiceRecorder

                self._recorder = VoiceRecorder()

        return self._recorder

    def _get_recognizer(self):
        if self._recognizer is None:
            if self._recognizer_factory is not None:
                self._recognizer = self._recognizer_factory()
            else:
                from speech.recognizer import SpeechRecognizer

                self._recognizer = SpeechRecognizer()

        return self._recognizer

    @property
    def speaker(self):
        """The wrapped speaker, kept for existing callers and tests."""

        engine = getattr(self.agent, "engine", None)
        return getattr(engine, "speaker", None) if engine else None

    def speech_agent(self):
        """The one shared Speech Agent for chat and HUD."""

        return self.agent

    def _get_speaker(self):
        # Kept for compatibility. Real speech now goes through the
        # agent; this only hands back the speaker the agent holds.
        engine = self.agent.engine
        speaker = getattr(engine, "speaker", None)
        if speaker is None:
            engine.load()
            speaker = getattr(engine, "speaker", None)
        self._speaker = speaker
        return speaker

    # ------------------------------------------------------------------

    def start_recording(self, on_speech=None):
        """Start one recording. A second call while recording is refused.

        on_speech, when given, is called from the record worker the
        first time the recorder reports that speech started. It tells
        the interface a person is speaking, not just that the mic is on.
        """

        with self._lock:
            if self._recording:
                return False

            self._recording = True
            self._speech_heard = False
            self._stop_event = threading.Event()
            self._finish_event = threading.Event()
            self._recording_serial += 1
            self._diagnostics = {
                "recording_id": self._recording_serial,
                "microphone_device": Settings.VOICE_INPUT_DEVICE,
                "state_transition": ["recording_started"],
            }

        self._on_speech = on_speech
        self.events.put({"type": "recording", "on": True})
        thread = threading.Thread(
            target=self._record_worker, daemon=True
        )
        thread.start()

        return True

    def stop_recording(self):
        with self._lock:
            if not self._recording:
                return False

            self._stop_event.set()

        return True

    def send_recording(self):
        """Finish the current recording and transcribe it.

        The Stop button calls `stop_recording` and cancels. This method is
        for the Send button: it keeps the speech collected so far.
        """

        with self._lock:
            if not self._recording:
                return False

            self._finish_event.set()

        self.events.put({"type": "activity", "text": "Transcribing"})

        return True

    def _diagnostics_snapshot(self):
        """Safe voice metadata: no raw audio and no transcript text."""

        diagnostics = dict(getattr(self, "_diagnostics", {}) or {})
        transitions = list(diagnostics.get("state_transition") or [])
        diagnostics["state_transition"] = transitions
        return diagnostics

    def _note_transition(self, state):
        diagnostics = getattr(self, "_diagnostics", None)
        if isinstance(diagnostics, dict):
            diagnostics.setdefault("state_transition", []).append(str(state))

    def _voice_error_event(self, category, message):
        self._note_transition("error:" + str(category))
        return {
            "type": "voice_error",
            "category": str(category),
            "message": message,
            "diagnostics": self._diagnostics_snapshot(),
        }

    def _record_worker(self):
        diagnostics = self._diagnostics

        def _heard_speech():
            with self._lock:
                if self._speech_heard:
                    return
                self._speech_heard = True
            self._note_transition("speech_detected")
            self.events.put({
                "type": "speech_detected",
                "diagnostics": self._diagnostics_snapshot(),
            })

        try:
            recorder = self._get_recorder()
            options = {
                "stop_event": self._stop_event,
                "finish_event": self._finish_event,
            }
            saved = None
            last_error = None
            # Older recorders take fewer keyword arguments. Try the full
            # call first, then the smaller forms.
            for extra in (
                {"on_speech": _heard_speech, "diagnostics": diagnostics},
                {"on_speech": _heard_speech},
                {"diagnostics": diagnostics},
                {},
            ):
                try:
                    saved = recorder.record(
                        self.recording_path, **options, **extra
                    )
                    last_error = None
                    break
                except TypeError as error:
                    last_error = error
                    continue
            if last_error is not None:
                raise last_error
        except Exception as error:
            self._finish_recording()
            self.events.put(
                self._voice_error_event(
                    "microphone_unavailable",
                    f"I could not record from the microphone. {error}",
                )
            )
            return

        if self._stop_event.is_set() and not self._finish_event.is_set():
            self._finish_recording()
            self._note_transition("cancelled")
            self.events.put({
                "type": "recording_cancelled",
                "diagnostics": self._diagnostics_snapshot(),
            })
            return

        if not saved:
            # No speech (or Send pressed before any word). Always end
            # the recording state so no interface stays stuck listening.
            failure = str((diagnostics or {}).get("failure") or "")
            self._finish_recording()
            if failure == "cancelled":
                category = "cancelled"
            elif failure in ("empty_audio", "microphone_empty_audio"):
                category = "empty_audio"
            elif failure.startswith("microphone"):
                category = "recording_failed"
            else:
                category = "no_speech"
            self.events.put(
                self._voice_error_event(
                    category,
                    "I did not hear any speech. Please try again.",
                )
            )
            return

        self._note_transition("transcribing")
        self.events.put({"type": "activity", "text": "Transcribing"})
        transcribe_started = time.monotonic()

        try:
            recognizer = self._get_recognizer()
            result = recognizer.transcribe(str(self.recording_path))
            text = " ".join(str(result.get("text", "")).split())
        except Exception as error:
            self._finish_recording()
            self.events.put(
                self._voice_error_event(
                    "transcription_failed",
                    f"I could not understand the recording. {error}",
                )
            )
            return

        diagnostics["transcription_duration"] = round(
            time.monotonic() - transcribe_started, 3
        )
        diagnostics["transcription_empty"] = not bool(text)

        self._finish_recording()

        if not text:
            self.events.put(
                self._voice_error_event(
                    "empty_transcription",
                    "I did not catch any words. Please try again.",
                )
            )
            return

        # Do not send the same words twice in a row. A repeated line
        # right after the last one is almost always the mic hearing
        # the speaker, or a double trigger.
        now = time.monotonic()
        with self._lock:
            duplicate = (
                text == self._last_sent_text
                and now - self._last_sent_at < 10.0
            )
            if not duplicate:
                self._last_sent_text = text
                self._last_sent_at = now

        if duplicate:
            self.events.put({
                "type": "speech_duplicate",
                "text": text,
                "diagnostics": self._diagnostics_snapshot(),
            })
            return

        self._note_transition("finished")
        self.events.put({
            "type": "speech",
            "text": text,
            "language": result.get("language"),
            "confidence": result.get("confidence"),
            "diagnostics": self._diagnostics_snapshot(),
        })

    def _finish_recording(self):
        with self._lock:
            self._recording = False
            self._finish_event.clear()

        self.events.put({"type": "recording", "on": False})

    def transcribe(self, audio_path):
        """Transcribe a WAV file with the one shared recogniser.

        The continuous listener records with its own stream, then asks this
        service to read the file. No second Faster-Whisper model is loaded.
        """

        recognizer = self._get_recognizer()
        return recognizer.transcribe(str(audio_path))

    # ------------------------------------------------------------------

    def set_voice(self, language, voice_id):
        """Switch the voice for one language. True when the switch is real."""

        # The agent loads its engine lazily inside set_voice.
        return bool(self.agent.set_voice(language, voice_id))

    def preview_voice(self, language, voice_id):
        """Play one sample with a voice. The saved choice is not changed."""

        done = threading.Event()
        result = {"ok": False}

        def work():
            try:
                result["ok"] = bool(
                    self.agent.preview_voice(language, voice_id)
                )
            except Exception:
                result["ok"] = False
            finally:
                done.set()

        thread = threading.Thread(target=work, daemon=True)
        thread.start()

        return result, done

    def speak(self, text, language=None):
        """Speak one reply in the background. Returns False when busy."""

        message = str(text if text is not None else "").strip()

        if not message:
            return False

        with self._lock:
            if self._speaking:
                return False

            self._speaking = True

        thread = threading.Thread(
            target=self._speak_worker,
            args=(message, language),
            daemon=True,
        )
        thread.start()

        return True

    # -- live streaming speech ---------------------------------------
    #
    # The window opens a session with the first reply chunk, feeds
    # each chunk as it arrives, and finishes it at the reply event.
    # The agent queues and speaks sentences in the background while
    # the rest of the reply is still being generated. Stop cancels
    # the session and drops every queued sentence.

    def stream_begin(self, language=None):
        with self._lock:
            if self._speaking:
                return False
            self._speaking = True
            self._stream_reported = False
        self.events.put({"type": "speech_state", "state": "preparing"})
        self.events.put({"type": "speaking", "on": True})
        try:
            self.agent.stream_begin(language)
        except Exception as error:
            with self._lock:
                self._speaking = False
            self.events.put({"type": "speech_state", "state": "error"})
            self.events.put({
                "type": "voice_error",
                "message": f"I could not start streaming speech. {error}",
            })
            return False
        return True

    def stream_feed(self, chunk):
        try:
            return self.agent.stream_feed(chunk)
        except Exception:
            return []

    def stream_finish(self):
        try:
            ok = self.agent.stream_finish()
        except Exception:
            ok = False
        if not ok:
            with self._lock:
                self._speaking = False
            self.events.put({"type": "speaking", "on": False})
        return ok

    def sync_stream_state(self):
        """Publish the agent stream state into the voice service.

        Called by the window after each stream chunk. When the
        agent session ends (its queue drained), this clears the
        speaking flag, posts the finished state, and turns the
        speaking indicator off. Without it the windows would keep
        showing Speaking forever after a streamed reply.
        """

        try:
            active = bool(self.agent.stream_active())
        except Exception:
            active = False
        if active:
            return False
        # A plain (non-stream) speak() also sets _speaking. Only a
        # stream session may be cleared here, and only once.
        status = self.stream_status()
        if not status.get("ever"):
            return False
        with self._lock:
            was = self._speaking
            if was:
                self._speaking = False
                self._stream_reported = True
        if was:
            state = str(status.get("state") or "")
            if state:
                self.events.put({"type": "speech_state", "state": state})
            self.events.put({"type": "speaking", "on": False})
        return was

    def stream_cancel(self):
        try:
            ok = self.agent.stream_cancel()
        except Exception:
            ok = False
        with self._lock:
            was = self._speaking
            self._speaking = False
        if was or ok:
            self.events.put({"type": "speech_state", "state": "interrupted"})
            self.events.put({"type": "speaking", "on": False})
        return ok

    def stream_status(self):
        try:
            return self.agent.stream_status()
        except Exception:
            return {"active": False, "state": "", "queue": 0}

    def stream_active(self):
        try:
            return bool(self.agent.stream_active())
        except Exception:
            return False

    def _speak_worker(self, message, language):

        self.events.put({"type": "speech_state", "state": "preparing"})
        self.events.put({"type": "speaking", "on": True})

        try:
            self.agent.speak(message, language=language)
        except Exception as error:
            self.events.put({
                "type": "voice_error",
                "message": f"I could not speak the answer. {error}",
            })
            self.events.put({"type": "speech_state", "state": "error"})
        finally:
            with self._lock:
                self._speaking = False

            self.events.put({"type": "speech_state", "state": "completed"})
            self.events.put({"type": "speaking", "on": False})

    def stop_speaking(self):
        if self.stream_active():
            return self.stream_cancel()

        was_speaking = bool(self._speaking or self.agent.speaking)
        try:
            self.agent.stop()
        except Exception:
            pass

        with self._lock:
            self._speaking = False

        if was_speaking:
            self.events.put({"type": "speech_state", "state": "interrupted"})
            self.events.put({"type": "speaking", "on": False})

        return was_speaking

    def stop_all(self):
        self.stop_recording()
        self.stop_speaking()

    def interrupt_speech(self):
        """Stop speaking now and drop any queued speech claim.

        The speaker stops at once. The speaking flag is cleared here so
        a new recording or reply can start without waiting for the old
        worker to notice. The old worker still posts speaking off.
        """

        was = self.stop_speaking()
        with self._lock:
            self._speaking = False
        return was

    # ------------------------------------------------------------------

    def status(self):
        """Cheap, non-blocking voice facts for the status panel."""

        whisper = Path(Settings.WHISPER_MODEL_PATH)
        voices = list(Settings.PIPER_VOICE_PATHS.values())
        piper = next((Path(path) for path in voices if Path(path).is_file()), None)

        return {
            "whisper": whisper.exists(),
            "whisper_name": whisper.name,
            "piper": piper is not None,
            "piper_name": piper.name if piper else "no voice file",
            "recording": self._recording,
            "speaking": self._speaking,
            "speech_engine": self.agent.active_engine_id,
            "speech_engines": self.agent.available_engines(),
            "speech_loaded": self.agent.loaded,
            "speech_error": self.agent.last_error,
            "speech_stream": self.stream_status(),
        }


class WakeWordListener:
    """Optional 'Hey Jarvis' listener. It never records by itself."""

    def __init__(
        self,
        events=None,
        can_listen=None,
        model_factory=None,
        threshold=None,
    ):

        self.events = (
            events if events is not None else DropOldQueue(maxsize=200)
        )
        self.can_listen = can_listen or (lambda: True)
        self.threshold = (
            float(threshold)
            if threshold is not None
            else float(Settings.WAKE_THRESHOLD)
        )
        self._model_factory = model_factory

        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        with self._lock:
            if self.running:
                return False

            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, daemon=True
            )
            self._thread.start()

        return True

    def stop(self):
        with self._lock:
            self._stop.set()

        return True

    def _run(self):

        try:
            import numpy as np
            import sounddevice as sd

            if self._model_factory is not None:
                model = self._model_factory()
            else:
                from openwakeword.model import Model

                model = Model(
                    wakeword_models=[Settings.WAKE_WORD_MODEL],
                    inference_framework="onnx",
                )

            self.events.put({"type": "wake_status", "on": True})

            last = 0.0

            with sd.InputStream(
                samplerate=Settings.SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=Settings.WAKE_CHUNK_SIZE,
                device=Settings.VOICE_INPUT_DEVICE,
            ) as microphone:

                while not self._stop.is_set():
                    audio, overflowed = microphone.read(
                        Settings.WAKE_CHUNK_SIZE
                    )

                    if overflowed:
                        continue

                    predictions = model.predict(np.squeeze(audio))
                    score = max(predictions.values()) if predictions else 0.0

                    if (
                        score >= self.threshold
                        and time.monotonic() - last >= 2.0
                        and self.can_listen()
                    ):
                        last = time.monotonic()
                        model.reset()
                        self.events.put({"type": "wake"})
        except Exception as error:
            self.events.put({
                "type": "wake_error",
                "message": f"I could not listen for the wake word. {error}",
            })
        finally:
            self.events.put({"type": "wake_status", "on": False})


def probe_lmstudio():
    """(models, error) from LM Studio. Call this from a worker thread.

    When LM Studio reports the loaded model, JARVIS adopts it if the
    configured model is not loaded.
    """

    from app.model_commands import LMStudioStatus, adopt_loaded_model

    models, loaded, error = LMStudioStatus().details()

    if not error and isinstance(loaded, list):
        adopt_loaded_model(loaded)

    return models, error


def microphone_name():
    """The current input device name, or an error text."""

    try:
        import sounddevice as sd

        device = Settings.VOICE_INPUT_DEVICE
        info = (
            sd.query_devices(device)
            if device is not None
            else sd.query_devices(kind="input")
        )

        return str(info.get("name", "Microphone")), ""
    except Exception as error:
        return "", f"No microphone: {error}"
