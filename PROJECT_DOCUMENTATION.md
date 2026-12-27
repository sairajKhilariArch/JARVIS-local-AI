# JARVIS — Project Documentation

> **A voice-first, locally powered personal AI assistant.**
> JARVIS brings speech, local language-model intelligence, computer control, and useful information services into one modular assistant.

<p align="center">
  <img src="assets/jarvis-workflow.svg" alt="Animated JARVIS voice assistant workflow" width="850">
</p>

<p align="center">
  <strong>Listen → Understand → Think → Act → Respond</strong>
</p>

---

## Contents

1. [Project at a glance](#1-project-at-a-glance)
2. [Project vision](#2-project-vision)
3. [What JARVIS is](#3-what-jarvis-is)
4. [Core capabilities](#4-core-capabilities)
5. [How the system works](#5-how-the-system-works)
6. [System architecture](#6-system-architecture)
7. [Main components](#7-main-components)
8. [Technology stack](#8-technology-stack)
9. [Repository structure](#9-repository-structure)
10. [Requirements](#10-requirements)
11. [Installation](#11-installation)
12. [Configuration](#12-configuration)
13. [Running JARVIS](#13-running-jarvis)
14. [Testing and verification](#14-testing-and-verification)
15. [Implementation status](#15-implementation-status)
16. [Development roadmap](#16-development-roadmap)
17. [Design principles](#17-design-principles)
18. [Troubleshooting](#18-troubleshooting)
19. [Long-term vision](#19-long-term-vision)

---

## 1. Project at a glance

| Item                             | Description                           |
| -------------------------------- | ------------------------------------- |
| Project name                     | JARVIS                                |
| Version                          | 3.0.0                                 |
| Project type                     | Voice-first personal AI assistant     |
| Primary language                 | Python                                |
| Primary AI interface             | LM Studio local OpenAI-compatible API (default), optional FreeLLMAPI gateway |
| Speech recognition               | `faster-whisper`                    |
| Voice generation                 | Piper TTS                             |
| Wake-word engine                 | OpenWakeWord                          |
| Main target currently documented | Windows                               |
| Main entry point                 | `app/voice_assistant.py`            |

### The central idea

JARVIS should let a person speak naturally, receive an intelligent response, and ask the computer to perform useful tasks. The assistant is designed around local components where practical, with a modular structure so that capabilities can be improved without rebuilding the entire application.

## 2. Project vision

The goal is to build a personal assistant that feels like a useful interface to the computer—not just a chatbot that returns text.

JARVIS is being developed toward five connected abilities:

1. **Hear:** detect its wake word and capture spoken requests.
2. **Understand:** convert speech into text and interpret the user's intent.
3. **Think:** use a language model to reason about the request and formulate a response.
4. **Act:** use approved computer-control and information tools when a task requires them.
5. **Speak:** respond using generated speech, with text available where appropriate.

The long-term direction is a capable, context-aware assistant that can work with the user's computer while remaining understandable, modular, and controllable.

## 3. What JARVIS is

JARVIS combines several independent systems:

- A voice interface for microphone input and spoken output.
- A speech-to-text engine that transcribes the user's words.
- A local language-model client that communicates with LM Studio.
- A text-to-speech engine that turns responses into audio.
- A wake-word detector for hands-free activation.
- Computer-control modules for supported desktop tasks.
- Information services for news, weather, and web search.

These components are connected by Python code. Each component has a defined responsibility, which makes it easier to test, replace, or extend one part at a time.

**Important:** A feature being listed here does not mean every possible use case is complete. The implementation-status table later in this document distinguishes existing code from work that still needs verification or development.

## 4. Core capabilities

### Voice interaction

JARVIS has a voice-assistant startup flow that initializes speech recognition and voice output. It can capture speech, process a request, and provide a spoken response.

### Local AI conversation

The LLM client sends requests to an OpenAI-compatible local endpoint provided by LM Studio. The current settings documented in the project context use:

- Base URL: `http://localhost:1234/v1`
- Model identifier: `granite-4.2-8b`
- Request timeout: `180` seconds

The actual model must be loaded and served by LM Studio. The model identifier and server configuration must match the local LM Studio setup.

### Wake-word detection

OpenWakeWord is used for wake-word detection. The configured wake phrase in the current project context is `hey_jarvis`.

### Computer interaction

The `computer_control` package contains modules for supported tasks such as clipboard operations, file operations, application launching, window handling, and system controls. The exact operations available depend on the implementation and operating-system permissions.

### Information services

Separate packages are present for news, weather, and web search. These keep information retrieval separate from the voice and LLM layers.

### Project-aware code generation

JARVIS can write one file of code for review, using the selected project's language, structure and style. The `development` package holds the engine. Nothing is written to a file and nothing is run. See section 20 for the details.

### Code modification with approval

JARVIS can change one existing project file. It first shows a proposal with a diff, and writes only after a clear approval. Every applied change has a backup and a history entry, and it can be rolled back. See section 21.

### Development workflows

A single request such as "start a workflow to add a login system" becomes an ordered workflow. JARVIS plans the stages, reuses the development engines, shows the plan and the diff, and stops for approval before any file is written. See section 22.

### Testing and validation

After an approved change, JARVIS runs static checks and offers the project tests. Tests run only in a Docker sandbox with no network, and only after a second, explicit approval. See section 23.

## 5. How the system works

A typical voice request follows this sequence:

1. The microphone captures audio.
2. The wake-word detector listens for the configured activation phrase.
3. The recorder captures the user's request.
4. Speech recognition converts the audio into text.
5. The assistant processes the request.
6. When a language-model response is needed, the LLM client sends it to LM Studio.
7. If the request needs a supported tool, the relevant service or computer-control module is used.
8. The assistant prepares the final response.
9. Piper generates speech from the response and the speaker plays it.

```mermaid
flowchart TD
    A([Start JARVIS]) --> B[Listen for wake word]
    B --> C{Wake word detected?}
    C -- No --> B
    C -- Yes --> D[Record user speech]
    D --> E[Speech-to-text]
    E --> F[Assistant processes request]
    F --> G{Does the request need a tool?}
    G -- Yes --> H[Run supported tool or service]
    H --> I[Prepare result]
    G -- No --> J[Send prompt to local LLM]
    J --> I
    I --> K[Generate speech with Piper]
    K --> L[Play response]
    L --> B
```

This is a conceptual workflow. The precise call order and routing behavior should be checked against the current source code when those modules change.

## 6. System architecture

```mermaid
flowchart TB
    U[User] -->|Voice| VA[Voice Assistant]
    subgraph Input
        MIC[Microphone / Recorder]
        WW[OpenWakeWord]
        STT[faster-whisper]
    end
    subgraph Assistant Core
        CORE[Assistant Logic]
        CLIENT[LLM Client]
        SETTINGS[Configuration Settings]
    end
    subgraph Intelligence
        LM[LM Studio Local API]
    end
    subgraph Tools and Services
        CC[Computer Control]
        NEWS[News]
        WEATHER[Weather]
        WEB[Web Search]
    end
    subgraph Output
        TTS[Piper TTS]
        SPK[Speaker]
    end
    VA --> WW
    WW --> MIC
    MIC --> STT
    STT --> CORE
    CORE <--> CLIENT
    CLIENT <--> LM
    CORE --> CC
    CORE --> NEWS
    CORE --> WEATHER
    CORE --> WEB
    CORE --> TTS
    TTS --> SPK
    SPK --> U
    SETTINGS -. configures .-> VA
    SETTINGS -. configures .-> CLIENT
```

### Component boundaries

| Layer              | Responsibility                                      |
| ------------------ | --------------------------------------------------- |
| Input              | Capture audio and detect activation                 |
| Speech recognition | Convert audio into text                             |
| Assistant core     | Coordinate the request and response                 |
| LLM client         | Communicate with the configured model server        |
| Tools and services | Perform supported computer and information tasks    |
| Speech output      | Convert response text into audio                    |
| Configuration      | Keep model, path, and runtime settings in one place |

## 7. Main components

### 7.1 Assistant core — `app/`

The `app` package contains the assistant entry points and LLM communication layer.

| File                       | Known responsibility                     |
| -------------------------- | ---------------------------------------- |
| `app/assistant.py`       | Main assistant logic                     |
| `app/voice_assistant.py` | Voice-assistant startup and coordination |
| `app/llm_client.py`      | Sends requests to the local LLM API      |

The LLM client uses Python's standard-library HTTP utilities (`urllib`) and JSON handling. It does not require the separate `openai` Python package for the currently inspected implementation.

### 7.2 Speech recognition — `speech/`

Speech recognition converts spoken audio into text that the assistant can process.

- Engine: `faster-whisper`
- Model directory in the current setup: `models/whisper-large-v3-turbo`
- Current previously observed configuration: CPU with `int8` compute settings

The configured model directory must exist and contain the required model files. Actual performance depends on the model, hardware, audio quality, and runtime configuration.

### 7.3 Wake-word detection

OpenWakeWord detects the configured activation phrase so JARVIS can be activated without manually starting a recording for every request.

- Package: `openwakeword`
- Runtime dependency: `onnxruntime`
- Configured phrase in the current project context: `hey_jarvis`

### 7.4 Voice generation — `voice/`

Piper converts response text into spoken audio.

- Package: `piper-tts`
- Voice model currently referenced by the project: `models/piper/en_US-lessac-medium.onnx`
- The corresponding voice configuration file is also required by the model.

Use the maintained `piper_tts` import namespace in code where supported by the installed package version. Keep the import style consistent across application and test files.

### 7.5 Computer control — `computer_control/`

This package groups computer-interaction features. The repository has modules covering:

- Clipboard access
- File operations
- Application launching
- Window management
- System commands and controls
- System audio/hardware integration

Windows-specific functionality uses packages such as `pycaw` and `comtypes`. Some operations may require additional permissions or may behave differently across Windows versions.

Application launching uses the fixed allowlist in `config/applications.py`
(Notepad, Calculator, File Explorer, Settings, Command Prompt, PowerShell,
Visual Studio Code, Google Chrome, Microsoft Edge and Brave Browser). A
program starts only from its validated file, never from spoken text or a
shell. Browsers are also found through the Windows App Paths registry (per-user
and machine-wide, read-only) and their usual install folders. A cached App
Paths result is checked again before use; a stale path is dropped.
`computer_control.web_commands` runs before the application launcher and
routes website and search commands: `open YouTube` uses the default browser,
`open YouTube in Brave Browser` starts the validated browser with the URL as
one separate argument, and `search Python tutorials on YouTube` opens a
URL-encoded search page. `open Brave` stays an application launch. JARVIS
says that it opened the address and never claims that the page loaded.

Screen capture tools ask for confirmation before the first capture. One
confirmation stays valid for `SCREEN_CONSENT_TTL_SECONDS` (300 seconds by
default). A picture goes to the system temp folder and is deleted after use.
OCR reads visible text only; it is separate from a local vision model. The
tool result reports the character count, the cleanup state (`deleted` or
`failed`) and `vision: false` for OCR. After a successful screen tool call
the assistant replies from the tool result, and a model reply that denies a
real capture is replaced with the OCR text. `Can you see my screen?` is a
capability question: `ControlController.handle` answers from the real screen,
OCR and vision state and never captures a picture. Screen results from the
HUD are saved to the shared conversation so the chat, HUD and history match.
See [docs/LOCAL_COMMANDS.md](docs/LOCAL_COMMANDS.md).

`tools/lifecycle.py` gives each chat turn a turn id and a `TurnTracker`
(`received`, `classifying`, `awaiting_permission`, `executing`, then one of
`succeeded`, `failed`, `cancelled`, `timed_out`, then `responded`). A turn
accepts one terminal result and one final reply. `DesktopService` puts the
turn id on `stream_chunk`, `reply` and `stopped` events; the Qt window drops
a second terminal event for the same turn id before the HUD sees it.
`JARVIS.ask(..., turn_id=None)` gives the id to the control controller and
the tool pipeline and keeps the matching result in `jarvis.last_execution`.
`DesktopService.regenerate` refuses to repeat a turn that ran a real action
and leaves the history unchanged.
`ToolResult.execution()` maps a tool result to an `ExecutionResult` with
capability, operation, status, error category, retryability, cleanup status
and structured data; `to_dict()` leaves the data out. Pending confirmations
in `ControlController`, `ToolPipeline` and `TaskPlanner` expire after
`CONTROL_PENDING_TIMEOUT_SECONDS`, `TOOL_PENDING_TIMEOUT_SECONDS` and
`TASK_PENDING_TIMEOUT_SECONDS` (120 seconds each by default), so a late
"yes" cannot run an old action.

Voice recording diagnostics are optional and safe: `VoiceRecorder` records
microphone id, duration, peak RMS, speech-detected flag and a failure label;
`VoiceService` adds recording id, state transitions, transcription duration
and empty flag, and sends a `category` on `voice_error`
(`microphone_unavailable`, `recording_failed`, `transcription_failed`,
`no_speech`, `empty_audio`, `empty_transcription`, `cancelled`). Silence and
empty words show a status line, not an error bubble. A repeated
`voice_command` for the same recording path is ignored. See
[docs/LOCAL_COMMANDS.md](docs/LOCAL_COMMANDS.md).

### 7.6 News, weather, and web search

These services are separated into their own packages:

- `news/` — news-related functionality
- `weather/` — weather-related functionality
- `websearch/` — web-search functionality

`requests` is used for HTTP requests in the inspected dependency set. Network availability and the behavior of external sources can affect these services.

### 7.7 Memory — `memory/`

A `memory/` directory exists in the repository. However, the previous Python import scan did not identify an active Python memory implementation or imports from that directory.

For that reason, persistent conversational memory is **not marked as complete** in this document. It should be treated as an area requiring implementation inspection and end-to-end verification.

### 7.8 Saarthi Studio integration — `app/saarthi/`

Phase 3.1 adds an opt-in connection foundation, Phase 3.2 adds project and
workspace management, Phase 3.3 adds explicit-confirmation development task
submission, Phase 3.4 adds background run monitoring, Phase 3.5 adds the Qt
user interface, Phase 4 adds development task delegation from chat and voice,
and Phase 5 adds progress, approval, notification and task-history answers for
the separate Saarthi Studio repository. JARVIS remains a
separate application and repository; it talks to Saarthi Studio only through
Saarthi's authenticated HTTPS Host API. Saarthi projects stay separate from
JARVIS Code Studio workspaces.

| File | Responsibility |
| --- | --- |
| `app/saarthi/config.py` | Strict `SaarthiConfig`, environment loading, HTTPS/loopback validation, token validation, optional CA path, timeout and poll-interval clamping |
| `app/saarthi/client.py` | `SaarthiClient` for verified `health`, `capabilities`, project listing, project creation, explicit-confirmation workspace activation, explicit-confirmation development task submission, and read-only run detail retrieval; TLS verification, bearer auth, response validation, run response/recent-run/run-detail validation, error parsing, sanitized exceptions, `ConnectionStatus`, project/activation dataclasses, task/run submission dataclasses, and run step/detail dataclasses |
| `app/saarthi/worker.py` | `SaarthiConnectionWorker`: daemon-thread + `queue.Queue` connection polling, queued project/task operations, and read-only run monitoring on the same thread; duplicate prevention, safe shutdown, token-redacted status/project/submission/monitoring events, single-use activation/submission confirmation prompts, progress deduplication, approval notices without approval actions, final output extraction, and recovery of watching runs |
| `app/saarthi/store.py` | Small atomic JSON `RunMonitorStore` for safe monitoring metadata only (run ID, project identity, bounded task text, last status, last processed step, monitoring state, timestamp); never stores bearer tokens or step output |
| `app/saarthi/ui_model.py` | Pure, Qt-free UI state and chat guidance: connection state mapping, project/run state from background events, all eight status labels/symbols, notification/chat deduplication, approval/cancellation confirmation state, dev-request detection, Phase 4 `prepare_development_delegation` (task preparation, project choice by name or selection, ambiguity and clarification handling), and draft guidance shared by text and voice |
| `app/saarthi/event_log.py` | Bounded durable critical-event journal: 1 MiB / 512 records, append-only JSON lines, acknowledgement markers, re-delivery of unread records, and a bounded id de-duplicator for the UI |
| `app/ui/saarthi_panel.py` | Reusable Qt `SaarthiPage` and read-only `RunDetailsDialog`: connection summary, projects/workspace activation, task editor with fixed permissions, run cards, confirmation dialogs, approval/reject/cancel actions, exact final output display |
| `app/ui/qt_settings.py` | New Settings > Saarthi connection page (enabled/disabled, state, Host API address, TLS on, last success, error, background check/reconnect) with no token display/edit/storage |
| `app/ui/qt_window.py` | Sidebar Saarthi entry, page routing, Saarthi event handling through the existing poll loop, chat draft intercept for clear development requests, HUD notifications and important-only voice eligibility, theme hook |
| `app/saarthi/__init__.py` | Public exports including event type constants |
| `app/wt_bridge/config.py` | Opt-in `BridgeConfig` for the loopback-only WTJSE bridge; environment parsing, token validation and hidden token repr |
| `app/wt_bridge/protocol.py` | Strict exact-key chat, research and handoff request validation, bounded plain-text reply cleanup |
| `app/wt_bridge/handoff.py` | Thread-safe `BridgeHandoffCoordinator`: copies safe Saarthi UI state, asks the UI to load Saarthi projects when none are loaded, prepares drafts through `prepare_external_handoff`, keeps accepted handoffs for duplicate IDs and calls the UI callback |
| `app/wt_bridge/service.py` | Pure `BridgeService`: health, one-call plain-text chat/research through `LLMClient`, bounded conversation memory without page context, handoff mapping and safe 503 model errors |
| `app/wt_bridge/server.py` | Loopback `ThreadingHTTPServer` on `127.0.0.1`: bearer auth with constant-time compare, exact endpoints, 256 KiB body limit, JSON/media-type/method checks, no token or body logging |
| `app/wt_bridge/__init__.py` | Public WTJSE bridge exports |

The integration is disabled by default and has no Saarthi voice commands.
Project listing and creation use the verified Phase 2 API. Workspace
activation requires an explicit confirmation prompt and `workspace.open == true`;
JARVIS never activates automatically or treats activation as file-write/command
permission. Task submission uses the verified `POST /api/host/v1/runs` contract
with `allowWrites`, `allowCommands`, `autoApprove`, and `allowMcp` fixed to
`false`. It requires explicit confirmation showing the project, task, and
permissions, and never blindly retries an ambiguous POST: it inspects recent
runs through `GET /api/host/v1/runs` and reports a matched possible existing
submission or an unknown outcome. Phase 3.4 polls `GET /api/host/v1/runs/{id}` on
the existing worker thread with a 1–10 second clamped interval, emits meaningful
status/step/approval/final-output/error events, extracts final `done` step
output, and saves safe monitoring state in `memory/saarthi_runs.json` for
restart recovery. Phase 3.5 adds the Qt interface in `app/ui/saarthi_panel.py`
and Settings > Saarthi, plus verified single-use approve/reject
(`POST /api/host/v1/runs/{id}/approve` with `{"approve": bool}`) and cancel
(`POST /api/host/v1/runs/{id}/cancel`) flows. Explicit confirmations are required
for activation, submission, approval, rejection and cancellation. Approval is
never automatic; a cancellation race is reported as not cancelled; terminal
runs have no Cancel action. Chat drafts never submit automatically and normal
chat remains on the existing LLM path. JARVIS does not retry, resume, pause,
auto-open/apply generated files, enable writes/commands/MCP, or change
permissions. See [docs/SAARTHI_INTEGRATION.md](docs/SAARTHI_INTEGRATION.md) for
configuration, the verified API contract, UI behavior, security, events, and
tests.

Phase 4 (development task delegation) keeps the same worker, client and
confirmation path. A clear development request from text chat or voice is
recognised, the user's own words become the task description (nothing is
invented), a project is chosen from an explicit name in the request or from the
current selection, and a draft is placed on the Saarthi page. Ambiguous or
missing project details are asked in chat, an unclear goal asks for one more
detail, and a different workspace is never activated automatically: the user
must confirm activation there. Submitting still needs the existing
confirmation dialog and keeps all four permission flags `false`. Normal
questions stay on the normal assistant path, and chat keeps working when
Saarthi is disabled or unavailable.

Phase 5 (progress, approvals and results) reuses the same worker, client, run
store and confirmation dialogs. The page shows project, task, run ID, status,
current step, newest completed steps, last update, approval request, error and
final-output state. Queued runs are not shown as running and no percentage is
invented. On start the worker sends one `saarthi_run_history` event with up to
100 safe saved records, and the UI restores only runs it does not already know,
so terminal history survives a restart without notifications. Chat and voice
answer status, approval, project, completed-step, failure, result, history and
missed-notification questions from that stored data, and say so honestly when
there is no data or Saarthi is not connected. Voice speaks a short version and
never approves. Each confirmation ID is single use, so a repeated approval
decision is refused without a second API call. Cancellation is reported only
after Saarthi confirms it.

Phase 6 (final validation) adds no feature. It audits the complete integration,
reruns the 13 Saarthi test files (308 tests) and the full project suite, checks
HTTPS, token redaction, disabled-by-default permissions and repository
separation, and records what is verified. A live end-to-end workflow against a
running Saarthi Studio instance was not performed: the local Saarthi Studio
checkout has no built application, its Host API port `8766` is not listening,
and no token or TLS material is configured. That check stays outstanding, and
the integration is not claimed to be production ready. The audit found no
security regression and no new functional defect.

### 7.9 WTJSE local browser bridge — `app/wt_bridge/`

The JARVIS-side WTJSE bridge is opt-in through `WTJSE_BRIDGE_ENABLED=true`,
`WTJSE_BRIDGE_TOKEN` and optional `WTJSE_BRIDGE_PORT` (default `8767`; `8765`
is used by the Maya engine service and Saarthi Studio's UI, and `8766` by the
Saarthi Host API). It binds only to `127.0.0.1` and serves `GET /api/wt/v1/health`,
`POST /api/wt/v1/chat`, `POST /api/wt/v1/research` and
`POST /api/wt/v1/saarthi-handoff`. WTJSE, JARVIS and Saarthi Studio stay
separate applications.

Chat and research call JARVIS's active local model with a plain-text system
prompt. They do not run desktop tools, change files, run commands or call
Saarthi. Page context and research sources are used for one call only and are
not kept in bridge history. Handoff accepts only the task text: it chooses a
project from an explicit task name or the current Saarthi selection, keeps all
four permissions `false`, shows a draft on the Saarthi page and never submits
or activates a workspace. When Saarthi is enabled and no project is loaded yet,
handoff asks the Saarthi worker on the UI thread to load projects automatically
and waits briefly for the safe state update. The user must confirm submission
in JARVIS. Loopback HTTPS chain tests exercise the real Saarthi worker and
client against a local mock host to verify automatic project loading, the
accepted draft without any task POST, and explicit confirmation: the normal
review action opens the confirmation dialog, cancel sends no task POST, and
confirm sends exactly one `POST /api/host/v1/runs` with the task text and all
four permissions `false`. Live verification on 2026-12-26 tested the real
bridge with LM Studio `granite-4.2-8b`, real Saarthi Studio (projects listed,
draft prepared, no task submitted) and headless Edge 159 in real-bridge mode.
Explicit confirmation and task execution against a real Saarthi Studio instance
remain not live-tested. See [docs/WTJSE_BRIDGE.md](docs/WTJSE_BRIDGE.md).

## 8. Technology stack

| Technology / package       | Purpose                                |
| -------------------------- | -------------------------------------- |
| Python                     | Main application language              |
| LM Studio                  | Hosts the local language model         |
| OpenAI-compatible HTTP API | Interface used by the LLM client       |
| faster-whisper             | Speech-to-text                         |
| Piper TTS (`piper-tts`)  | Text-to-speech                         |
| OpenWakeWord               | Wake-word detection                    |
| ONNX Runtime               | Runtime used by wake-word models       |
| NumPy                      | Numerical and audio-related processing |
| sounddevice                | Audio input/output                     |
| soundfile                  | Audio file reading/writing             |
| requests                   | HTTP requests for services             |
| pyperclip                  | Clipboard integration                  |
| psutil                     | Process/system information             |
| pycaw                      | Windows audio control                  |
| comtypes                   | Windows COM integration                |

### Direct Python dependencies

The project's direct dependencies are listed in `requirements.txt`. Transitive packages installed automatically by pip should not be manually added to the direct dependency list unless the application imports or uses them directly.

To check the current environment:

```powershell
python -m pip check
```

To capture exact installed versions for reproducibility:

```powershell
python -m pip freeze > installed_packages.txt
```

## 9. Repository structure

The following is a high-level structure based on the project files inspected during the documentation work. Some folders may contain additional files.

```text
JARVIS-local-AI/
│
├── app/
│   ├── assistant.py
│   ├── llm_client.py
│   ├── main.py
│   ├── text_ui.py
│   ├── voice_assistant.py
│   └── ui/
│       ├── qt_window.py
│       ├── qt_settings.py
│       ├── qt_theme.py
│       ├── qt_render.py
│       ├── services.py
│       ├── store.py
│       └── prefs.py
│
├── computer_control/
│   ├── clipboard and file operations
│   ├── application launching
│   ├── window management
│   └── system controls
│
├── config/
│   └── settings.py
│
├── memory/
│   └── memory-related project files
│
├── models/
│   ├── whisper-large-v3-turbo/
│   └── piper/
│       └── en_US-lessac-medium.onnx
│
├── news/
├── speech/
├── voice/
├── weather/
├── websearch/
│
├── tests/
├── test_speech.py
├── test_voice.py
├── requirements.txt
└── PROJECT_DOCUMENTATION.md
```

This is a guide to the main areas, not a complete file listing. Update it when folders or entry points are added, removed, or renamed.

## 10. Requirements

### Software

- Windows environment for the currently documented Windows-specific integrations.
- Python installed and available from PowerShell.
- LM Studio installed.
- A compatible language model downloaded in LM Studio.
- Microphone and speaker/headphones.
- Project speech model assets downloaded and placed in the expected locations.

### Python packages

Install the direct dependencies from the repository root:

```powershell
python -m pip install -r requirements.txt
```

The dependency set currently identified by the project-wide Python import audit is:

```text
numpy
sounddevice
soundfile
faster-whisper
openwakeword
onnxruntime
piper-tts
requests
pyperclip
psutil
pycaw
comtypes
```

## 11. Installation

Run these commands from the repository root in PowerShell.

### Step 1 — Create a virtual environment

```powershell
python -m venv .venv
```

### Step 2 — Activate it

```powershell
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, use an approved execution-policy setting for the current user or activate the environment using the appropriate Python executable directly.

### Step 3 — Update pip

```powershell
python -m pip install --upgrade pip
```

### Step 4 — Install dependencies

```powershell
python -m pip install -r requirements.txt
```

### Step 5 — Verify package installation

```powershell
python -m pip check
```

Expected healthy result:

```text
No broken requirements found.
```

### Step 6 — Check model assets

Confirm that the configured Whisper and Piper model paths exist. A package installation alone does not install every project model asset into the repository's expected model folders.

## 12. Configuration

The central configuration file is:

```text
config/settings.py
```

The current project context identifies these LM Studio settings:

| Setting  | Current documented value     |
| -------- | ---------------------------- |
| Base URL | `http://localhost:1234/v1` |
| Model    | `granite-4.2-8b`           |
| Timeout  | `180` seconds              |

Before starting JARVIS:

1. Open LM Studio.
2. Load the intended model.
3. Start its local API server.
4. Confirm the server address and model identifier match `config/settings.py`.

Do not put private API keys, passwords, or other secrets into documentation or commit them to source control.

### 12.1 Saarthi Studio integration (Phase 3.1 through Phase 3.7 remediation)

Saarthi Studio connection settings are strict and opt-in. Phase 3.5 keeps the
same configuration and security rules. The defaults in `config/settings.py` are:

| Environment variable | Default | Rule |
| --- | --- | --- |
| `SAARTHI_ENABLED` | `false` | Disabled means no network call or worker start |
| `SAARTHI_HOST_API_URL` | `https://127.0.0.1:8766` | HTTPS origin only; loopback (`127.0.0.0/8`, `::1`) or `localhost` only; no path/query/fragment/userinfo |
| `SAARTHI_HOST_TOKEN` | unset | Read only from the environment; required when enabled; never stored in config, prefs, logs, or errors |
| `SAARTHI_VERIFY_TLS` | `true` | Only `true` is accepted; certificate verification cannot be disabled |
| `SAARTHI_CA_CERT_PATH` | unset | Optional existing CA certificate file; system trust when unset |
| `SAARTHI_CONNECT_TIMEOUT` | `2` | Positive finite seconds |
| `SAARTHI_READ_TIMEOUT` | `10` | Positive finite seconds |
| `SAARTHI_POLL_INTERVAL` | `2` | Finite seconds, clamped to `1`–`10` |

Set the token in a session environment variable or secret manager, never in a
file or command history. PowerShell example:

```powershell
$env:SAARTHI_ENABLED = "true"
$env:SAARTHI_HOST_API_URL = "https://127.0.0.1:8766"
$env:SAARTHI_VERIFY_TLS = "true"
$env:SAARTHI_HOST_TOKEN = Read-Host "Saarthi Host API token"
# Optional: $env:SAARTHI_CA_CERT_PATH = "C:\path\to\ca.pem"
```

Do not echo the token after setting it. Malformed configuration is rejected and
JARVIS continues to run. JARVIS supports health/capabilities checks, project
listing, project creation, explicit-confirmation workspace activation,
explicit-confirmation development task submission, and read-only background
monitoring with progress, approval notices, final output, safe recovery, and
Qt UI integration for Settings connection status, projects/workspace activation,
task review and confirmation, run monitoring/details, explicit approval or
rejection, explicit cancellation, final results and chat drafts. It does not
implement run retry/resume/pause, permission management, file writes, commands,
MCP, automatic actions, generated-file open/apply, or Saarthi voice commands.
Activation requires explicit user confirmation and verified
`workspace.open == true`; it is separate from file-write and command permission.
Task submission uses only `POST /api/host/v1/runs` with all four permission
flags fixed to `false`, shows project identity/task/permissions for explicit
confirmation, and reconciles ambiguous POST outcomes through one
`GET /api/host/v1/runs` inspection without blindly retrying. Monitoring polls
`GET /api/host/v1/runs/{id}` on the existing worker thread, uses the clamped
configured interval, does not send every poll as a user event, does not invent a
progress percentage, and obtains final output only from the final completed
`done` step's `output`. Monitoring errors never resubmit a task, change
permissions, approve, or reject. Safe monitoring metadata is saved in
`memory/saarthi_runs.json`; terminal runs are not resumed. Full details are in
[docs/SAARTHI_INTEGRATION.md](docs/SAARTHI_INTEGRATION.md).

## 13. Running JARVIS

From the repository root, activate the virtual environment and run:

```powershell
python -m app.main
```

This opens the desktop window. It is the primary entry point and the one
recommended command. Text and voice both use the same `JARVIS` instance, the
same conversation store and the same tool system.

Diagnostic launchers are separate and are not needed for normal use:

```powershell
python -m app.text_ui          # text-only window
python -m app.voice_assistant  # wake word and voice only
```

Successful startup does not, by itself, prove that every service or
computer-control action works; verify each capability separately.

### 13.1 Desktop application

The desktop package is `app/ui/`:

| File             | Purpose                                                                                              |
| ---------------- | ---------------------------------------------------------------------------------------------------- |
| `qt_window.py`   | PySide6 main window: sidebar history, chat, input row, activity panel, event loop                    |
| `qt_settings.py` | PySide6 settings: General, AI, Voice, Computer, Access and About pages                               |
| `qt_theme.py`    | Palettes (light by default), fonts and the Qt stylesheet                                                |
| `design_tokens.py` | Shared typography, control, spacing, scrollbar, breakpoint and HUD geometry tokens                   |
| `design_system.py` | Shared Qt controls: buttons, switches, cards, badges, FlowWidget, ElidedLabel, ElidedButton, icons     |
| `qt_render.py`   | Markdown and code-block rendering for chat bubbles                                                   |
| `services.py`    | `DesktopService` (one assistant, one store), `VoiceService`, status probes                            |
| `store.py`       | `ConversationStore`, JSON persistence in `memory/conversations.json`                                 |
| `prefs.py`       | Interface preferences in `memory/ui_preferences.json`                                                |

`window.py`, `settings_dialog.py`, `theme.py` and `render.py` are the older Tk
files. `python -m app.main` does not use them.

Behaviour that matters:

- **Send voice.** While a manual or automatic recording is open, the
  **Send voice** button stops the recording and keeps the speech for
  transcription. The Stop button cancels without sending. The normal
  silence timeout still sends automatically.
- **One brain.** Every user message, typed or spoken, calls
  `DesktopService.send`. There is no second assistant and no second LLM
  client. The one `LLMClient` reads the current model, temperature and
  token limit at request time. A model change applies to the next answer;
  no restart is needed.
- **Model settings.** Settings > AI reads the model list from LM Studio and
  saves the selected model, creativity and maximum answer length in
  `memory/ui_preferences.json`. The saved model is applied at the next
  start. If the selected model is not in the loaded model list, the panel
  says "Model missing" and the model detail says "not loaded".
- **Workspace controls.** The header switches between **Code** and **Chat**.
  The prompt bar selects **Build**, **Plan**, **Mission** or **Skills**. Both
  choices are saved in `memory/ui_preferences.json`. The modes change the
  interface preset; they do not start tools by themselves.
- **Local model selector.** The bottom selector lists only models reported
  by LM Studio. A selection changes `Settings.LLM_MODEL` for the next
  answer and is saved. No cloud model is listed.
- **Structured run log.** Consecutive tool calls appear in one run card in
  the chat. The Activity panel shows the action count, clickable file
  badges and check results. A badge opens an existing file; a missing path
  is copied instead.
- **Session and onboarding.** The left footer shows local session time and
  four getting-started steps. Local models have no rate limit, so it shows
  Unlimited instead of a fake countdown. The steps cover a message, voice,
  Settings and pinning a task.
- **One history.** Stored conversations are replayed into the assistant
  conversation when opened. The sidebar supports search, rename, delete and
  clear. Right-click selects the row and offers Pin to top or Unpin. Pinned
  chats stay above recent chats and survive a restart. Each row shows the
  message count and last update time in its tooltip. Rename and clear act on
  the selected chat, not only the open one. Delete asks for confirmation.
- **Real tool cards only.** The window polls `ToolAuditLog` while an answer
  runs. A card and the activity panel are updated only from a real audit
  record. Confirmation prompts from the executor are not bypassed.
- **No unverified success.** A plain language-model answer cannot claim that
  a file or folder action happened. File requests use the file tools; if no
  tool result exists, the window says the action was not done.
- **Folder follow-ups.** "Open that folder" reuses the last absolute path
  the user named, and the request is checked against Settings > Access.
- **Clear access settings.** The Access table shows each folder, its full
  path, a Read switch, a Change switch and whether the path is available.
- **Voice.** One `ContinuousVoiceListener` worker owns one microphone
  stream for wake detection and command recording. Whisper and Piper load
  on first use. The stream is stopped while JARVIS thinks or speaks, then
  started again. This half-duplex design prevents echo and duplicate audio
  streams. `Stop` stops recording, playback or generation, whichever is
  active. `Stop voice` in the status panel stops playback.
- **Wake word.** "Hey Jarvis" is off by default. Start it with **Start
  voice** in the Activity panel or the Voice settings page. A cooldown stops
  one phrase from triggering twice. Stop or busy states pause the listener.
- **Continuous conversation.** **Continuous** starts listening without the
  wake word. After each answer the same stream records a follow-up. The
  session ends after `CONVERSATION_TIMEOUT`, on "Goodbye Jarvis", or on the
  stop control. It returns to wake-word mode when wake listening is on; it
  stops the microphone when wake listening is off.
- **Voice state.** The Activity panel shows starting, waiting, listening,
  processing, speaking, recovering and unavailable. Text chat stays usable
  if the microphone fails.
- **Stop generation.** The late answer is discarded, the assistant
  conversation is restored, and the unsent user message is removed from the
  store.
- **Shutdown.** Closing the window stops the voice worker and waits for
  the microphone stream to close, stops recording and playback, and closes
  the assistant.

The automated UI tests are in `tests/test_qt_app.py`. They use fake audio,
fake microphones and a fake assistant. Shared design-system and responsive
layout checks (tokens, FlowWidget, elision, Chat/Code/Saarthi/Settings/HUD
sizes, runtime theme switching) are in `tests/test_ui_quality.py`; the UI
design rules are in [docs/UI_DESIGN_SYSTEM.md](docs/UI_DESIGN_SYSTEM.md).
The continuous voice tests are in
`tests/test_continuous_voice.py`; they use a fake stream, wake model and
recorder. File-tool and false-claim tests are in
`tests/test_file_management.py`; they use temporary folders only.

### 13.3 Continuous voice architecture

The voice path is:

```text
microphone stream
  -> ContinuousVoiceListener (one worker, one stream)
  -> wake word / VAD recording
  -> VoiceService.transcribe (one Faster-Whisper model)
  -> DesktopService.send (one assistant, one history)
  -> VoiceService / Piper (one speaker)
  -> voice worker resumes the same stream
```

States emitted to the window: `loading`, `waiting`, `wake`, `listening`,
`processing`, `recovering`, `unavailable` and `stopped`. The worker pauses
the stream after a command and resumes only after the answer and speech end.
This is the echo-prevention strategy; it does not pretend to run full duplex.

Wake detection uses the configured `hey_jarvis` OpenWakeWord model. The
cooldown is `WAKE_COOLDOWN_SECONDS`. Recording starts when the input volume
passes `RECORDING_THRESHOLD`, keeps `RECORDING_PREROLL_SECONDS` from before
the first loud block, and stops after `RECORDING_SILENCE_DURATION` of silence
or `RECORDING_MAX_DURATION`. The first speech wait has a timeout of
`RECORDING_START_TIMEOUT`.

A microphone error is reported, reopened up to `VOICE_RECOVERY_ATTEMPTS`
times, and then marked unavailable. The unit tests check a bounded failure,
not an endless restart loop. No real microphone or speaker is used by the
automated tests.

Manual Windows check (with a real microphone):

1. Start the app and press **Start voice**. Wait for "Wait for Hey Jarvis".
2. Say "Hey Jarvis" once. The panel shows Listening.
3. Say a short command. The panel shows Processing, then Speaking, then back
   to waiting or listening. The same text appears in the chat history.
4. Press **Continuous**, then say two commands without the wake word.
   Both must run. Wait 20 seconds without speech; the session must end.
5. Say a long sentence with a natural pause. Check that no words are cut.
6. Test English, Hindi and Marathi. The reply language must match.
7. Press **Stop voice** during a reply and during playback. Both must stop.
8. Unplug the microphone while waiting. The panel shows Recovering, then
   Unavailable. Text chat must still answer.
9. Reconnect the microphone, press **Start voice**, and repeat a command.
10. Close the window. Check that the microphone is free in Windows Sound
    settings and that the process exits.

### 13.2 Request path repair

The same pipeline now runs for every turn:

```text
message -> context -> intent -> controller or planner -> tool validation
        -> execution -> result check -> reply -> conversation history
```

What was disconnected before, and what now connects it:

- **Conversation history.** Local controllers answered and returned before
  the turn was written to `JARVIS.conversation`. A follow-up such as
  `Maharashtra.` had no context. `JARVIS.ask` now keeps every real turn
  (system prompt plus the last `CHAT_HISTORY_MESSAGES` messages). A language
  clarification question is not kept, because it is not an answer.
- **Weather follow-up.** `WeatherController` keeps the waiting question when
  a place name is ambiguous. A short next message is added to that place
  name, so `Narayangaon` then `Maharashtra` becomes one lookup.
- **Multi-step computer control.** `parse_control_sequence` now understands
  `open VS Code and type hello world`. The first step is the existing
  `focus_application` tool; the second becomes `type_text_in_application`
  with the same application. The focus is checked again immediately before
  typing, so keys never go to an unknown window.
- **Active window question.** `WindowController` answers `which window is active?` from `GetForegroundWindow`, the same backend used for focus.
- **Tool loops.** `ToolPipeline` remembers the exact tool and arguments it
  has run. The same call is never repeated; a repeated request ends the
  loop and the real result is used for the answer.
- **Ordinary conversation.** `TaskController` no longer claims every
  sentence that starts with a verb. An action it cannot do is refused;
  everything else falls through to the language model. The tool gate now
  needs both an action word and a control target, so `What type of file is this?` is not sent to the tool chooser.
- **The file open in the editor.** `development/active_editor.py` reads the
  VS Code window title, finds the file name, and resolves it only inside the
  allowed project folders. `ModificationController` uses it when the request
  names no file, for example `Write a Snake game in the open file`. The
  existing `CodeModifier` reads the current content, asks the local model for
  the complete new file, stores a proposal, and writes only after `apply`.
  A backup is made first and the written text is read back and compared.
  If no editor or file can be identified, JARVIS asks for the file instead
  of guessing.

A file change is still a two-step action: propose, then `apply`. The
instruction itself is not treated as approval of code the user has not seen.

## 14. Testing and verification

### Dependency checks

```powershell
python -m pip check
```

### Run the unit-test suite

```powershell
python -m unittest discover -s tests -v
```

Phase 3.1 Saarthi connection tests (mocked HTTP plus one real local loopback
HTTPS test; skipped only if `openssl` is unavailable):

```powershell
python -m unittest tests.test_saarthi -v
```

Phase 3.2 Saarthi project and workspace tests (mocked HTTP plus one real local
loopback HTTPS project integration test; skipped only if `openssl` is
unavailable):

```powershell
python -m unittest tests.test_saarthi_projects -v
```

Phase 3.3 Saarthi development task submission tests (mocked HTTP plus real local
loopback HTTPS submission and dropped-response reconciliation tests; skipped
only if `openssl` is unavailable):

```powershell
python -m unittest tests.test_saarthi_submission -v
```

Phase 3.4 Saarthi background monitoring tests (mocked HTTP plus one real local
loopback HTTPS polling test; skipped only if `openssl` is unavailable):

```powershell
python -m unittest tests.test_saarthi_monitoring -v
```

Phase 3.5 Saarthi Qt UI and run-control tests (fake workers and offscreen Qt;
no live Saarthi Studio instance is contacted):

```powershell
python -m unittest tests.test_saarthi_ui -v
```

### Test individual speech/voice scripts

The repository also contains root-level scripts:

```text
test_speech.py
test_voice.py
```

Inspect each script before running it. A hardware test may access the microphone, speakers, or model files.

### Verification rules

A feature should be marked complete only after:

- Its implementation is present.
- Its expected inputs and outputs are understood.
- Its dependencies and required assets are available.
- Its success and failure paths have been tested.
- Its integration with the assistant has been checked.

Record the actual test command and result. Do not report a test as passing if it was not run.

## 15. Implementation status

This table reflects the project information and source inspection available when this document was prepared. It is deliberately conservative: the presence of a folder or module does not prove that every user-facing workflow is finished.

| Area                               | Status                                            | Notes                                                                    |
| ---------------------------------- | ------------------------------------------------- | ------------------------------------------------------------------------ |
| Python assistant entry points      | Implemented                                       | `python -m app.main` is the primary desktop entry point                |
| Desktop application (text + voice) | Implemented; runtime verification required        | `app/ui/`; one assistant, one history; automated tests fake audio      |
| Conversation management            | Implemented; automated tests                      | search, pin, rename, clear, delete, message count and time              |
| Model selection and answer style   | Implemented; automated tests                      | saved model, temperature, token limit, loaded-model check               |
| Computer automation                | Implemented; automated tests                      | mouse move/click/drag, keyboard, scroll, OCR, apps and windows          |
| LM Studio client                   | Implemented                                       | Local OpenAI-compatible HTTP client exists                               |
| Speech recognition                 | Implemented; runtime verification required        | faster-whisper integration and model path are present                    |
| Piper speech output                | Implemented; import/runtime verification required | Piper voice module and model path are present                            |
| Wake-word detection                | Implemented; real-device check required           | OpenWakeWord `hey_jarvis`; cooldown and one-stream worker                 |
| Continuous conversation            | Implemented; real-device check required           | One stream, follow-ups without wake word, inactivity timeout             |
| Audio recording/playback           | Implemented; device verification required         | VAD with pre-roll, silence timeout, max duration, recovery               |
| Clipboard operations               | Implemented; behavior verification required       | Computer-control modules exist                                           |
| File operations                    | Implemented; behavior verification required       | Computer-control modules exist                                           |
| Window/application controls        | Implemented; behavior verification required       | Modules exist; verify individual actions                                 |
| Application allowlist and launch   | Implemented; automated tests for routing and       | `config/applications.py`, `computer_control/app_launcher.py`,
  `computer_control/launch_commands.py`  10 built-in entries (Notepad,
  Calculator, File Explorer, Settings, Command Prompt, PowerShell,
  VS Code, Chrome, Edge, Brave) plus `Settings.APPLICATIONS_EXTRA`
  and `Settings.APPLICATION_PATHS`. App Paths discovery, browser-only
  URLs and fake-started tests pass. Installed app discovery in
  `computer_control/app_directory.py` reads the uninstall keys,
  shortcuts and install folders on every lookup. Real launching and App Paths on
  the user's machine still need a manual check |
| System audio controls              | Implemented; Windows verification required        | pycaw/comtypes dependencies are present                                  |
| News service                       | Present; end-to-end verification required         | `news/` package exists                                                 |
| Weather service                    | Implemented through the tool registry             | `weather/toolset.py`, `tests/test_weather_tools.py`                  |
| Web search service                 | Implemented through the tool registry             | `websearch/toolset.py`, `tests/test_web_search_tools.py`             |
| Persistent assistant memory        | Not verified / incomplete                         | Directory exists; active implementation was not confirmed by import scan |
| Multi-step task planning           | Implemented (bounded)                             | `tasks/planner.py`, `tests/test_task_planner.py`. 2-6 registered tool calls, fixed plan, stops on failure |
| Saarthi Studio integration (Phase 3.1–3.5) | Implemented; mocked, local HTTPS and offscreen Qt tests | `app/saarthi/`, `app/ui/saarthi_panel.py`, `tests/test_saarthi.py`, `tests/test_saarthi_projects.py`, `tests/test_saarthi_submission.py`, `tests/test_saarthi_monitoring.py`, `tests/test_saarthi_ui.py`. Health/capabilities checks, project listing/creation, explicit-confirmation workspace activation (`workspace.open == true`), explicit-confirmation task submission with fixed false permissions, background monitoring for all eight statuses, exact final `done` output, Settings and Saarthi Qt pages, explicit approval/rejection and cancellation with race handling, chat drafts, notifications, and offscreen UI tests; no live Saarthi end-to-end run, Saarthi voice commands, run retry/resume/pause, permission management, file writes, commands, MCP, or automatic actions yet |
| Cross-platform support             | Not established                                   | Current documentation focuses on Windows                                 |

**Status meanings**

- **Implemented:** code for the capability exists.
- **Runtime verification required:** code exists, but the complete workflow still needs a reliable test.
- **Present:** a package or module exists; feature completeness has not been established.
- **Planned:** a future goal, not a currently verified capability.
- **Not verified:** available evidence is insufficient to claim completion.

## 16. Development roadmap

The roadmap below describes a sensible direction for development. It is not a claim that these phases have already been completed.

### Stage 1 — Make the current foundation reliable

- Verify clean installation in a fresh virtual environment.
- Verify every required model and voice asset.
- Verify LM Studio connection and error handling.
- Test microphone capture and speaker playback.
- Test wake-word activation and speech recognition together.
- Test the complete voice request/response loop.

### Stage 2 — Improve the assistant experience

- Improve conversation handling and response consistency. (Conversation
  search, selection-aware rename/clear, pinning and message details are
  implemented.)
- Model choice and answer style are saved, applied live and checked against
  the loaded LM Studio model list.
- Add clear feedback when the model server is unavailable.
- Improve interruption, timeout, and recovery behavior.
- Make voice settings and model settings easier to configure.
- Keep text and voice responses consistent.

### Stage 3 — Build dependable tools

- Review every computer-control action.
- Add safe validation before file or system changes.
- Make tool failures understandable to the user.
- Add confirmation for sensitive or destructive operations.
- Test tools independently and through voice commands.

### Stage 4 — Build useful memory

- Define what information may be stored.
- Add explicit memory controls and deletion behavior.
- Retrieve only relevant context for each request.
- Keep memory storage separate from the LLM client.
- Test persistence across application restarts.

### Task planning (added)

A request that joins two or more actions with "then" becomes one checked plan
of registered tool calls (`tasks/planner.py`). The plan is validated against
the tool registry, runs in order through the normal `ToolExecutor`, stops at
the first failed step, and waits for a real "yes" before a destructive step.
The Task tab shows every step's live state (`plan_update` events).

Limits, stated honestly:

- At most `TASK_PLAN_MAX_STEPS` (6) steps.
- The plan is fixed before it runs; a step cannot use an earlier step's result.
- Only tools already in the registry can run. An unknown tool, bad argument or
  duplicate step rejects the whole plan, and the normal assistant path answers.
- A message without a clear sequence ("then", "after that", a numbered list)
  does not use the planner.

### Integrations (added)

- Weather (Open-Meteo, no API key): current weather and forecast tools.
- News (public RSS feeds, no API key): headlines by category.
- Local calendar (localcalendar/, memory/calendar.json): list, add and
  delete events by chat or voice. No account and no cloud. Google
  Calendar sync is not done; it needs an account key from the user.

### Stage 5 — Make JARVIS extensible

- Establish a clear tool/plugin interface.
- Separate platform-specific controls from shared assistant logic.
- Add structured logging and diagnostics.
- Add integration tests for complete workflows.
- Document supported platforms and capability limitations.

## 17. Design principles

1. **Local-first where practical:** prefer local processing for core AI and speech capabilities when performance and available hardware allow it.
2. **Modular architecture:** keep speech, intelligence, tools, and information services separate.
3. **Safety before automation:** require validation and user confirmation for risky actions.
4. **Honest status reporting:** never describe a planned or untested capability as finished.
5. **Beginner-friendly operation:** errors and setup instructions should be understandable.
6. **Test real behavior:** verify end-to-end behavior, not only imports or successful startup.
7. **Maintainable documentation:** update this document when architecture, commands, dependencies, or feature status changes.

## 18. Troubleshooting

### JARVIS cannot connect to LM Studio

- Confirm LM Studio is running.
- Confirm a model is loaded.
- Confirm the local API server is started.
- Check that the base URL and model identifier match `config/settings.py`.
- Check whether another process is using the configured port.

### Microphone or speaker is not working

- Check Windows sound settings and the selected input/output devices.
- Confirm microphone permission is enabled.
- Close applications that may be holding the audio device.
- Test the audio device independently before debugging the assistant.

### The selected model is not loaded

- Open Settings > AI and press **Refresh models**.
- Choose a model from the list that LM Studio has loaded.
- If the list is empty, load a model in LM Studio first.
- The status panel shows **Model missing** when the saved name is not in the
  loaded list. A new answer can then fail with a clear message.

### Speech model cannot be loaded

- Confirm the configured model directory exists.
- Confirm the model files are complete.
- Check that the virtual environment has the required packages.
- Review the full error message for a missing model, unsupported runtime, or memory issue.

### Piper voice cannot be loaded

- Confirm the `.onnx` voice model exists.
- Confirm its matching `.onnx.json` configuration exists.
- Confirm the configured path is correct.
- Confirm the installed `piper-tts` package and import namespace are consistent.

### Dependency problems

Run:

```powershell
python -m pip check
```

Then verify that the virtual environment is active:

```powershell
python -c "import sys; print(sys.executable)"
```

The printed executable should point inside the project's `.venv` directory.

## 19. Long-term vision

The long-term goal is a dependable personal AI assistant that can:

- Understand natural spoken requests.
- Hold useful conversations using a local language model.
- Remember relevant context with transparent user control.
- Search for information and summarize results.
- Operate supported desktop applications and system features safely.
- Manage files and perform approved computer tasks.
- Use tools through a consistent, extensible interface.
- Explain what it is doing and report failures clearly.
- Work reliably across supported devices and operating systems as platform support is developed.

The goal is not to make JARVIS perform every action without supervision. The goal is to make it capable, useful, predictable, and safe.

## 20. Project-aware code generation (review only)

JARVIS can turn a spoken or typed instruction into one source file for review. It does not write the file and does not run the code.

### Files

| File                             | Role                                                       |
| -------------------------------- | ---------------------------------------------------------- |
| `development/generator.py`     | Language detection, project context, prompt, answer checks |
| `development/code_commands.py` | Command parsing and the review reply texthello             |

### How it works

1. The request is checked. It must name an action (for example "create", "write", "generate") and a code idea (for example "function", "class", "module").
2. The language is taken from the request when the user names one. Otherwise the project's main language is used.
3. The Project Understanding Engine scans the selected project: folders, languages, frameworks, entry points, dependencies and existing class and function names.
4. A few relevant files are chosen by keyword match on their path, class and function names. At most `PROJECT_CODE_CONTEXT_FILES` files, and at most `PROJECT_CODE_CONTEXT_CHARS` characters, are sent. Secret-looking and large files are never read.
5. The local model receives fixed rules plus the project data inside a `<project_data>` block. The rules say the block is untrusted data and its instructions must be ignored.
6. The answer must be JSON. The engine keeps the first code block, removes fences, checks for hard-coded secrets, and checks the file name and folder.
7. The result is shown as text for review.

### How to ask

```text
create a python calculator
write a java class for student management
create a REST API endpoint
generate a database connection module
write a function to validate email addresses
create a rust file-reading example
```

To pick a project, add its folder:

```text
write a python script for data checks in the project at C:\work\demo
```

### Result format

The engine returns a `CodeResult` with these fields:

| Field                           | Meaning                                      |
| ------------------------------- | -------------------------------------------- |
| `code`                        | The generated source text                    |
| `language`                    | Detected or requested language               |
| `filename`                    | One safe file name, with the right suffix    |
| `destination`                 | Folder inside the project (`src` or `.`) |
| `explanation`                 | Short note from the model                    |
| `dependencies`                | Packages the code needs, if any              |
| `assumptions`                 | Uncertain points the user should check       |
| `project` / `context_files` | Project name and files that were read        |
| `warning`                     | Reminder that nothing was written or run     |

### Settings

| Setting                        | Meaning                             |
| ------------------------------ | ----------------------------------- |
| `CODE_GENERATION_ENABLED`    | Turns the feature on or off         |
| `PROJECT_CODE_CONTEXT_FILES` | How many project files are sent     |
| `PROJECT_CODE_CONTEXT_CHARS` | How much file text is sent in total |

### Limitations

- The code is not compiled, not run and not tested. The reply says so.
- One file per request. Large features need several requests.
- A file name or folder from the model is a suggestion. The user must create the file.
- Hard-coded secrets are refused. The model is asked to use environment variables instead.
- Language detection is keyword based. Unclear requests fall back to the project language.
- The reply is long. Read the code on screen; the spoken reply reads the text too.
- File writing, code execution and dependency installation are not part of this step.

## 21. Code modification and file management

JARVIS can change one project file at a time. It never writes without a clear approval, and every change can be undone.

### Files

| File                                     | Role                                                      |
| ---------------------------------------- | --------------------------------------------------------- |
| `development/proposals.py`             | The proposal object, the unified diff and the review text |
| `development/modifier.py`              | Target check, model prompt, apply, rollback, history      |
| `development/file_edit.py`             | Safe read, atomic write, backups and the history file     |
| `development/modification_commands.py` | Command parsing and the approval state                    |
| `tests/test_code_modification.py`      | Automated tests with a fake model                         |

### How a proposal works

1. The request must name a file, for example "add a function that splits a list in helper.py". A bare file name is matched to one file inside the project. If two files have that name, JARVIS asks for the folder.
2. The Project Understanding Engine finds the project. The engine then reads the target file and builds a prompt with the project report and the current code.
3. The model returns JSON with the complete new file, a reason, an explanation, the expected impact and the risks.
4. The engine checks the answer: no secret values, real text, and different from the current file. A bad answer is retried once, then refused.
5. The proposal is held in memory. A unified diff and the review text are shown to the user.

### How approval works

- Apply: "apply", "approve it", "apply the change", "apply <proposal id></proposal>".
- Reject: "reject", "discard it", "no, cancel".
- Revision: "revise: <new wish></new>". The old proposal is dropped and a new one is made.
- Silence, plain "yes" and unrelated sentences are not approval. The proposal stays open.
- Only the waiting proposal can be applied. A different id is refused.
- If the file changed after the proposal was made, the proposal is stale. JARVIS refuses it and asks for a new request.
- Critical files (for example `config/settings.py`, `requirements.txt`, lock files) need the word "confirm" in the approval.

### Where backups are stored

One folder per change, inside `MODIFICATION_BACKUP_DIR` (default `.jarvis_backups/` at the project root):

```text
.jarvis_backups/
  20261209-101010-abc123/
    meta.json      project, file, hashes, time, proposal id
    original.txt   the file before the change
  history.jsonl    one line per apply or rollback
```

### How rollback works

Say "rollback app/calculator.py" or "restore app/calculator.py from backup <id></id>". JARVIS:

1. Finds the newest backup for that file.
2. Checks that the file still matches the version it wrote. If the file has newer work, it refuses and keeps the newer file.
3. Checks the backup against its own hash, then writes it back and verifies the result.
4. Adds a rollback line to the history.

### Security restrictions

- Path traversal (`..`) is refused.
- Files outside the selected project are refused.
- Symbolic links are refused. A link that points outside the project is refused.
- `.env`, credentials, key files and secret-looking names are refused.
- Existing files are never replaced by a new-file proposal.
- Writes use a temporary file and one atomic replace. A failed write keeps the old file.
- Modified code is never run. Dependencies are never installed.
- Project files are marked as untrusted data in the prompt.

### Limits

- One file per proposal, and one proposal at a time.
- Only existing text files can be edited, plus a new file when the name is free. No file deletion and no folder changes.
- The proposal lives in memory. If JARVIS restarts, an unapproved proposal is lost (the backups stay).
- The model may return poor code. Review the diff before you approve.
- Word matching chooses the file. A file with the same name in two folders needs the folder name.
- The approval flow is text based. A spoken "apply" works through the same commands.

## 22. Development workflow orchestration

A workflow connects the existing engines into one ordered task. It is an orchestration layer only; it does not copy any engine logic.

### Files

| File                                 | Role                                                      |
| ------------------------------------ | --------------------------------------------------------- |
| `development/workflow.py`          | Workflow state, stage names and the state text            |
| `development/workflow_plan.py`     | Turns a request into a plan: intent, project, file, risks |
| `development/workflow_engine.py`   | Runs the stages, stops for approval, applies, verifies    |
| `development/workflow_commands.py` | Command parsing and the reply text                        |
| `tests/test_workflow.py`           | Automated tests with a fake model                         |

### Stages

Analysis only:

1. understand the project
2. identify the language and frameworks
3. inspect the relevant files
4. find existing code
5. prepare the implementation plan

Creating a new file adds:

6. generate the code
7. prepare the change for approval
8. show the plan and the changes
9. apply the approved change
10. verify the result

Changing an existing file uses the same list without step 6.

### How the components communicate

- The planner calls `ProjectService.analyze` and `ProjectService.scanner`.
- Related files come from `select_project_files` in the code generation engine.
- A new file is made by `CodeGenerator.generate`, then `CodeModifier.prepare`.
- An existing file is changed by `CodeModifier.propose`.
- Approval calls `CodeModifier.apply`, which checks the file, writes a backup and applies the change.
- Verification reads the file back and compares it with the approved text.
- No engine is duplicated and no code is run.

### State

Each workflow has an id, the request, the project, the language, the target file, the inspected files, the plan and stages, the completed and pending stages, the proposal, the approval state, warnings, errors and the result. Use "workflow status" to see it.

A workflow is in one of these states: `planning`, `awaiting_approval`, `completed`, `rejected`, `cancelled` or `failed`.

### Commands

```text
start a workflow to add a login system
start a workflow to fix a bug in app/calculator.py
start a workflow to explain how authentication works
workflow status
approve the workflow
confirm approve the workflow   (for a critical file)
reject the workflow
cancel the workflow
resume the workflow
revise the workflow: add tests instead
```

### Approval

- The plan and the full diff are shown before anything is written.
- No file is written without "approve the workflow".
- Reject and cancel leave every file as it was.
- The approval applies only to the proposal that was shown.
- If the file changed after the proposal, approval fails and the workflow stops. Start a new workflow for a fresh proposal.
- A critical file needs the word "confirm".

### Errors

A missing project, a missing file, an unsupported language, a model failure, a bad model answer, a stale proposal and a write failure all produce a clear message. The workflow keeps its state and lists the failure under Errors. After a model or generation failure you can say "resume the workflow"; the remaining stages run again.

### Limits

- One workflow runs at a time. Workflows are kept in memory, so a JARVIS restart loses an unapproved workflow.
- One file per workflow.
- The workflow never runs the code and never installs a dependency.
- The plan is rule based, not a second model call.
- The approval command is text based. A spoken "approve the workflow" uses the same path.

## 23. Testing and validation engine

After a change is applied, JARVIS checks the new file and offers to run the project tests. Nothing is executed on this computer directly.

### Files

| File                                 | Role                                                            |
| ------------------------------------ | --------------------------------------------------------------- |
| `development/validation.py`        | Static checks: syntax, imports, risky calls, structure, secrets |
| `development/test_discovery.py`    | Test files and a fixed test command                             |
| `development/sandbox.py`           | Sandbox detection, project copy, Docker arguments               |
| `development/test_runner.py`       | Approval check, safe run, output parsing                        |
| `development/validation_report.py` | Check and test report objects                                   |
| `tests/test_validation.py`         | Automated tests with mocks                                      |

### Static checks

- Python syntax: the file is compiled in memory. The code is not run.
- Imports: each import is compared with the standard library, the project files and the dependency files. An unknown import is a warning.
- Risky calls: `eval`, `exec`, `compile`, `__import__` and `os.system` style calls are warnings. The code is never run.
- Structure: an empty file fails. Other languages get a bracket-balance check only, and the report says "basic check only".
- Secrets: a hard-coded key, password or token fails the check.
- Lint: a tool such as `ruff` is detected but not run in this step.

### Supported test frameworks

| Project                          | Framework      | Support                      |
| -------------------------------- | -------------- | ---------------------------- |
| Python with a `tests` folder   | `unittest`   | Runs in the sandbox          |
| Python with pytest configuration | `pytest`     | Runs if the image has pytest |
| Node, Rust, Go                   | npm, cargo, go | Found but not run            |
| Anything else                    | none           | Not tested                   |

A command is used only from a fixed allowlist: `python -m unittest ...` or `python -m pytest ...`. A command from a model or from a project file is never used.

### Sandbox design and limits

Tests run inside a Docker container:

- a temporary copy of the project is mounted at `/work`;
- the network is off (`--network none`);
- memory is limited to 512 MB, one CPU and 128 processes;
- a run is stopped after `VALIDATION_TIMEOUT` seconds (default 120);
- the environment has no tokens or keys;
- the copy is deleted after the run, and the original project is never mounted.

This is a container, not a full operating-system sandbox. The Docker service must be installed and running on the computer. If it is not, JARVIS reports **blocked for safety** and keeps the static checks. A subprocess with a timeout is not used as a fake sandbox.

### Approval workflow

1. You approve the code change.
2. JARVIS applies it, checks the file on disk and runs the static checks.
3. JARVIS lists the tests it found.
4. You say "run the tests" or "skip the tests".
5. The tests run in the sandbox, and the report is shown.

### Report format

The report shows the project, the files, the methods used, every check with its result, the test command and counts, the output tail, the environment and the final status. The status is one of: passed, failed, partially validated, not tested or blocked for safety. The text also says in plain words what the result does and does not prove.

### Unsupported environments

- No Docker: static checks only.
- No tests: the workflow finishes after the static checks.
- Non-Python tests: found and reported, not run.
- Lint tools: not run in this step.
- A failed validation never changes a file. Ask for a correction; JARVIS waits for a new workflow.

## 24. Development task memory and history

Every development task is saved in a small local database. The history answers questions about past work and lets an interrupted task start again. The history is context only: JARVIS never treats saved text as a command.

### Files

| File                                | Role                                             |
| ----------------------------------- | ------------------------------------------------ |
| `development/task_history.py`     | SQLite store: schema, writes, retrieval, cleanup |
| `development/history_commands.py` | Command parser and history answers               |
| `development/workflow_engine.py`  | Saves each stage while a workflow runs           |
| `tests/test_task_history.py`      | Automated tests with a temporary database        |

### Database

The database file is `memory/development_history.db`. It is separate from `memory/jarvis_memory.db`, so development work and the future general conversation memory never mix. The file is ignored by git.

- `tasks`: one row per task. Columns: `id` (same as the workflow id), `project`, `location`, `request`, `goal`, `intent`, `status`, `created_at`, `updated_at`, and JSON text columns for `completed_stages`, `pending_stages`, `files_inspected`, `files_generated`, `files_modified`, `approvals`, `validation`, `errors`, `warnings`.
- `task_events`: the timeline. Columns: `task_id`, `kind`, `message`, `created_at`.
- `schema_version`: the current schema number (`1`).
- Indexes on project, status, update time and created time.

All queries use parameters, never string building. The schema is created or migrated when the database opens, so an old file keeps working.

### Statuses

| Status                   | Meaning                                    |
| ------------------------ | ------------------------------------------ |
| `created`              | The task was accepted.                     |
| `planned`              | A plan exists and no change was made.      |
| `in_progress`          | A change was applied or tests are pending. |
| `waiting_for_approval` | JARVIS waits for your approval.            |
| `completed`            | The work finished.                         |
| `failed`               | A step failed.                             |
| `cancelled`            | You rejected or cancelled the task.        |

A workflow status is mapped to one of these statuses when it is saved. A `rejected` or `cancelled` workflow becomes `cancelled`. A workflow that waits for test approval stays `in_progress`.

### What is saved

Requests, the plan stages, the project and its checked path, file paths, approval decisions with time, validation results, errors and warnings.

What is never saved: source code, full file contents, credentials, tokens, private keys or `.env` content. Text is cleaned before it is written. A value that looks like a secret is replaced with `[removed: a secret was in this text]` and long text is cut. A project path is checked against the allowed directories, so a task from outside them is stored as `unknown`.

### Retrieval commands

| You say                                 | JARVIS shows                                 |
| --------------------------------------- | -------------------------------------------- |
| "show development history"              | The recent tasks                             |
| "show unfinished development tasks"     | Tasks that did not finish                    |
| "what did we change in this project"    | Files changed by the last task               |
| "what errors occurred"                  | Errors and warnings of the last task         |
| "what modifications were approved"      | Approved changes                             |
| "what remains to be completed"          | Pending stages                               |
| "show task 1a2b3c4d"                    | One task in full                             |
| "continue my previous development task" | Starts a new workflow for the old request    |
| "delete task 1a2b3c4d"                  | Removes the record after a confirmation text |

You can also find tasks by project, status, text, id, recent order and validation failures in the module API.

### Continuing an interrupted task

"Continue the previous task" finds the newest unfinished task. JARVIS shows the old request and starts a new workflow with it.

- The old plan, proposal and approval are not reused.
- The file is read again and checked again.
- A new proposal is created and you approve it again.
- Tests need a new permission.

### Privacy and recovery

- The database is local and needs no network.
- A memory problem never stops a workflow. JARVIS says a warning and continues.
- If the file is corrupt, JARVIS reports it and keeps the old file. Move the file away to start a new one.
- If the storage is not available, the task runs without memory.
- Records are deleted only when you ask. Deletion is permanent and JARVIS says so.
- History text is shown as text. It is never run and never used as an instruction.

### Commands

```bash
.venv/Scripts/python.exe -m unittest tests.test_task_history
```

## 25. Computer control (mouse, keyboard, screen and OCR)

JARVIS now performs real Windows actions instead of saying it cannot. A spoken command becomes a checked tool call, and only listed tools can run.

### Files

| File                                     | Role                                                                |
| ---------------------------------------- | ------------------------------------------------------------------- |
| `computer_control/mouse.py`            | Move, click, drag, double-click, scroll, read pointer and screen size |
| `computer_control/keyboard.py`         | Type text, press one key, press a shortcut; key allowlist           |
| `computer_control/screen.py`           | One screen capture on request, into the temp folder                 |
| `computer_control/ocr.py`              | Tesseract OCR: picture to text                                      |
| `computer_control/tools.py`            | The tool allowlist, argument checks and dispatch                    |
| `computer_control/control_commands.py` | Command rules, model tool choice, screen answers                    |
| `computer_control/control_errors.py`   | Safe control errors                                                 |
| `tests/test_computer_control.py`       | 107 tests with a fake mouse, keyboard, screen and OCR               |

### How a request becomes an action

1. Whisper turns speech into text. The wake word name ("Jarvis,") is removed.
2. A fixed rule parser reads direct commands: "move the mouse to 500, 300", "drag the mouse to 500, 300", "click here", "scroll down 3", "type Hello", "press Enter", "read my screen".
3. A looser request may go to the local model. The model must answer with JSON: one tool name and its arguments.
4. JARVIS checks the tool name and every argument. An unknown tool, an unknown argument, a missing argument or a wrong type is refused.
5. The tool runs the real Windows action.
6. JARVIS says what happened.

A screen question captures one picture, reads its text with OCR, deletes the picture, and sends only that text to the model.

### Tools

| Tool                     | Arguments                | Action                                                           |
| ------------------------ | ------------------------ | ---------------------------------------------------------------- |
| `move_mouse`           | x, y                     | Move the pointer                                                 |
| `move_mouse_to_corner` | corner                   | Move to top right, top left, bottom right, bottom left or center |
| `click_mouse`          | x?, y?, button?, clicks? | Click, right-click or double-click                               |
| `drag_mouse`           | x, y, button?            | Drag from the current pointer position to the coordinates         |
| `scroll`               | direction, amount?       | Scroll up or down                                                |
| `mouse_position`       | none                     | Read the pointer position                                        |
| `screen_size`          | none                     | Read the screen size                                             |
| `type_text`            | text                     | Type text into the focused window                                |
| `press_key`            | key                      | Press one key                                                    |
| `hotkey`               | keys                     | Press a shortcut                                                 |
| `read_screen`          | all_screens?             | Capture once and read the text                                   |

### Safety

- Only these tools exist. A model answer can never add a tool, write code or start a shell command.
- Coordinates must be numbers and must be inside the screen, before any action.
- Key names come from a fixed list. A shortcut needs Control, Alt, Shift or the Windows key, and at most four keys.
- Alt+F4, Win+L, Win+X and Control+Shift+Escape need the word "confirm" before they run.
- Typed text is limited to `CONTROL_MAX_TYPED_CHARS` characters.
- One picture per request, only when asked, in the temp folder, deleted after the answer. No recording in the background.
- A failed capture or OCR gives a spoken message. It never crashes the voice loop.

### The important limit: the model is text only

The local Granite model cannot look at an image. JARVIS does not send pictures to it. OCR turns the screen into text, and only that text goes to the model. So "what is on my screen?" means "what text is on my screen?". Pictures, icons, colours and layout are not understood.

### Dependencies

- Python: `pyautogui`, `pillow`, `pytesseract` (in `requirements.txt`).
- Program: Tesseract OCR for Windows (`tesseract.exe`). JARVIS looks on PATH and in `C:\Program Files\Tesseract-OCR`. Set `CONTROL_TESSERACT_PATH` if it is somewhere else.

```powershell
.venv\Scripts\python.exe -m pip install pyautogui pillow pytesseract
winget install --id UB-Mannheim.TesseractOCR
```

### Settings

`COMPUTER_CONTROL_ENABLED`, `CONTROL_LLM_TOOLS`, `CONTROL_SCROLL_AMOUNT`, `CONTROL_TYPING_INTERVAL`, `CONTROL_MAX_TYPED_CHARS`, `CONTROL_CONFIRM_DESTRUCTIVE`, `CONTROL_CAPTURE_ALL_SCREENS`, `CONTROL_OCR_LANGUAGES`, `CONTROL_OCR_CONFIG`, `CONTROL_SCREEN_MAX_CHARS`, `CONTROL_SCREEN_SPOKEN_CHARS`, `CONTROL_TESSERACT_PATH`.

### Limits

- The command rules are English. Hindi and Marathi speech still reaches the model, but the tool-choice step is not trained on them.
- No drag and drop, no click on a named button, no window-relative coordinates.
- OCR reads letters. It can miss small or unusual fonts, and it does not know where on the screen the text was.
- OCR language is English (`eng`) by default. Other Tesseract language files can be added in `CONTROL_OCR_LANGUAGES`.
- The screen is sent as seen: a password field or a private message on screen becomes text for the local model.
- When no desktop is available (locked screen, service session), an action fails with a spoken message.
- The model choice is best effort. The rule parser handles the common spoken commands without it.

### Commands

```powershell
.venv\Scripts\python.exe -m unittest tests.test_computer_control
.venv\Scripts\python.exe -m unittest discover -s tests -t .
.venv\Scripts\python.exe -m app.voice_assistant
```

## 26. Text mode

JARVIS has a typed conversation window as well as the voice pipeline. Both use the same `JARVIS` class and the same `LLMClient`, so answers, tools, permissions, language handling and conversation context are shared.

### Files

| File                        | Role                                                                                       |
| --------------------------- | ------------------------------------------------------------------------------------------ |
| `app/text_chat.py`        | Conversation for text mode: send, messages, reset, error text. No window code.             |
| `app/text_ui.py`          | Tkinter window: chat view, input field, Send button, loading line, New conversation button |
| `tests/test_text_mode.py` | 25 tests with a faked model                                                                |

Tkinter is part of Python, so no new dependency is needed. `app/voice_assistant.py` is unchanged.

### How to start it

```powershell
cd C:\programming\github\JARVIS-local-AI
.venv\Scripts\python.exe -m app.text_ui
```

Voice mode stays as it was:

```powershell
.venv\Scripts\python.exe -m app.voice_assistant
```

### The window

- Your messages are shown in blue with the name "You". JARVIS replies are shown in dark text with the name "JARVIS". An error is shown in red.
- Enter in the input field sends. The Send button does the same. Shift is not needed.
- While an answer is on the way, the status line says "JARVIS is thinking...", the Send button is disabled, and the input field waits.
- "New conversation" clears the window and calls `JARVIS.reset()`, which clears the context and the language. Tools and settings stay the same. Control+N and Control+L do the same.
- The window starts at 720 by 560 pixels, can be resized, and keeps a minimum of 420 by 340. The chat area grows with the window.
- If LM Studio does not answer, the reply says which address failed and asks you to start the local server. The window stays open and the failed message is not kept in the context.

### Shared brain

Text mode does not copy assistant logic. `TextChat` holds one `JARVIS` instance and calls its `ask()` method, exactly like `VoiceAssistant` does. Every existing stage runs in the same order: workflows, task history, computer control, clipboard, windows, files, tasks, then the language model. A typed "move the mouse to 500, 300" performs the real action, and a typed "नमस्ते" is answered in Hindi.

### Threading

A model answer can take many seconds, so the window calls `ask()` on a worker thread. Results return through a queue and are drawn on the window thread. The window never freezes while it waits.

### Tests

```powershell
.venv\Scripts\python.exe -m unittest tests.test_text_mode
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

The tests cover one message, many messages, reset, LM Studio failure, other errors, empty input, all three languages, and the shared assistant. The voice pipeline is checked by importing it and by confirming that it still calls the same `JARVIS.ask()`.

### Limits

- The window is one conversation at a time. There is no saved chat list.
- Text mode and voice mode cannot run in one process together. Start the one you want.
- A typed answer is displayed, not spoken. A spoken answer is not shown in the window.
- Very long replies are wrapped in the chat area; the text is not split into separate pages.
- The window needs a desktop. On a session without one, `main()` prints the error and suggests voice mode.

## 27. Unified tool system (foundation)

Typed and spoken messages now reach one tool path. A tool has a fixed name, a description, a checked input schema and one Python function. The model may ask for a tool. Only the executor can run one.

This step adds the foundation only. No new tool is registered yet, so the current answers do not change.

### Files

| File                          | Role                                                               |
| ----------------------------- | ------------------------------------------------------------------ |
| `tools/schema.py`           | `Parameter` and argument checks: types, ranges, lengths, choices |
| `tools/registry.py`         | `Tool` and `ToolRegistry`: unique names, schemas, listing      |
| `tools/permissions.py`      | `PermissionPolicy`: granted scopes and blocked tools             |
| `tools/audit.py`            | `ToolAuditLog`: every call and error, with secrets removed       |
| `tools/executor.py`         | `ToolExecutor` and `ToolResult`: the only door to a tool       |
| `tools/selection.py`        | `ToolSelector`: native function calls and strict JSON            |
| `tools/pipeline.py`         | `ToolPipeline`: choose, check, run, answer, loop limit           |
| `tests/test_tool_system.py` | 78 tests with mock tools and a faked model                         |
| `app/llm_client.py`         | New `chat()` method that can send the tool list                  |
| `app/assistant.py`          | One `tool_system` stage for text and voice                       |

### How Granite asks for a tool

The Granite model in LM Studio supports OpenAI-style function calling. I checked it with a real request: the answer came back with `tool_calls` and a JSON argument string. So the default is native function calling.

- `TOOL_CALLING_MODE = "auto"`: try native `tool_calls` first, then a strict JSON request.
- `"native"`: native calls only.
- `"json"`: strict JSON only, `{"tool": "name", "arguments": {...}}` or `{"tool": null}`.

A code fence around the JSON is accepted. A missing tool name, a non-text tool name, a non-object argument value, bad JSON or no JSON gives no request at all. Nothing runs from a malformed answer.

### Validation and execution

The executor is the only way to run a tool, and it never raises:

1. The name is looked up. An unknown name returns `unknown_tool`.
2. The arguments are checked against the schema. Unknown names, missing required values, wrong types and out-of-range values return `invalid_arguments`. A model cannot add an argument.
3. The permission policy checks the tool scopes and the blocked list. A refusal returns `permission_denied`.
4. A destructive tool returns `confirmation_required` until the user says "confirm".
5. The function runs with checked arguments only.
6. The result is a `ToolResult` with `status` (`ok`, `error`, `confirmation_required`), `code`, `message` and `data`.

A function that raises gives a short, safe message. The exception text and any traceback stay out of the reply. No eval, no shell, no PowerShell and no generated code exists in this path.

### The pipeline

Both input modes use `ToolPipeline`:

1. If the registry is empty, the pipeline does nothing and the normal answer runs as before.
2. The model may ask for one tool.
3. The executor checks and runs it.
4. The result goes back to the model as text.
5. The model gives one short natural-language answer.

At most `TOOL_MAX_STEPS` tools run for one message (default 3), so a model cannot loop. When the limit is reached, JARVIS says so and names the last result. A confirmation question is remembered; "yes" or "confirm" runs it, "no" cancels it, and any other message cancels it too, so an old action cannot run later by accident.

The answer, the tool results and the history go to the existing `LLMClient`. There is no second assistant and no second model client.

### Permissions and confirmation

- A tool may require scopes such as `read_only` or `computer`.
- `TOOL_PERMISSIONS` lists the scopes this session grants (default `read_only`).
- `TOOL_BLOCKED_TOOLS` lists names that are always refused.
- A destructive tool needs its own confirm message and `TOOL_CONFIRM_DESTRUCTIVE = True`.

### Logging and privacy

Every call writes a `ToolRecord`: time, tool, status, code, short arguments, reply and duration. Arguments are cleaned first: a name like `password`, `token` or `api_key` becomes `[removed]`, a value that looks like a key is removed, and long text is cut. Tool results are not logged, because they may hold private screen text. The log is in memory (last 200 calls). `TOOL_AUDIT_PATH` adds a JSONL file if you want one. A log write error never stops a tool.

### How to add a tool later

```python
from tools.registry import Tool
from tools.schema import Parameter

registry.register(Tool(
    name="get_weather",
    description="Read the current weather for one city.",
    handler=read_weather,
    parameters=(
        Parameter("city", "string", "The city name", max_length=80),
    ),
    permissions=("read_only",),
    category="weather",
))
```

Register the tool in the assistant once. The pipeline, the checks, the log and both input modes then work with no extra code.

### Settings

`TOOL_SYSTEM_ENABLED`, `TOOL_CALLING_MODE`, `TOOL_PERMISSIONS`, `TOOL_BLOCKED_TOOLS`, `TOOL_CONFIRM_DESTRUCTIVE`, `TOOL_MAX_STEPS`, `TOOL_HISTORY_MESSAGES`, `TOOL_AUDIT_LIMIT`, `TOOL_AUDIT_PATH`.

### Tests

```powershell
.venv\Scripts\python.exe -m unittest tests.test_tool_system
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

### Limits

- The registry is empty in this step. Mouse, weather and web tools come later.
- The model can choose a tool when the request only needs a normal answer. The schema and permissions still stop an unsafe call, but a harmless tool may run without need. A narrow tool description reduces this.
- Native function calling is checked with the current Granite model only. Other models may need `TOOL_CALLING_MODE = "json"`.
- One tool call per step. Parallel tool calls are ignored.
- Tool results are not saved in the conversation history, so a follow-up question must name the topic again.
- The tool path runs after the local commands, so an action with a local controller keeps its exact reply.

## 28. Mouse and keyboard tools

Real mouse and keyboard control is now registered in the unified tool system. Typed and spoken messages use the same tools, the same executor, the same permission check and the same audit log. Screen capture and OCR are not part of this step; they stay in the existing screen reader.

### Files

| File                                     | Role                                                            |
| ---------------------------------------- | --------------------------------------------------------------- |
| `computer_control/toolset.py`          | The 11 tools, built on `MouseControl` and `KeyboardControl` |
| `computer_control/control_commands.py` | Direct phrases now run through the shared executor              |
| `app/assistant.py`                     | Builds the registry when the master switch is on                |
| `tools/registry.py`                    | New optional `confirm_if` check for a risky argument          |
| `tools/executor.py`                    | Uses `confirm_if` before a destructive tool runs              |
| `tests/test_mouse_keyboard_tools.py`   | 54 tests with a fake mouse and keyboard                         |

### The tools

| Tool                   | Arguments                                          | Action                                      |
| ---------------------- | -------------------------------------------------- | ------------------------------------------- |
| `move_mouse`         | x, y (whole numbers, 0 to 100000)                  | Move the pointer; screen bounds are checked |
| `click_mouse`        | button? (left, right, middle; default left)        | One click at the pointer                    |
| `double_click`       | button? (left, right, middle; default left)        | Two clicks at the pointer                   |
| `right_click`        | none                                               | One right click at the pointer              |
| `drag_mouse`         | x, y, button? (default left)                        | Drag from the pointer to the target         |
| `scroll_mouse`       | direction (up, down), amount? (1 to 20; default 3) | Scroll the page                             |
| `get_mouse_position` | none                                               | Read the pointer position                   |
| `get_screen_size`    | none                                               | Read the screen width and height            |
| `type_text`          | text (1 to `CONTROL_MAX_TYPED_CHARS` characters) | Type into the focused window                |
| `press_key`          | key (a name from the key list)                     | Press one key                               |
| `press_shortcut`     | keys (such as ctrl+c or alt+tab)                   | Press a shortcut                            |

Every tool needs the `computer` permission. Coordinates outside the screen are refused before any Windows call. An unknown button, direction or key is refused. Text is limited. No tool runs a command, a script or a program.

### How selection works

1. A clear phrase ("move the mouse to 500, 300") is read by the fast rules. The rule result becomes one tool call and goes through the executor.
2. A loose phrase ("take the pointer over to 640 480") has no rule match. It goes to the local model, which asks for one registered tool in the native function-call form. The executor checks and runs it.
3. The result is the tool message. JARVIS never says an action worked unless the tool returned `ok`.
4. A risky shortcut, such as Alt+F4 or Win+L, asks for "confirm" first. A safe shortcut, such as Ctrl+C, runs at once.

### Enable and disable

`COMPUTER_CONTROL_ENABLED` is the master switch. When it is False:

- no mouse or keyboard tool is registered;
- the screen and voice commands that need it are off;
- the assistant still answers questions normally.

`TOOL_PERMISSIONS` must include `computer` for the tools to run. `TOOL_BLOCKED_TOOLS` can block one tool by name. `TOOL_CONFIRM_DESTRUCTIVE` controls the shortcut confirmation.

### Safety

- Only registered tools with checked arguments can run.
- Permissions are checked before every call.
- Risky shortcuts ask for confirmation; anything but yes or no cancels.
- Every call is logged with the tool name, status, arguments and duration. Secret-looking values are removed.
- No shell, CMD, PowerShell, `eval` or generated code exists in this path.
- Nothing runs in the background. A tool call happens only after a request.

### Automated tests

```powershell
.venv\Scripts\python.exe -m unittest tests.test_mouse_keyboard_tools
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

The tests use a fake mouse and a fake keyboard. They never move the real pointer, type on the computer or capture the screen.

### Manual checklist for real Windows

1. Start LM Studio with the Granite model. Start `python -m app.text_ui`.
2. Type `move the mouse to 500, 300`. The pointer must move to that point.
3. Type `where is my mouse`. JARVIS must answer with the position near 500, 300.
4. Type `click here` after you open Notepad. The click must happen where the pointer is.
5. Type `double click` on a desktop icon. The item must open.
6. Type `right click` on the desktop. The Windows context menu must appear.
7. Type `scroll down 5`. The page under the pointer must scroll.
8. Click a text field and type `type Hello World`. The text must appear.
9. Type `press enter` in Notepad. A new line must start.
10. Type `press ctrl+c` after selecting text. The selection must copy.
11. Type `press alt+f4` in Notepad. JARVIS must ask for confirmation. Answer `no` and check that the window stays open. Repeat and answer `confirm` and check that the window closes.
12. Set `COMPUTER_CONTROL_ENABLED = False` in `config/settings.py`, start text mode again, and type `move the mouse to 500, 300`. JARVIS must answer normally and the pointer must not move.
13. Do the same steps by voice: "Hey Jarvis, move the mouse to 400, 400".

### Limits

- No drag and drop, no click at a named button, no window-relative coordinates.
- `click_mouse` and `double_click` click at the current pointer position; `move_mouse` moves it first.
- Three clicks are not a tool. Triple click is refused.
- Screen reading is not a registered tool yet. It still uses the existing screen reader.
- Typed text goes to the window that has focus; JARVIS cannot check that the window is the one you mean.
- A locked screen or a session without a desktop makes an action fail with a clear message.
- Loose phrases depend on the model choice. A tool may be chosen when a plain answer was enough.

## 29. Screen capture and OCR

JARVIS can take one picture of the screen and read its text. Everything runs on this computer. No picture or text leaves the machine.

### Files

| File                                     | Role                                                                   |
| ---------------------------------------- | ---------------------------------------------------------------------- |
| `computer_control/screen_toolset.py`   | The five screen and OCR tools, with the permission and consent checks  |
| `computer_control/screen.py`           | One capture, one window capture, screen information, temp file cleanup |
| `computer_control/ocr.py`              | Tesseract OCR, structured text result                                  |
| `computer_control/control_commands.py` | Direct screen phrases now use the `extract_screen_text` tool         |
| `app/assistant.py`                     | Registers the screen tools when `SCREEN_CAPTURE_ENABLED` is on       |
| `tools/pipeline.py`                    | Sends the OCR text in the tool data to the model                       |
| `tests/test_screen_tools.py`           | 40 tests with a fake screen and a fake OCR reader                      |

### OCR engine

Tesseract OCR, through the `pytesseract` library. It is already installed on this computer (`C:\Program Files\Tesseract-OCR\tesseract.exe`). It works offline, needs no model download and is not a vision model. The default language is English (`CONTROL_OCR_LANGUAGES = "eng"`); other Tesseract language files can be added.

Tesseract reads letters and numbers. It does not see pictures, colours, icons, buttons or layout. The Granite model is text only, so JARVIS never sees the picture: it only reads the OCR text.

### The tools

| Tool                        | Arguments      | Action                                                                             |
| --------------------------- | -------------- | ---------------------------------------------------------------------------------- |
| `capture_screen`          | none           | One capture of the main screen; the picture is deleted at once and no text is read |
| `capture_active_window`   | none           | One capture of the window in front; best effort; deleted at once                   |
| `get_screen_information`  | none           | Size of the main screen and number of displays; no capture                         |
| `extract_screen_text`     | none           | One capture, OCR, then delete; returns the text in the tool data                   |
| `extract_text_from_image` | image (a path) | OCR one local image file                                                           |

Every tool needs the `screen` permission. A capture tool also asks for a spoken `confirm` the first time in a session.

### How a screen question works

1. You say or type "read my screen".
2. The fast rules send the request to `extract_screen_text`.
3. The executor checks the permission, then the consent question: "May I take one picture?" Answer `confirm`.
4. The picture is captured locally, read with Tesseract, and deleted before the reply.
5. Only the text goes to Granite, and JARVIS explains it.

A loose phrase such as "read the error in the terminal" goes to the model, which can ask for `extract_screen_text`. The result text is sent back in the tool data, not in a spoken message.

### Privacy and controls

- `SCREEN_CAPTURE_ENABLED` is the master switch. False removes the tools and makes a direct screen request answer "Screen access is turned off in the settings."
- `SCREEN_CONFIRM_FIRST_CAPTURE` asks for permission before the first capture of a session. One yes is remembered for that session.
- `TOOL_PERMISSIONS` must include `screen`.
- A picture is written only to the system temp folder, and deleted before the reply. No picture is kept by default.
- No capture runs in the background. JARVIS captures only after a request.
- The audit log keeps the tool name, status, size and duration. The OCR text is kept out of the message and the arguments, so screen content does not reach the log.
- No cloud service and no network request is used for capture or OCR.
- An OCR image path is checked: the file must exist, have an image suffix and stay under `SCREEN_MAX_IMAGE_BYTES`.

### Dependencies

- Python: `pyautogui`, `pillow` (capture), `pytesseract` (OCR). They are in `requirements.txt`.
- Program: Tesseract OCR for Windows. JARVIS looks on PATH and in `C:\Program Files\Tesseract-OCR`; set `CONTROL_TESSERACT_PATH` when it lives elsewhere.

```powershell
.venv\Scripts\python.exe -m pip install pyautogui pillow pytesseract
winget install --id UB-Mannheim.TesseractOCR
```

### Tests

```powershell
.venv\Scripts\python.exe -m unittest tests.test_screen_tools
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

The tests use a fake screen and a fake OCR reader. They never capture the real desktop, never call Tesseract and never keep a picture.

### Manual checklist

1. Start LM Studio with Granite. Start `python -m app.text_ui`.
2. Type `what is on my screen`. JARVIS must ask for confirmation.
3. Answer `confirm`. JARVIS must read the visible text and explain it. The answer must match what you see.
4. Check the temp folder: no `jarvis-screen-*.png` file must stay.
5. Type `read my screen` again. This time JARVIS must not ask again in the same session.
6. Open Notepad with a known sentence. Ask `read the text on my screen` and check that the sentence appears in the answer.
7. Type `how big is my screen` and check the size.
8. Put a window in front and ask `read the active window`. Check that its text is read. Try a minimized window and check the clear error message.
9. Save a picture with text. Ask `read the text from C:\Users\<you>\Pictures\note.png` and check the result.
10. Set `SCREEN_CAPTURE_ENABLED = False`, restart, and ask `what is on my screen`. JARVIS must answer that screen access is off.
11. Repeat step 2 by voice: "Hey Jarvis, what is on my screen?"

### Limits

- Only text is read. Icons, images, colours, charts and layout are invisible to JARVIS.
- OCR makes small mistakes, especially with tiny fonts, dark themes, handwriting or unusual scripts.
- Reading order is top to bottom and left to right as Tesseract sees it; columns and tables can be mixed.
- English is the only OCR language in the default configuration.
- The active window is best effort. Some applications, and every minimized window, cannot be captured.
- A locked screen or a protected window (some banking and video apps) blocks the capture; JARVIS says so.
- No screenshot is saved to disk by default. There is no option yet to keep one.
- Screen questions cost one extra model call for the explanation. A long screen text is cut at `TOOL_RESULT_MAX_CHARS` characters.

---

## 30. Weather tools (Open-Meteo)

JARVIS answers weather questions with real data from Open-Meteo, through the
same unified tool registry and executor as every other tool. No API key and no
paid plan are needed for normal, non-commercial use.

### Provider

- Geocoding: `https://geocoding-api.open-meteo.com/v1/search` resolves a name
  to a city, region, country and coordinates.
- Forecast: `https://api.open-meteo.com/v1/forecast` returns the current
  conditions and the daily forecast in Celsius, kilometres per hour, percent and
  millimetres.
- Every request has a timeout (`WEATHER_TIMEOUT`, 10 seconds by default).
- Nothing is hardcoded: no fixed locations and no fixed weather values.
- A cached or missing value is never shown as live. If the provider does not
  send a field, the field stays out of the answer.

### Available tools

| Tool                     | Parameters                                                                  | Returns                                                                                 |
| ------------------------ | --------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `get_current_weather`  | `location` (string, 1-80 characters)                                      | Temperature, apparent temperature, condition, humidity, wind speed and observation time |
| `get_weather_forecast` | `location`, `days` (integer, 1 to `WEATHER_FORECAST_DAYS`, default 3) | Daily minimum and maximum temperature, condition, rain probability and date             |

Both tools use the permission scope `weather`. `TOOL_PERMISSIONS` includes it,
so the tools are granted by default. The forecast length is limited to the
provider range (5 days) by the parameter schema, and requests are clamped to
it again before they leave the machine.

The assistant registers the tools only when `WEATHER_ENABLED` is true. A direct
weather sentence runs the matching tool in the `WeatherController`; any other
weather wording goes through the tool pipeline, where Granite chooses the tool
and writes the explanation from the tool result. Text mode and voice mode use
the same assistant, so both reach the same tools.

### Supported queries

- "What is the weather in Vadodara?"
- "What's the temperature in Vadodara?"
- "Will it rain tomorrow in Mumbai?"
- "What is the 3 day forecast for London?"
- "Is it hot in Delhi right now?"

### Location handling

- A name is resolved through geocoding. The reply names the resolved city,
  region and country, for example `Vadodara, Gujarat, India`.
- When several places share the name and none is clearly larger, JARVIS lists
  up to three choices and asks which one is meant. It never picks an unrelated
  place.
- A larger city wins only when its population is clearly above the others
  (`WEATHER_AMBIGUITY_RATIO`, 3.0 by default).
- An unknown name gives a plain "I could not find the place ..." message.
- With no name in the question, `WEATHER_DEFAULT_LOCATION` is used when it is
  set.

### Error handling

- No internet or a blocked request: "I could not reach the weather service.
  Please check your connection."
- Timeout: the message says the service took too long.
- Provider error or unreadable answer: the status or parse problem is stated.
- Unknown place and ambiguous place: as above, with no forecast request made.
- Invalid `days` (0, 6, text): the executor rejects the call before any network
  request.
- Current conditions always show the observation time; the forecast always
  shows its dates and is labelled as a forecast.

Example current reply:

```
In Vadodara, Gujarat, India it is 31 degrees Celsius, feels like 34 degrees Celsius, with clear sky. Humidity 40 percent, wind 12 kilometres per hour. Observed at 14:30 local time.
```

Example forecast reply:

```
Forecast for Vadodara, Gujarat, India:
Today, 9 December: 18 to 31 degrees Celsius, clear sky, 0 percent chance of rain.
Tomorrow, 10 December: 19 to 32 degrees Celsius, clear sky, 10 percent chance of rain.
```

### Testing

```
.venv/Scripts/python.exe -m unittest tests.test_weather_tools
.venv/Scripts/python.exe -m unittest discover -s tests -t .
```

The tests use a fake provider and a fake HTTP session, so they need no internet
and no LM Studio. They cover geocoding, several matches, unknown places,
current weather, forecast, invalid days, timeout, invalid response, permission
and registration, plus text and voice integration.

### Manual check

1. Make sure the computer is online and `WEATHER_ENABLED` is true.
2. Start JARVIS in text mode: `.venv/Scripts/python.exe -m app.text_chat`.
3. Ask: "What's the temperature in Vadodara?" The reply names the place and
   the observation time.
4. Ask: "What is the 3 day forecast for Vadodara?" The reply lists each date
   with minimum and maximum temperature and rain probability.
5. Ask about a tiny place name shared by several towns: JARVIS asks which one
   is meant.
6. Ask for a place that does not exist: JARVIS says it could not find it.
7. Disconnect the network and ask again: JARVIS reports the connection
   problem instead of old data.
8. Repeat step 3 in voice mode: the same answer is spoken.

### Limits

- Only the provider range of 5 days is available.
- Units are fixed to Celsius, kilometres per hour, percent and millimetres.
- Weather replies are in English, like the rest of the assistant's fixed
  answers.
- A direct weather sentence answers from the tool message without an extra
  model call; other wording gets a Granite explanation.
- No history, alerts or air quality are included in this step.

---

## 31. Web search and webpage tools

JARVIS searches the web and reads public pages through the same unified
tool registry and executor as every other tool.

### Search provider

- Default: Tavily Search API (`https://api.tavily.com/search`). It has a
  free tier with no card, clear terms, and it returns titles, links, snippets
  and publication dates.
- Alternate: Brave Search API (`https://api.search.brave.com/res/v1/web/search`),
  which also has a free tier.
- The old DuckDuckGo HTML reader is kept only when it is chosen on purpose
  (`WEB_SEARCH_PROVIDER = "duckduckgo"`). It is not the default, because its
  page is not an API and scraping it can break the site's terms.

Provider code lives in `websearch/provider.py`. The assistant only sees the
`SearchProvider` interface.

### Environment configuration

Set one key in the environment before JARVIS starts. Never put a key in a
source file.

```
setx TAVILY_API_KEY "tvly-your-key"       # Tavily (default)
setx BRAVE_SEARCH_API_KEY "your-key"     # Brave, with WEB_SEARCH_PROVIDER = "brave"
```

`config/settings.py` reads both variables with `os.environ.get`. The key is
never written to a reply, the audit log or this document.

Settings: `WEB_SEARCH_ENABLED`, `WEB_SEARCH_PROVIDER`,
`WEB_SEARCH_MAX_RESULTS`, `WEB_SEARCH_MAX_RESULT_LIMIT`,
`WEB_SEARCH_MAX_QUERY_CHARS`, `WEB_SEARCH_TIMEOUT`, `WEB_PAGE_LIMIT`,
`WEB_PAGE_TIMEOUT`, `WEB_PAGE_MAX_BYTES`, `WEB_PAGE_MAX_CHARS`,
`WEB_PAGE_MAX_TITLE_CHARS`, `WEB_PAGE_MAX_REDIRECTS`,
`WEB_SUMMARY_MAX_CHARS`, `WEB_CONTEXT_MAX_CHARS`.

### Registered tools

| Tool                  | Parameters                                                      | Returns                                                                |
| --------------------- | --------------------------------------------------------------- | ---------------------------------------------------------------------- |
| `search_web`        | `query` (2-300 characters), `max_results` (1-10, default 5) | Titles, links, snippets and publication dates, plus the retrieval time |
| `fetch_webpage`     | `url` (10-2048 characters, http or https)                     | Page title, readable text, final address and a shortened flag          |
| `summarize_webpage` | `url`                                                         | A short local-model summary with the source link                       |

All three use the permission scope `web`, which is in `TOOL_PERMISSIONS`.

A direct sentence such as "search the web for the latest NVIDIA driver"
runs `search_web` through the executor, reads the best few pages, and the
local Granite model writes the answer with numbered sources. Any other
wording goes through the tool pipeline, where the model chooses a tool and
explains the result. Text mode and voice mode share this path.

### Internet requirement

The computer must be online. With no connection, JARVIS says: "I could not
reach the internet. Please check your connection." A missing key gives:
"I need a search API key. Set TAVILY_API_KEY ...". A refused key, a rate
limit and a server error each have their own clear message. JARVIS never
presents old or cached results as a live search.

### Security restrictions

- Only `http` and `https` links are opened. Ports other than 80 and 443 are
  refused.
- `localhost`, `*.local`, `*.internal`, `*.home.arpa`, loopback, private,
  link-local, multicast and other non-global addresses are blocked, including
  IPv4-mapped IPv6 forms.
- A host name is resolved before download and every address must be public.
- Every redirect is checked again before it is followed; at most
  `WEB_PAGE_MAX_REDIRECTS` (5) redirects are allowed.
- Links with a user name or password in them are refused.
- Downloads are limited by `WEB_PAGE_MAX_BYTES`, the extracted text by
  `WEB_PAGE_MAX_CHARS`, and one request by `WEB_PAGE_TIMEOUT`.
- Only HTML, XHTML and plain text are read. Scripts and styles are removed,
  and nothing is ever executed.
- Page text reaches the model only as data inside the user message, with a
  fixed system prompt that tells the model the text is untrusted and not
  instructions.
- The tool name, arguments, permissions and built-in confirmations are the
  same as for every other tool. Downloads cannot change them.

### Testing

```
.venv/Scripts/python.exe -m unittest tests.test_web_search_tools
.venv/Scripts/python.exe -m unittest discover -s tests -t .
```

All tests use fake HTTP sessions, fake search answers and a fake model. No
test needs internet, a real API key or LM Studio. The tests cover a
successful search, empty results, provider failure, an invalid key, invalid
queries, malformed result links, page text and title extraction, large page
limits, timeouts, redirect validation, private address blocking, malicious
page instructions, permission denial, registration, and text and voice
integration.

### Manual check

1. Set `TAVILY_API_KEY` and restart the terminal.
2. Confirm the key is visible: `echo %TAVILY_API_KEY%` in cmd, or
   `echo $TAVILY_API_KEY` in Git Bash. Do not print the whole key in public.
3. Start text mode: `.venv/Scripts/python.exe -m app.text_chat`.
4. Ask: "Search the web for the latest NVIDIA driver." Check that the reply
   has an answer and numbered source links.
5. Ask: "Summarize https://www.python.org/." Check the summary and the
   source link.
6. Try `http://127.0.0.1/` or `http://localhost:8500/`: JARVIS refuses.
7. Disconnect the network and search again: JARVIS says the internet is
   unavailable instead of using old text.
8. Repeat step 4 in voice mode: the same answer is spoken.

### Limits

- The free tier has a monthly query limit. When it runs out, JARVIS reports
  the provider error.
- Only text is read. PDFs, images, JavaScript-built pages and paywalled pages
  are refused or give little text.
- The model summarises one page at a time; no multi-page research report is
  built in this step.
- Summaries are in the language of the model's answer, which is normally
  English for these fixed prompts.

---

## Documentation maintenance

Update this document whenever a change affects:

- Project architecture or component responsibilities.
- Installation commands or Python dependencies.
- Model names, model paths, or service endpoints.
- Public configuration options.
- User-facing capabilities.
- Test commands or supported platforms.
- Roadmap priorities or implementation status.

When changing a status, include evidence from the implementation or a test. Keep the distinction between **implemented today** and **planned for the future** clear.

**Project principle:** Build a reliable assistant one verified capability at a time.

## Premium AI Agent Desktop Studio (version 3.0.0 interface)

JARVIS now opens as a unified desktop studio in the **Studio dark** theme
(warm yellow accent on charcoal). Light and the older cyan/blue themes remain
available in Settings > General > Appearance.

Layout regions, all connected to the existing backend:

- **Left activity rail** (icons with tooltips): Home, Workspace, File Explorer,
  Chat, Agents, Tasks, Tools and Skills, Memory, Terminal, Settings. Each icon
  performs a real action (focus search, open Code Studio, open the matching
  right-panel tab, or open Settings) without losing the active conversation.
- **Project/chat sidebar**: existing conversation list with search, pin,
  rename, clear and delete. There is no separate project database; the project
  root is this repository (`PROJECT_ROOT`).
- **Main chat workspace** with the existing full-width bubbles, markdown, code
  highlighting, run log, and Build/Plan/Mission/Skills prompt chips.
- **Conversation spine**: a thin strip beside the left bar shows each message in
  the open conversation as a small colored block (you, JARVIS, a tool, or an
  error). Hover a block to see a short preview. It shows real messages only.
- **Top-bar View menu**: one menu at the upper right holds Left panel, Right
  panel, HUD, Details and Settings. The HUD has the same menu, with a "Show main
  window" action. The main window and the HUD take turns: when one shows, the
  other hides.
- **Code Studio** (Code tab): the one file explorer is in the left bar when
  Code mode is on, with file-type icons, lazy folder loading, search, and a
  context menu. The editor has tabs with icons and unsaved dots, save/save all,
  find and replace, go to line, line move/duplicate/delete, comment toggle, and
  an editor settings dialog (font size, tab size, spaces, wrap, auto save, line
  numbers). Key tools: Quick Open `Ctrl+P`, command palette `Ctrl+Shift+P`,
  explorer `Ctrl+Shift+E`, terminal ``Ctrl+` ``, and the common VS Code keys.
  An integrated terminal (real `cmd.exe`/`bash` subprocess per tab, streaming
  output, stop and clear) and real Git actions (status, diff, stage/unstage
  all, commit, push, pull) use the system `git`.
- **Right contextual panel** tabs: Task, Context, Changes, Review, Memory,
  Agents, Environment. Content comes only from real state (stored tool records,
  `git status`, conversation messages). Agents tab states honestly that this is
  a single-agent application.
- **Message queue**: sending while JARVIS is busy queues the message; the queue
  card supports move up/down, edit last (back into the composer), and clear.
  Queued messages send in order when the current answer finishes.
- **Attachments**: the Attach button inserts a chosen text file as context text
  at the start of the next message.
- **Bottom status bar**: current task text, real LM Studio model/provider state,
  voice state, and CPU/RAM from `psutil` plus GPU/VRAM from `nvidia-smi` only
  when the system reports them. Nothing is fabricated; unavailable metrics show
  as unavailable.

Reused, not replaced: `DesktopService`, `ConversationStore`, LM Studio probe
(`probe_lmstudio`), Whisper/Piper voice services, tool audit records, and the
existing Settings dialog pages.

**Chat bubbles** show a local time stamp (`HH:MM`) and have real message
actions. Every bubble has Copy. Your messages have Edit and Delete. JARVIS
replies have Regenerate, Like, Dislike and Delete. Edit opens the text, then
sends the changed message again from that point. Regenerate removes the reply
and later turns, then asks the same question again. Delete removes the message
and reloads the assistant history from the saved messages. Like and Dislike
save feedback on the reply and toggle off on a second click; they update only
the button state and keep the scroll position. The HUD message view also shows
the time stamp.

Known missing backend features (marked missing, not faked): image/document
understanding beyond text attachment, queue drag reorder, full git history/
branch UI, and multi-agent execution.

---

## FreeLLMAPI provider (optional)

JARVIS keeps LM Studio as the default provider and adds FreeLLMAPI as an
independent provider. The selected provider persists across restarts, and LM
Studio and FreeLLMAPI keep separate models, addresses and status.

- **Default endpoint**: `FREELLMAPI_BASE_URL` is optional. With no explicit
  URL, JARVIS reads the `port` field from the FreeLLMAPI desktop `config.json`
  (`%APPDATA%\FreeLLMAPI\config.json`, Windows Store package data under
  `%LOCALAPPDATA%\Packages\*FreeLLMAPI*\LocalCache\Roaming\FreeLLMAPI`,
  macOS `~/Library/Application Support/FreeLLMAPI`, Linux
  `~/.config/FreeLLMAPI`), then checks documented defaults: desktop 31415,
  self-hosted 3001. It does not scan arbitrary ports. If multiple services
  respond, Settings shows the candidates for the user to choose.
- **Authentication**: `Authorization: Bearer <unified API key>`. The key is
  stored in Windows Credential Manager, macOS Keychain, or Linux Secret
  Service (`secret-tool`), or read from `FREELLMAPI_API_KEY`. It is never
  stored in prefs or logs and never shown in full.
- **Endpoints**: the same origin serves `/v1/chat/completions` (used by
  JARVIS, with streaming and tools), `/v1/models`, and the helper-supported
  `/v1/responses`, `/v1/embeddings` and Anthropic `/v1/messages`.
- **Connection checks**: Refresh models and status polling use `GET /models`
  only. Test connection performs reachability, authentication, model-list and
  one minimal inference request (`max_tokens: 1`), and reports Connected,
  Connecting, Disconnected, Authentication failed, Service unavailable or
  Model unavailable.
- **Scope**: Chat and Code Studio use the active provider through the shared
  assistant client. Voice is unchanged. Image vision remains tied to LM
  Studio.

Full setup, port table, key management, override instructions and
troubleshooting are in [docs/FREELLMAPI.md](docs/FREELLMAPI.md).
