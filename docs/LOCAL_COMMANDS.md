# Local computer commands: websites, browsers and screen reading

This page describes the website, browser and screen commands that JARVIS
handles locally. No cloud service is used.

## Website and browser commands

| You say | What JARVIS does |
| --- | --- |
| `open YouTube` | Opens `https://www.youtube.com/` in the default browser. |
| `open youtube video browser` | Same as above. The words "video" and "browser" are not part of the site name. |
| `open GitHub in Chrome` | Starts the allowlisted Google Chrome program with the address as one separate argument. |
| `open YouTube in Brave Browser` | Starts the allowlisted Brave Browser program with the address as one separate argument. |
| `search Python tutorials on YouTube` | Opens a YouTube search page with the query URL-encoded. |
| `search Python documentation on Google` | Opens a Google search page with the query URL-encoded. |
| `open youtube.com` | Opens the safe http or https address in the default browser. |
| `open Brave` or `open Notepad` | Still an application launch, not a website. |

Supported website names are `youtube`, `google` and `github`. An explicit
address must be `http` or `https`. Other names, schemes such as `file:` or
`javascript:`, local file names and sentences with spaces are refused.
`computer_control/web_commands.py` parses the command and
`computer_control/app_launcher.py` (`BrowserLauncher`, `WebsiteOpener`)
performs the launch.

A named browser must be in the application allowlist and in `BROWSER_KEYS`
(`brave`, `chrome`, `edge`). An unknown browser, a non-browser program (for
example `open YouTube in Notepad`) and a missing program each give a clear
failure message and start nothing. The reply says that JARVIS opened the
address; it does not claim that the page finished loading, because there is
no browser automation.

## Application discovery and Brave support

The allowlist lives in `config/applications.py`. Brave Browser is registered
with the aliases `brave` and `brave browser`, the usual per-user and
machine-wide install folders, and the executable name `brave.exe`.

`resolve_executable` checks, in order:

1. The configured executable and known paths.
2. `PATH` (`shutil.which`).
3. Windows App Paths (`HKCU` and `HKLM`, including 32-bit and 64-bit views)
   for `.exe` names.

Every candidate must be an existing file with an allowed program suffix.
Registry access is read-only and optional: a missing key, denied access or a
non-Windows system simply skips that step. An App Paths result is cached for
the session; the cached file is checked again every time and a stale path is
dropped and discovered again. `Settings.APPLICATION_PATHS` and
`Settings.APPLICATIONS_EXTRA` still override or extend the allowlist.

## Screen reading, OCR and vision

`computer_control/screen_toolset.py` registers the screen tools. The master
switch is `Settings.SCREEN_CAPTURE_ENABLED`. Before the first capture of a
session the tool asks for confirmation (`SCREEN_CONFIRM_FIRST_CAPTURE`); the
confirmation message is one capture, deleted at once, nothing sent to the
internet. No capture runs before that confirmation. One confirmation stays
valid for `SCREEN_CONSENT_TTL_SECONDS` (300 seconds by default). After that
the next capture asks again. Set it to 0 to keep the old session-long rule.
Setting `SCREEN_CONFIRM_FIRST_CAPTURE` to true asks every time.

A capability question such as `Can you see my screen?` never captures a
picture and never opens the screen menu. `ControlController.handle` checks
`is_capability_question` and replies from the real capabilities:

- Screen capture enabled and OCR available: JARVIS can take one screenshot
  after permission, read visible text with OCR and delete the picture, but
  it cannot see pictures, colours or layout without a loaded local vision
  model (`SCREEN_CAPABILITY_OCR`).
- OCR not available: JARVIS says OCR is missing and gives the Tesseract and
  pytesseract hint (`SCREEN_CAPABILITY_NO_OCR`).
- Screen capture turned off: `SCREEN_CAPABILITY_OFF`.

A screen reading request such as `what is on my screen?` still goes through
the permission flow above.

These states are separate:

- **Capture**: taking one picture in the system temp folder.
- **OCR**: Tesseract reads visible text from that picture. The text is
  returned in tool data and is never written to the audit log.
