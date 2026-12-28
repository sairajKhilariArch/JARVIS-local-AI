 
<div align="center">

# 🤖 J.A.R.V.I.S.

### JUST A RATHER VERY INTELLIGENT SYSTEM

<img src="https://readme-typing-svg.demolab.com?font=Orbitron&weight=600&size=22&duration=2500&pause=900&color=00D9FF&center=true&vCenter=true&width=650&lines=Your+Personal+AI+Assistant;Beyond+Voice+Commands;Intelligent+Automation;Local+AI+%7C+Voice+%7C+Intelligence;The+Future+of+Personal+Computing" alt="Animated JARVIS introduction" />

<br/>

<img src="https://capsule-render.vercel.app/api?type=venom&height=200&color=0:001B35,50:005B85,100:00D9FF&text=JARVIS&fontColor=FFFFFF&fontSize=75&fontAlignY=55&animation=fadeIn&stroke=00D9FF&strokeWidth=1" width="100%" alt="JARVIS animated banner"/>

<br/>

**An intelligent, voice-controlled personal AI assistant designed to understand, think, communicate, and interact with your digital world.**

<br/>

![Python](https://img.shields.io/badge/Python-3.x-3776AB?style=for-the-badge&logo=python&logoColor=white)
![AI](https://img.shields.io/badge/Artificial_Intelligence-Powered-00D9FF?style=for-the-badge)
![Voice](https://img.shields.io/badge/Voice-Enabled-8A2BE2?style=for-the-badge)
![Status](https://img.shields.io/badge/Development-Active-success?style=for-the-badge)
![Version](https://img.shields.io/badge/Version-3.0.0-2ea44f?style=for-the-badge)

<br/>

[Overview](#-overview) • [Features](#-features) • [Architecture](#-architecture) • [Installation](#-installation) • [Roadmap](#-roadmap)

</div>

---

# 🌌 Overview

**JARVIS** is a personal AI assistant inspired by the intelligent assistant from Iron Man.

The goal is to build more than a simple chatbot. JARVIS aims to become an intelligent digital companion that can listen to your voice, understand your requests, generate meaningful responses, perform tasks, and interact with your computer.

Instead of requiring you to type every instruction, JARVIS is being developed to provide a natural voice-first experience.

It combines multiple technologies, including:

- Artificial Intelligence and Large Language Models (LLMs).
- Speech Recognition.
- Text-to-Speech.
- Wake Word Detection.
- Intelligent Task Automation.
- Computer Interaction.
- Persistent Memory.

The long-term vision is simple:

> **Your computer should not just execute commands. It should understand what you want to accomplish.**

# 🎯 Project Vision

JARVIS aims to become an intelligent personal operating assistant.

Imagine being able to say:

- "Hey JARVIS, good morning."
- "Open my development environment."
- "Explain this Python code."
- "Search for information about Rust."
- "Help me build a software project."
- "Remember this for later."
- "What is happening on my computer?"

And having one intelligent assistant that can understand and help accomplish these tasks.

# ✨ Features

## 🎙️ 1. Voice Interaction

JARVIS is designed around natural voice communication.

- Speech recognition.
- Text-to-speech responses.
- Continuous listening mode.
- Wake word detection.
- Natural conversational interaction.

## 🧠 2. Artificial Intelligence

An intelligent response engine that connects JARVIS with AI models.

- Natural language understanding.
- Context-aware conversations.
- LLM integration.
- Local AI model support.
- Intelligent response generation.

## 👂 3. Wake Word Detection

JARVIS is being developed to recognize its activation phrase.

Instead of manually starting every interaction, the assistant will be able to listen for its wake word and activate when required.

## 💻 4. Computer Automation

The long-term goal is to allow JARVIS to interact with the computer.

- Launch applications.
- Execute permitted system operations.
- Automate repetitive tasks.
- Manage development workflows.
- Assist with everyday computer operations.

## 🧑‍💻 5. Development Assistant

JARVIS aims to become a useful programming companion.

- Explain source code.
- Help debug errors.
- Generate code that fits the current project, for review only.
- Propose changes to project files, show a diff, and apply them only after approval (with backups and rollback).
- Run a whole development task as a planned workflow: understand, inspect, plan, generate, propose, approve, verify.
- Check a changed file and offer to run the project tests inside a Docker sandbox, only after you approve.
- Assist with programming tasks.
- Support software development workflows.
- Keep a local history of development tasks: what was asked, which files
  changed, which approvals were given and which checks passed.
- Control the computer: move the mouse, click, scroll, type text, press
  keys and shortcuts, and read the text on the screen with OCR.
- Open websites and website searches in the default browser or in a named
  allowlisted browser: `open YouTube`, `open YouTube in Brave Browser`,
  `search Python tutorials on YouTube`. Brave, Chrome and Edge are found
  through the allowlist, Windows App Paths and their usual install folders.
- Screen capture asks for one confirmation before the first capture. One
  confirmation stays valid for 5 minutes (`SCREEN_CONSENT_TTL_SECONDS`).
  `Can you see my screen?` answers from the real OCR and vision capability
  without a capture. OCR reads visible text only; a text-only model is not
  a vision model. The reply comes from the real OCR result, and a failed
  picture cleanup is reported instead of hidden.
- One chat turn gives one final reply. Each turn has a turn id and a small
  lifecycle (`tools/lifecycle.py`), duplicate reply events are dropped, and
  a stale pending confirmation expires after 120 seconds. Voice failures are
  classified (silence, empty words, microphone, transcription), and silence
  shows a status line instead of an error bubble. See
  [docs/LOCAL_COMMANDS.md](docs/LOCAL_COMMANDS.md).
- Ask the local model for one checked tool. A small tool registry and one
  executor check every name and argument before anything runs.
- Use MCP tool servers as the hands. Windows-MCP provides app launch, UI
  control, screenshots, files and PowerShell. MCP starts with the desktop
  app; set `JARVIS_MCP_ENABLED=0` to turn it off. See
  [docs/MCP.md](docs/MCP.md).
- Use the opt-in Saarthi Studio HTTPS Host API connection (Phase 3.1 health
  and capabilities; Phase 3.2 project listing, project creation, and
  explicit-confirmation workspace activation; Phase 3.3 explicit-confirmation
  development task submission with safe false permissions and ambiguous-outcome
  reconciliation; Phase 3.4 read-only background run monitoring with progress,
  approval notices, final output, and safe recovery; Phase 3.5 Qt UI integration
  with Settings connection status, a Saarthi page for projects, workspace
  activation, task confirmation, monitoring, approvals, cancellation and final
  results, plus natural-language chat drafts; Phase 4 development task
  delegation from text chat and voice, with task preparation, project choice
  by name or selection, and explicit workspace activation and submission
  confirmations; Phase 5 progress, approval, notification and task-history
  answers in chat and voice, restored history after a restart, and no invented
  progress; see
  [docs/SAARTHI_INTEGRATION.md](docs/SAARTHI_INTEGRATION.md)).

## 🧠 6. Memory and Context

A future memory system will allow JARVIS to retain useful information across conversations.

- Remember important information.
- Maintain conversational context.
- Retrieve previously stored information.
- Provide more relevant responses.

## 🔒 7. Privacy and Local AI

An important project objective is to support locally running AI models.

This can reduce dependence on external AI services and provide greater control over personal data.

## 💬 8. Desktop Mode (text and voice)

The desktop application puts text and voice in one window.

- Type a message and press Enter. Shift+Enter makes a new line.
- Press **Speak** or say **Hey Jarvis** to talk. Your speech becomes a user
  message and JARVIS replies with the Piper voice.
- **Continuous** keeps listening after each answer, so you do not need the
  wake word again. It ends after 20 seconds without a command, when you say
  "Goodbye Jarvis", or when you press **End continuous**.
- The Activity panel has **Start voice** and **Continuous** buttons and
  shows the live state: starting, waiting for the wake word, listening,
  processing, speaking, recovering the microphone, or unavailable.
- The microphone is paused while JARVIS thinks and speaks. JARVIS does not
  hear its own voice. One audio worker owns the microphone; the Speak button
  pauses it before it opens a stream.
- Text and voice use the same assistant, the same history and the same tools.
- The left column lists your task threads. Use it to search,
  rename, delete, clear or start tasks. Right-click a task to pin it to the
  top. Pinned tasks show a star. A tooltip shows the message count and the
  last update time.
- The top switch changes between **Code** and **Chat**. The prompt bar has
  **Build**, **Plan**, **Mission** and **Skills** modes. The chosen modes
  are saved.
- The model selector at the bottom lists the models that the selected provider
  (LM Studio or FreeLLMAPI) reports. LM Studio items are marked `Local ·` and
  FreeLLMAPI items are marked `FreeLLMAPI ·`. See
  [docs/FREELLMAPI.md](docs/FREELLMAPI.md).
- Agent actions are grouped in a run card. The Activity panel shows the run
  summary, clickable file badges and check results.
- The left footer shows the local session time and a four-step getting
  started list. Local models have no rate limit, so the session has no
  countdown.
- Multi-step control works, for example "open VS Code and type hello
  world". The window is focused and checked before typing.
- Say "write a Snake game in the open file" to change the file shown in
  VS Code. JARVIS proposes the change and saves it after you say "apply".
- Tool cards appear only after the tool executor reports a real result.
- File requests go to the file tools. JARVIS never says a file was created
  or a folder was opened unless the tool reports that result.
- The right panel shows live status, the loaded model, the microphone name,
  the reply mode and the last real tool action.
- Settings are split into General, AI, Voice, Computer, Access and About.
  The Access page shows each folder and its path in plain words, with Read
  and Change switches.
- Settings > AI lists the models that the selected provider reports. The
  chosen provider, model, creativity and maximum answer length are saved and
  used for new answers. LM Studio and FreeLLMAPI settings stay independent.
  FreeLLMAPI has a separate section for its API key (stored in the OS
  credential store), base URL override, connection status, connection test,
  model refresh and Disconnect. If the chosen model is not available, the
  status panel says so.
- Assistant replies are Markdown, can be selected, and have a Copy button.
- All Qt screens follow one shared design system for typography, controls,
  wrapping, elision, themes and responsive layout. See
  [docs/UI_DESIGN_SYSTEM.md](docs/UI_DESIGN_SYSTEM.md) for the tokens,
  components and rules used by new UI.

Start the app with:

```bash
python -m app.main
```

If JARVIS freezes or closes, check `logs/jarvis.log` and
`logs/jarvis-native.log`. See [docs/DIAGNOSTICS.md](docs/DIAGNOSTICS.md).

The old single-mode windows are still available for diagnosis:

```bash
python -m app.text_ui
python -m app.voice_assistant
```

# 🔗 Saarthi Studio Integration (Phase 3.1 through Phase 6)

JARVIS has an opt-in connection to the Saarthi Studio authenticated HTTPS Host
API. It is **disabled by default**. Phase 3.1 checks `GET /api/host/v1/health`
and `GET /api/host/v1/capabilities`. Phase 3.2 adds project listing, project
creation, and explicit-confirmation workspace activation. Phase 3.3 adds
development task submission through the verified `POST /api/host/v1/runs`
endpoint. JARVIS never activates a project automatically: it shows the exact
project details and requires an explicit user confirmation before sending the
activation request. Task submission also requires an explicit confirmation that
shows the project identity, task description, fixed false permission defaults
(`allowWrites`, `allowCommands`, `autoApprove`, `allowMcp`), and that a
development agent run will be created. An ambiguous task POST is never retried
blindly: JARVIS inspects recent runs through `GET /api/host/v1/runs` and reports
the outcome accurately. Phase 3.4 adds read-only background polling of
`GET /api/host/v1/runs/{id}` on the existing worker thread, with status and step
progress events, approval-required notices, final `done` output retrieval, safe
Retry-After handling, and JSON persistence/recovery of non-terminal runs.
Phase 3.5 adds the Qt interface: Settings > Saarthi connection status, a Saarthi
page (sidebar button) for project listing/creation, confirmed workspace
activation, task review/submission, active/recent runs, read-only details and
final output, and explicit approval, rejection and cancellation confirmations.
Clear natural-language development requests in chat become reviewed drafts on
the Saarthi page; normal chat is unchanged. Phase 4 adds development task
delegation: a clear development request from text chat or voice is recognised,
the task description keeps the user's own words, a project is chosen from an
explicit name in the request or the current selection, and missing or ambiguous
project details and unclear goals are asked in chat. A different workspace is
never activated automatically, and submission still needs the existing
confirmation dialog. Phase 5 adds progress, approval, notification and history
answers from stored run data in chat and voice, restores saved run history
after a restart, and refuses a second approval decision for the same request.
JARVIS does **not** approve,
reject, cancel, submit or activate automatically, enable writes/commands/MCP,
auto-open or apply generated files, or provide Saarthi voice commands. Only
important notifications and final results are voice-eligible. Phase 6 is the
final validation pass: it adds no feature, reruns all checks, and records what
is verified. A live end-to-end run against a real Saarthi Studio instance is
still outstanding, so the integration is not fully verified for production.
Full setup, verified API contract, UI sections, security behavior, worker
events, troubleshooting, and limitations are in
[docs/SAARTHI_INTEGRATION.md](docs/SAARTHI_INTEGRATION.md).

Set configuration through environment variables. Keep the bearer token out of
configuration files, logs, screenshots, and source control:

```powershell
$env:SAARTHI_ENABLED = "true"
$env:SAARTHI_HOST_API_URL = "https://127.0.0.1:8766"
$env:SAARTHI_VERIFY_TLS = "true"
$env:SAARTHI_HOST_TOKEN = Read-Host "Saarthi Host API token"
# Optional: $env:SAARTHI_CA_CERT_PATH = "C:\path\to\ca.pem"
```

HTTPS and loopback-only are enforced. Certificate verification cannot be
disabled. Do not print the token after setting it.

## WTJSE local browser bridge

JARVIS also has an opt-in local bridge for the WTJSE browser extension. It is
disabled by default. When enabled, it listens on `127.0.0.1` only and requires
a bearer token. It serves health, plain-text chat, research and Saarthi draft
handoff endpoints. It never runs desktop tools or submits a Saarthi task.
Handoff prepares a draft on the Saarthi page and the user must confirm
submission in JARVIS. When no Saarthi projects are loaded yet, handoff asks
JARVIS to load them automatically first. See
[docs/WTJSE_BRIDGE.md](docs/WTJSE_BRIDGE.md).

The default port is `8767` on `127.0.0.1`. Port `8765` is used by the Maya
engine service and Saarthi Studio's UI, and port `8766` by the Saarthi Host
API. Choose a free port and enter the same URL in WTJSE Settings.

```powershell
$env:WTJSE_BRIDGE_ENABLED = "true"
$env:WTJSE_BRIDGE_PORT = "8767"
$env:WTJSE_BRIDGE_TOKEN = Read-Host "WTJSE bridge token"
```

# ⚙️ How JARVIS Works

The overall interaction pipeline is designed around the following architecture:

```mermaid
flowchart TD
    A["🎙️ User Voice"] --> B["👂 Wake Word Detection"]
    B --> C["🎧 Speech Recognition"]
    C --> D["🧠 Request Processing"]
    D --> E["🤖 AI Intelligence Engine"]
    E --> F{"What is required?"}

    F --> G["💬 Generate Response"]
    F --> H["💻 Execute Task"]
    F --> I["🧠 Access Memory"]

    G --> J["🔊 Text-to-Speech"]
    H --> J
    I --> E

    J --> K["🎙️ User Hears JARVIS"]

    style A fill:#003B5C,color:#fff
    style E fill:#004D73,color:#fff
    style K fill:#003B5C,color:#fff
```

### Simplified explanation

1. **Listen:** JARVIS receives audio from the microphone.
2. **Detect:** The wake word system identifies when the assistant should activate.
3. **Understand:** Speech recognition converts audio into text.
4. **Think:** The AI engine processes the user's request.
5. **Act:** JARVIS generates an answer or performs an authorized task.
6. **Respond:** The text-to-speech system communicates the result.

# 🏗️ Technology Stack

The project uses Python as its primary development language.

| Technology | Purpose |
|---|---|
| Python | Core application |
| Faster-Whisper | Speech recognition |
| OpenWakeWord | Wake word detection |
| SoundDevice | Audio input and recording |
| SoundFile | Audio processing |
| NumPy | Numerical operations |
| Text-to-Speech engine | Voice responses |
| Large Language Models | AI intelligence |

*The technology stack may evolve as development progresses.*

# 📁 Project Structure

The project is organized into separate modules to keep the code maintainable and expandable.

```text
JARVIS/
│
├── app/
│   ├── assistant.py
│   ├── speech/
│   │   ├── recorder.py
│   │   └── recognizer.py
│   │
│   └── voice/
│       └── speaker.py
│
├── tests/
│
├── requirements.txt
├── README.md
└── ...
```

*This is a simplified representation. Refer to the actual source tree for the complete structure.*

# 🚀 Installation

## Prerequisites

- Python 3.x
- Git
- Working microphone
- Internet connection for services that require online access

## Step 1: Clone the repository

```bash
git clone <YOUR_REPOSITORY_URL>
cd JARVIS
```

## Step 2: Create a virtual environment

**Windows PowerShell:**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

## Step 3: Install dependencies

```powershell
pip install -r requirements.txt
```

## Step 4: Configure the application

Configure the required AI model, audio components, and environment variables according to the project configuration.

LM Studio remains the default provider (`LM_STUDIO_BASE_URL=http://localhost:1234/v1`).
To add FreeLLMAPI, start the FreeLLMAPI desktop app or a self-hosted gateway and
use **Settings > AI > FreeLLMAPI** to save the unified API key, discover the
service, choose a model, and test the connection. The optional
`FREELLMAPI_BASE_URL` environment variable sets an explicit base URL. See
[docs/FREELLMAPI.md](docs/FREELLMAPI.md) for installation types, default ports,
discovery order, cross-platform credential storage, and troubleshooting.

Do not commit API keys or other secrets to GitHub. The optional Saarthi Studio
connection is configured only through environment variables; see
[docs/SAARTHI_INTEGRATION.md](docs/SAARTHI_INTEGRATION.md) and never place the
bearer token in a configuration file.

## Step 5: Run JARVIS

```powershell
python -m app.main
```

This starts the desktop window for text and voice. The speech-only and
text-only diagnostic launchers are `python -m app.voice_assistant` and
`python -m app.text_ui`.

# 🛣️ Roadmap

JARVIS is an evolving project. The following roadmap describes its development direction, not a claim that every feature is already implemented.

- [x] Initial Python project setup
- [x] Speech recognition integration
- [x] Text-to-speech integration
- [x] Initial voice assistant implementation
- [x] Wake word detection integration
- [x] Initial listening mode
- [x] Reliable continuous listening
- [x] Improved conversation management
- [x] Advanced AI model integration
- [x] Local LLM integration
- [x] Computer automation
- [x] Persistent memory
- [x] Weather and news integration (no API key)
- [x] Local calendar integration (local file, no account)
- [x] Intelligent task planning (bounded: 2 to 6 registered tool calls, in order)
- [x] Advanced security and permissions
- [x] Desktop interface
- [ ] Complete personal AI assistant experience

# 🔐 Security Philosophy

An intelligent assistant should also be a responsible assistant.

JARVIS is intended to follow these principles:

- Do not expose private API keys.
- Avoid unauthorized system operations.
- Require appropriate permissions for sensitive actions.
- Protect user data.
- Keep potentially destructive operations under user control.

# 🔮 Future Possibilities

The ultimate goal is to develop JARVIS into a comprehensive personal AI system.

Potential future capabilities include:

- Multimodal AI interaction.
- Computer vision.
- Screen understanding.
- Advanced desktop control.
- Autonomous software development assistance.
- Personalized long-term memory.
- Smart device integration.
- Offline-first intelligence.
- Custom voice and personality.

# 🤝 Contributing

Contributions, ideas, bug reports, and improvements are welcome.

If you are interested in AI assistants, Python development, voice technology, or intelligent automation, feel free to explore the project.

# 📜 License

Add your chosen open-source license here before publishing the repository.

---

<div align="center">

## 🤖 THE FUTURE IS INTELLIGENT.

<img src="https://readme-typing-svg.demolab.com?font=Orbitron&weight=500&size=18&duration=3000&pause=1000&color=00D9FF&center=true&vCenter=true&width=600&lines=Always+Learning.;Always+Improving.;Always+Ready." alt="JARVIS animated closing text"/>

**JARVIS — Your Personal AI. Your Digital World.**

<sub>Built with curiosity, code, and artificial intelligence. ❤️</sub>

</div>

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
- **Task planning**: a request that joins two or more actions with "then"
  becomes one checked plan (`tasks/planner.py`). Every step uses a registered
  tool and checked arguments, and runs through the normal tool executor.
  A failed step stops the plan. A risky step waits for a real "yes". The Task
  tab shows each step's live state. Limits: at most 6 steps, and the plan is
  fixed before it runs.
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

## Rust body and Python brain (v1 split)

The split runs as two processes. The Rust body owns the console, microphone,
speakers, hotkey, operating-system tools and child supervision. The Python
brain owns speech-to-text, text normalization, aliases, planning, Ollama calls,
tool validation, per-task memory and the brain trace log. They use one JSON
object per line on stdio; Python stdout carries protocol messages only.

The old desktop application is unchanged. The new files are:

```text
config.toml
brain/
  main.py
  requirements.txt
  jarvis/
    aliases.py  config.py  ipc.py  logger.py  memory.py
    normalize.py  ollama_client.py  planner.py  stt.py  validator.py
  tests/
body/
  Cargo.toml
  src/
    main.rs  config.rs  ipc.rs  supervisor.rs  logger.rs
    tools.rs  audio.rs  hotkey.rs  tts.rs
```

Reused code: the STT behavior comes from `speech/recognizer.py`, and the
application allowlist and browser URL behavior come from
`computer_control/app_launcher.py`. The v1 tools are `open_app`, `open_url`,
`youtube_search`, `web_search`, `open_folder`, `list_folder`,
`read_text_file`, `system_info`, `wait`, and confirm-tier `close_app`.

### Run on Windows

```powershell
.venv\Scripts\python.exe -m pip install -r brain\requirements.txt
cargo build --manifest-path body\Cargo.toml
ollama pull qwen2.5:7b-instruct
body\target\debug\jarvis-body.exe --config config.toml
```

### Run on Linux

Create the environment with Python 3.11 or newer, then set
`ipc.python_executable = ".venv/bin/python"` in `config.toml`.

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -r brain/requirements.txt
cargo build --manifest-path body/Cargo.toml
ollama pull qwen2.5:7b-instruct
./body/target/debug/jarvis-body --config config.toml
```

Type in the terminal, press Ctrl+Space to toggle listening, and type `quit` to
stop. The body pings the brain every 10 seconds. Two missed pongs restart the
brain, up to three times in 60 seconds. If Ollama is not available, the brain
stays alive and says: "The planner is unavailable."

### Tests

```powershell
.venv\Scripts\python.exe -m pytest -q brain/tests
cargo test --manifest-path body/Cargo.toml
```

Current result: 20 Python tests and 9 Rust tests pass. A text task was run
end-to-end with a mock Ollama endpoint: the body started the brain, sent a
`user_text`, received `tool_call`, ran `system_info`, returned the result,
received the final `speak` and `turn_done`, and wrote both JSONL traces with the
same task id. A real `qwen2.5:7b-instruct` run and live microphone/hotkey use
still need a full manual check.