- **Vision model**: optional. If a local vision model is loaded in LM Studio,
  `describe_screen` can use it. A text-only model is not a vision model.

For OCR, `extract_screen_text` reports `characters`, `lines`, `words`,
`vision: false` and `cleanup` (`deleted` or `failed`). The picture is deleted
on success and on OCR failure. `ScreenCapture.discard` returns True only when
the file is gone. When a file cannot be deleted, the reply says so and never
claims the picture was deleted.

After a successful screen tool call, `tools/pipeline.py` builds the reply
from the tool result instead of asking the language model to describe what
happened. `ControlController._explain_screen` keeps a truthful model answer
but replaces a reply that denies a real capture (for example "I did not
capture your screen") with the OCR text.

## One turn, one final reply

`tools/lifecycle.py` gives every chat turn a short turn id and a
`TurnTracker`. The tracker moves through `received`, `classifying`,
`awaiting_permission`, `executing`, one terminal state (`succeeded`,
`failed`, `cancelled` or `timed_out`) and `responded`. A terminal result and
`mark_responded()` each succeed once only.

- `DesktopService.send` creates one `TurnTracker` per message and puts the
  same `turn_id` on `stream_chunk`, `reply` and `stopped` events.
  `service.last_turn` keeps the tracker and `service.current_turn_id` the
  current id.
- `JARVIS.ask(..., turn_id=None)` accepts that id, stores
  `jarvis.current_turn_id` and gives it to the control controller and the
  tool pipeline. `jarvis.last_execution` is the execution result with the
  same turn id. A cancelled confirmation in the control controller or the
  tool pipeline is stored with status `cancelled`.
- Regenerate never repeats a real action. `DesktopService.regenerate` returns
  status `action` and keeps the history unchanged when the turn ran a tool,
  a screen capture or a local action reply. The Qt window shows a short note
  and asks the user to send the command again to repeat it.
- `ToolResult.execution()` maps a tool result to an `ExecutionResult` with
  turn id, capability, operation, status, message, error category,
  retryable, cleanup status and structured data. `to_dict()` leaves the data
  out, so OCR text is not copied to short diagnostic forms.
  `ToolPipeline.last_execution` holds the latest result.
- The Qt window drops a second `reply` or `stopped` event for the same turn
  id before it reaches the HUD (`_is_duplicate_turn_event`).
- HUD screen results are saved to the shared conversation (`source:
  "screen"`) with `JarvisHud._deliver_screen_text`, so the chat view, HUD and
  history show the same final text. The old local-only append stays as a
  fallback when no conversation store exists.
- A pending confirmation now carries the time it was asked. After
  `CONTROL_PENDING_TIMEOUT_SECONDS`, `TOOL_PENDING_TIMEOUT_SECONDS` or
  `TASK_PENDING_TIMEOUT_SECONDS` (120 seconds each by default) the waiting
  action is dropped, so a late "yes" cannot run an old action. Unrelated
  words still cancel a fresh waiting action as before.

Tool activity lines stay in the activity area; they are not assistant
messages. A completed screen tool call keeps its grounded reply.

## Voice diagnostics and recovery

`VoiceRecorder.record_from_stream` and `VoiceRecorder.record` accept an
optional `diagnostics` dict. They add safe metadata only: microphone device
id, recording duration, peak RMS level, speech-detected flag, failure label
(`cancelled`, `empty_audio`, `no_speech`, `microphone_*`). Raw audio and
transcript text never go into it.

`VoiceService` adds `recording_id`, the state transitions
(`recording_started`, `speech_detected`, `transcribing`, `finished`),
`transcription_duration` and `transcription_empty`. It sends
`voice_error` with a `category`:

- `microphone_unavailable` and `recording_failed` (real errors),
- `transcription_failed` (real error),
- `no_speech`, `empty_audio`, `empty_transcription`, `cancelled` (normal
  silence or cancellation, not an error).

The Qt window shows a short status line for the normal categories and does
not add an error bubble to the chat. Real microphone and transcription
errors keep the error bubble. Recorders without the new keyword arguments
still work. A repeated `voice_command` for the same recording path is dropped
by `DuplicateGuard` (`_voice_command_guard`), so one recording is never
transcribed twice.

## Known limitations

- Page load is not verified. JARVIS opens the address in the browser and
  says so; it cannot confirm that the page finished loading.
- Website names are limited to YouTube, Google and GitHub.
- Browser discovery and App Paths lookup are tested with faked registry data
  and temporary program files. App Paths lookup runs on Windows only.
- One screen confirmation is valid for `SCREEN_CONSENT_TTL_SECONDS`; a second
  capture after that asks again.
- Extracted screen text goes to the local model for question answering when
  a question was asked and is saved to the local conversation history as the
  assistant reply. The audit log never stores it.
- Vision analysis needs a compatible local vision model loaded in LM Studio.
  OCR text cannot answer questions about colours, images or layout.
- The live browser, screen, microphone and HUD paths need the manual checks
  below; automated tests use fakes.

## Automated checks

Run these with the project virtual environment and without inherited
`SAARTHI_*` variables:

```powershell
.venv/Scripts/python.exe -m unittest tests.test_web_commands tests.test_screen_consistency tests.test_lifecycle -v
.venv/Scripts/python.exe -m unittest tests.test_voice_diagnostics tests.test_app_launch tests.test_screen_tools tests.test_computer_control tests.test_tool_system tests.test_tasks -v
```

The tests fake every program start, browser tab, screen capture, OCR call,
microphone, audio stream, model call and registry read.

## Manual checks (not run automatically)

Type or speak these into JARVIS and watch the real result:

1. `open Brave` - Brave opens (requires Brave installed).
2. `open YouTube` - the default browser shows YouTube.
3. `open YouTube in Brave` - Brave opens YouTube.
4. `open GitHub in Chrome` - Chrome opens GitHub.
5. `search Python tutorials on YouTube` - YouTube search results appear.
6. `open YouTube in Firefox` (or another unlisted browser) - a clear refusal,
   no program starts.
7. `Can you see my screen?` - a capability answer, no capture and no screen
   prompt.
8. `what is on my screen?` - asks for confirmation before any capture.
9. Say `no` - nothing is captured and no picture appears in the temp folder.
10. Ask again and say `confirm` - one capture, then an OCR-based answer that
    mentions the real visible text. Only one assistant message appears.
11. Check `%TEMP%` for `jarvis-screen-*.png` after the answer - no file stays.

## Automatic discovery of installed apps

JARVIS also sees the apps installed on the device. It reads the uninstall
keys, desktop and start-menu shortcuts, App Paths and the usual install
folders. The list is read again on every lookup, so a newly installed app
is found at the next command. JARVIS does not show a list to edit. It
opens a spoken app name when the discovered program file exists.
Every found path is checked against the real file before use.

## Opening applications you add yourself

JARVIS opens programs from one fixed list (`config/applications.py`)
plus the entries in `Settings.APPLICATIONS_EXTRA`. To open another
program, add one entry there. Keep the path to the real program file and
add its usual names.

```
APPLICATIONS_EXTRA = {
    "spotify": {
        "name": "Spotify",
        "executable": r"%APPDATA%\Spotify\Spotify.exe",
        "aliases": ("music", "spotify app"),
    },
}
```

- The path must be a program file (`.exe`, `.com`, `.cmd` or `.bat`).
  A document, a script or a folder is refused.
- The allowlist protects the device. JARVIS still refuses any application
  you do not add.
- A command that names several programs is not one application, so
  `open app one and app two` starts nothing. Send one command per
  application, or use a workflow after you add workflow support.
- If a name is missing from the list, JARVIS says so and lists the names
  it can open. It never guesses a path from your sentence.
- Settings has no application editor in this build, so
  `Settings.APPLICATIONS_EXTRA` in `config/settings.py` is the safe way to
  add programs. Restart JARVIS after the change.
12. `open File Explorer`, `open Brave` and `open Chrome` each start
    one program. `open Brave Browser` and `open Google Chrome` also start
    the right browser.
13. `open app one and app two` starts nothing and says so.
14. Speak two commands in a row, and remain silent once. Silence shows a
    short status line, not an error bubble, and the next command still works.
