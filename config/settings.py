
import os
from pathlib import Path


# Main project directory
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings:

    # ==========================================
    # LOCAL AI MODEL - LM STUDIO
    # ==========================================

    LM_STUDIO_BASE_URL = "http://localhost:1234/v1"
    LLM_MODEL = "granite-4.2-8b"
    LLM_TIMEOUT = 180

    # Active provider: "lmstudio" (default) or "freellmapi".
    # LM Studio stays configured independently from FreeLLMAPI.
    LLM_PROVIDER = "lmstudio"
    LM_STUDIO_MODEL = "granite-4.2-8b"

    # FreeLLMAPI (Microsoft Store desktop app or self-hosted gateway).
    # Empty FREELLMAPI_BASE_URL means: discover the desktop config port, or
    # use documented defaults (desktop 31415, self-hosted 3001). Users can
    # override it with the environment variable or Settings > AI.
    FREELLMAPI_BASE_URL = os.environ.get("FREELLMAPI_BASE_URL", "").strip()
    FREELLMAPI_MODEL = "auto"
    FREELLMAPI_ACTIVE_BASE_URL = ""
    FREELLMAPI_BASE_URL_SOURCE = ""
    FREELLMAPI_STATUS_TIMEOUT = 2
    # Full connection test sends one minimal inference request (max_tokens=1).
    FREELLMAPI_TEST_TIMEOUT = 30

    # Answer style. 0.0 is focused; 1.0 is more creative.
    LLM_TEMPERATURE = 0.7

    # 0 means the model or LM Studio chooses the answer length.
    LLM_MAX_TOKENS = 0

    # Phase 6 live streaming for the final chat answer. Turn off to use
    # the old one-shot answer path. Tool and code calls never stream.
    LLM_STREAMING = True

    # Seconds allowed when JARVIS asks LM Studio which models it serves.
    LM_STUDIO_STATUS_TIMEOUT = 2

    # Vision (Phase 3). Empty means: use any loaded vision model in
    # LM Studio for that one picture call. JARVIS never switches the
    # active text model by itself and never downloads a model.
    VISION_MODEL = ""

    # Longest side of a screenshot sent to the vision model, in pixels.
    # Larger pictures are shrunk (JPEG) first. 0 means no shrink limit
    # from this setting (the shrink helper uses 1568 then).
    VISION_MAX_SIDE = 1568

    # Most tokens in one vision answer. 0 means LM Studio chooses.
    VISION_MAX_TOKENS = 0


    # ==========================================
    # SPEECH RECOGNITION - WHISPER
    # ==========================================

    WHISPER_MODEL_PATH = (
        PROJECT_ROOT / "models" / "whisper-large-v3-turbo"
    )

    WHISPER_DEVICE = "cpu"
    WHISPER_COMPUTE_TYPE = "int8"

    # Languages JARVIS accepts. The installed Whisper model already
    # understands all of them, so no second model is needed.
    SPEECH_LANGUAGES = ("en", "hi", "mr")

    # True: the model detects the language by itself.
    # False: SPEECH_DEFAULT_LANGUAGE is always used.
    SPEECH_AUTO_DETECT = True
    SPEECH_DEFAULT_LANGUAGE = "en"

    SPEECH_BEAM_SIZE = 3

    # Extra hint text for the model. Empty means no hint.
    # Example: "JARVIS, weather, volume, notepad, weather in Pune"
    SPEECH_INITIAL_PROMPT = ""

    # Remove words the model repeats next to each other.
    SPEECH_DEDUPE_REPEATS = True

    # A result below these values is marked as low confidence.
    SPEECH_MIN_AVG_LOGPROB = -1.0
    SPEECH_MAX_NO_SPEECH_PROB = 0.6


    # ==========================================
    # REPLY LANGUAGE (ENGLISH, HINDI, MARATHI)
    # ==========================================

    # True: JARVIS answers in the language of your latest message.
    # False: JARVIS always answers in DEFAULT_REPLY_LANGUAGE.
    LANGUAGE_AUTO_DETECT = True

    DEFAULT_REPLY_LANGUAGE = "en"

    # Ask which language to use when the message is too short or unclear,
    # instead of guessing.
    LANGUAGE_ASK_WHEN_UNSURE = True


    # ==========================================
    # TEXT TO SPEECH - PIPER
    # ==========================================

    PIPER_MODEL_PATH = (
        PROJECT_ROOT
        / "models"
        / "piper"
        / "en_US-lessac-medium.onnx"
    )

    # One local Piper voice per language, all inside models/piper.
    # Sources: https://huggingface.co/rhasspy/piper-voices
    #   en: en_US-lessac-medium   (about 63 MB)
    #   hi: hi_IN-pratham-medium  (about 63.5 MB, non-commercial licence)
    #   mr: mr_IN-google-medium   (about 76.8 MB)
    PIPER_VOICE_PATHS = {
        "en": PIPER_MODEL_PATH,
        "hi": PROJECT_ROOT / "models" / "piper" / "hi_IN-pratham-medium.onnx",
        "mr": PROJECT_ROOT / "models" / "piper" / "mr_IN-google-medium.onnx",
    }

    # Used only when a language has no downloaded voice file.
    PIPER_VOICE_FALLBACKS = {
        "hi": ("en",),
        "mr": ("hi", "en"),
    }

    # Every installed voice the user can pick in Settings. The key is
    # "language:voice-id". Files that are not downloaded are skipped in
    # the UI, so this list can name voices before they exist on disk.
    # Sources: https://huggingface.co/rhasspy/piper-voices
    #   en: lessac (default), hfc_female
    #   hi: pratham (default), priyamvada
    #   mr: google (the only Marathi voice in the Piper catalog)
    # "default": True marks the voice JARVIS uses before the user picks
    # another one. "gender" is shown in Settings when the catalog knows it.
    PIPER_VOICES = {
        "en:lessac": {
            "label": "English \u2014 Lessac",
            "name": "Lessac",
            "gender": "Male",
            "default": True,
            "language": "en",
            "path": PIPER_MODEL_PATH,
        },
        "en:hfc_female": {
            "label": "English \u2014 HFC Female",
            "name": "HFC Female",
            "gender": "Female",
            "language": "en",
            "path": PROJECT_ROOT / "models" / "piper" / "en_US-hfc_female-medium.onnx",
        },
        "hi:pratham": {
            "label": "Hindi \u2014 Pratham",
            "name": "Pratham",
            "gender": "Male",
            "default": True,
            "language": "hi",
            "path": PROJECT_ROOT / "models" / "piper" / "hi_IN-pratham-medium.onnx",
        },
        "hi:priyamvada": {
            "label": "Hindi \u2014 Priyamvada",
            "name": "Priyamvada",
            "gender": "Female",
            "language": "hi",
            "path": PROJECT_ROOT / "models" / "piper" / "hi_IN-priyamvada-medium.onnx",
        },
        "mr:google": {
            "label": "Marathi \u2014 Google",
            "name": "Google",
            "gender": "",
            "default": True,
            "language": "mr",
            "path": PROJECT_ROOT / "models" / "piper" / "mr_IN-google-medium.onnx",
        },
    }

    # Where a new Piper voice can be downloaded. Settings > Voice shows
    # this link and copies an exact command. Nothing downloads by itself.
    PIPER_VOICE_SOURCE = "https://huggingface.co/rhasspy/piper-voices"

    # Voice id for each language. Settings > Voice writes here.
    PIPER_VOICE_CHOICES = {
        "en": "en:lessac",
        "hi": "hi:pratham",
        "mr": "mr:google",
    }

    # Voice notes are made by JARVIS while it runs. They stay in the
    # ignored voice_notes/ folder, never in git.
    VOICE_NOTES_DIR = PROJECT_ROOT / "voice_notes"

    TTS_OUTPUT_PATH = VOICE_NOTES_DIR / "jarvis_response.wav"


    # ==========================================
    # WAKE WORD DETECTION
    # ==========================================

    WAKE_WORD_MODEL = "hey_jarvis"
    WAKE_THRESHOLD = 0.25

    # A new wake word is ignored for this many seconds after the last one.
    # This stops one spoken phrase from starting two commands.
    WAKE_COOLDOWN_SECONDS = 2.5

    # Microphone used for the wake word and for recording commands.
    # None means the Windows default input device.
    # Run "python -m speech.wake_debug" to see the device numbers and the
    # wake-word score while you speak.
    VOICE_INPUT_DEVICE = None

    # Print the wake-word score while it is above this value, so you can see
    # that the microphone hears you. Set to 1.0 to turn the printing off.
    WAKE_SCORE_PRINT_THRESHOLD = 0.10

    SAMPLE_RATE = 16000
    WAKE_CHUNK_SIZE = 1280


    # ==========================================
    # VOICE RECORDING
    # ==========================================

    RECORDING_PATH = VOICE_NOTES_DIR / "jarvis_command.wav"

    RECORDING_CHUNK_SIZE = 1600
    RECORDING_SILENCE_DURATION = 1.2
    RECORDING_MAX_DURATION = 30
    RECORDING_START_TIMEOUT = 6

    # A pending confirmation for a risky action is dropped after this many
    # seconds, so a late "yes" cannot run an old action.
    CONTROL_PENDING_TIMEOUT_SECONDS = 120
    TOOL_PENDING_TIMEOUT_SECONDS = 120
    TASK_PENDING_TIMEOUT_SECONDS = 120

    # One screen "confirm" stays valid for this many seconds. After that
    # the next capture asks again. 0 means valid until JARVIS restarts.
    SCREEN_CONSENT_TTL_SECONDS = 300

    # Audio kept from just before speech starts, so the first word is not cut.
    RECORDING_PREROLL_SECONDS = 0.35

    # Microphone volume sensitivity
    RECORDING_THRESHOLD = 350

    # Continuous conversation ends after this many seconds without a command.
    CONVERSATION_TIMEOUT = 20

    # A broken microphone is reopened this many times before voice gives up.
    VOICE_RECOVERY_ATTEMPTS = 3
    VOICE_RECOVERY_DELAY = 2.0


    # ==========================================
    # FILE MANAGEMENT (RESTRICTED FOLDERS)
    # ==========================================

    # Allow "find my PDF files" / "open my Documents folder" commands.
    FILE_MANAGEMENT_ENABLED = True

    # JARVIS may only read and change files inside these folders.
    # The first entry is where new folders are created.
    # The folder that holds the projects. It is the real parent of this
    # project, so "open the programming folder" uses an existing path.
    PROJECT_WORKSPACE_DIRECTORY = PROJECT_ROOT.parent

    # Folders JARVIS may read and write. Add your own folders here, or set
    # JARVIS_FILE_EXTRA_DIRECTORIES to a list of paths separated by semicolons.
    FILE_ALLOWED_DIRECTORIES = (
        Path.home() / "Documents",
        Path.home() / "Downloads",
        Path.home() / "Desktop",
        Path.home() / "Pictures",
        PROJECT_ROOT,
        PROJECT_WORKSPACE_DIRECTORY,
    )

    # When True, the whole home folder is allowed except the protected system
    # folders below. This is convenient but broadens what JARVIS can touch.
    FILE_ALLOW_HOME_DIRECTORY = False

    # When True, file writes with explicit content run on a background thread
    # so the chat reply does not wait for the disk.
    BACKGROUND_AGENT_ENABLED = True

    # Folders that stay off-limits even when home access is enabled.
    FILE_PROTECTED_DIRECTORIES = (
        Path("C:/Windows"),
        Path("C:/Program Files"),
        Path("C:/Program Files (x86)"),
        Path("C:/ProgramData"),
    )

    # Search limits keep voice commands fast.
    FILE_SEARCH_MAX_RESULTS = 10
    FILE_SEARCH_MAX_DEPTH = 4
    FILE_SEARCH_MAX_ENTRIES = 20000

    # Folder location: always ask first, then search read-only and time-limited.
    LOCATION_AGENT_ENABLED = True
    LOCATION_GRANT_SECONDS = 600
    LOCATION_SEARCH_TIMEOUT_SECONDS = 15
    LOCATION_SEARCH_MAX_ENTRIES = 30000
    LOCATION_SEARCH_MAX_DEPTH = 16
    LOCATION_SEARCH_MAX_RESULTS = 10

    # Persistent folder grants shown in Settings > Access.
    FOLDER_ACCESS_ENABLED = True
    FOLDER_ACCESS_DB_PATH = PROJECT_ROOT / "memory" / "folder_access.db"

    # How many names are listed when describing a folder.
    FILE_LIST_MAX_ITEMS = 15


    # ==========================================
    # CLIPBOARD MANAGEMENT
    # ==========================================

    # Allow "read my clipboard" / "copy hello to my clipboard" commands.
    CLIPBOARD_ENABLED = True

    # How much clipboard text is read back before it is shortened with "...".
    CLIPBOARD_MAX_CHARS = 2000

    # Base name used when a save command names no file:
    # clipboard-20261208-193000.txt
    CLIPBOARD_SAVE_FILENAME = "clipboard"


    # ==========================================
    # WINDOW AND APPLICATION MANAGEMENT
    # ==========================================

    # Allow "list my windows" / "switch to chrome" commands.
    WINDOW_MANAGEMENT_ENABLED = True

    # How many window titles are spoken when listing windows.
    WINDOW_LIST_MAX_ITEMS = 10

    # Shell processes that never count as application windows.
    WINDOW_IGNORED_PROCESSES = (
        "textinputhost.exe",
        "searchhost.exe",
        "shellexperiencehost.exe",
        "startmenuexperiencehost.exe",
    )


    # ==========================================
    # SYSTEM VOLUME AND BRIGHTNESS
    # ==========================================

    # Allow "set the volume to 40" / "dim the screen" commands.
    SYSTEM_CONTROL_ENABLED = True

    # How much "turn it up" / "make it brighter" changes when no
    # amount is spoken.
    VOLUME_STEP = 10
    BRIGHTNESS_STEP = 10

    # How long Windows may take to answer a brightness query (seconds).
    BRIGHTNESS_TIMEOUT = 20


    # ==========================================
    # SYSTEM MONITORING (READ-ONLY)
    # ==========================================

    # Allow "check my system" / "how much RAM is being used" commands.
    # Monitoring only reads values; it never changes a setting.
    SYSTEM_MONITOR_ENABLED = True

    # Seconds allowed for nvidia-smi or a PowerShell sensor query.
    # Keeping this small stops a missing tool from freezing voice replies.
    SYSTEM_MONITOR_TIMEOUT = 6

    # Seconds used to measure CPU usage. 0.2 s is short enough for voice.
    SYSTEM_MONITOR_CPU_SAMPLE = 0.2


    # ==========================================
    # PROJECT UNDERSTANDING (READ-ONLY)
    # ==========================================

    # Allow "analyze this project" / "explain app.py" commands.
    # Analysis only reads files; it never changes or runs anything.
    PROJECT_ANALYSIS_ENABLED = True

    # Allow reading and analysing files of many types (PDF, images,
    # Word, PowerPoint, Excel, archives, audio, text).
    DOCUMENT_ANALYSIS_ENABLED = True

    # Allow cloning a public GitHub repository and answering questions
    # about its code and documentation.
    REPO_RESEARCH_ENABLED = True

    # Allow reviewing code files and git diffs.
    CODE_REVIEW_ENABLED = True

    # Allow persistent curated memory files (MEMORY.md, USER.md).
    MEMORY_ENABLED = True

    # Allow cleaning/normalizing text for text-to-speech.
    TTS_TEXT_ENABLED = True

    # Allow searching past conversations.
    SESSION_SEARCH_ENABLED = True

    # Allow running short Python snippets in a subprocess.
    CODE_RUNNER_ENABLED = True

    # Allow scheduling reminders and recurring tasks.
    SCHEDULER_ENABLED = True

    # Allow splitting a complex request into parallel subtasks.
    DELEGATION_ENABLED = True

    # Projects must live inside one of these folders.
    PROJECT_ALLOWED_DIRECTORIES = FILE_ALLOWED_DIRECTORIES

    PROJECT_MAX_FILES = 600
    PROJECT_MAX_DEPTH = 8

    # Files bigger than this are listed but not read.
    PROJECT_MAX_FILE_BYTES = 200_000

    # Code sent to the model for one file or one answer.
    PROJECT_MAX_TEXT_CHARS = 4000
    PROJECT_CONTEXT_MAX_CHARS = 6000


    # ==========================================
    # CODE GENERATION (REVIEW ONLY)
    # ==========================================

    # Allow "create a Python calculator" / "write a function that ...".
    # Generated code is shown for review only: it is never written to a
    # file, never run, and no dependency is installed.
    CODE_GENERATION_ENABLED = True

    # How many relevant project files are sent with a code request, and how
    # many characters of their text. This keeps the prompt small.
    PROJECT_CODE_CONTEXT_FILES = 3
    PROJECT_CODE_CONTEXT_CHARS = 3500


    # ==========================================
    # DEVELOPMENT TASK MEMORY (SEPARATE FROM CHAT MEMORY)
    # ==========================================

    # Remember development tasks, their stages, approvals and validation
    # results in a local SQLite file. This is not the general conversation
    # memory.
    DEVELOPMENT_MEMORY_ENABLED = True

    DEVELOPMENT_DB_PATH = PROJECT_ROOT / "memory" / "development_history.db"

    # How many tasks a history answer lists.
    DEVELOPMENT_HISTORY_LIMIT = 10


    # ==========================================
    # TESTING AND VALIDATION
    # ==========================================

    # Allow static checks and sandboxed test runs after an approved change.
    VALIDATION_ENABLED = True

    # Tests run only inside a Docker container. "none" keeps tests off and
    # leaves static checks only. A subprocess on this computer is not a
    # sandbox and is never used.
    VALIDATION_SANDBOX = "docker"
    VALIDATION_DOCKER_IMAGE = "python:3.12-slim"

    # Seconds before a test run is stopped.
    VALIDATION_TIMEOUT = 120


    # ==========================================
    # DEVELOPMENT WORKFLOWS
    # ==========================================

    # Allow "start a workflow to add a login system" style requests.
    # A workflow plans the stages, reuses the development engines, and
    # stops for approval before any file is written.
    WORKFLOW_ENABLED = True


    # ==========================================
    # CODE MODIFICATION (APPROVAL REQUIRED)
    # ==========================================

    # Allow "add a function ... in helper.py" style requests. JARVIS shows
    # a proposal and a diff, and writes only after a clear approval.
    # Every applied change has a backup and a history entry.
    MODIFICATION_ENABLED = True

    # One folder per changed file, inside this backup folder.
    MODIFICATION_BACKUP_DIR = PROJECT_ROOT / ".jarvis_backups"

    # Files listed here need the word "confirm" in the approval.
    MODIFICATION_CRITICAL_CONFIRM = True


    # ==========================================
    # APPLICATION LAUNCHING (ALLOWLIST)
    # ==========================================

    # Allow "open notepad" / "launch chrome" / "start command prompt".
    # Only programs in config/applications.py can start, and they start
    # with no arguments.
    APPLICATION_LAUNCH_ENABLED = True

    # Replace one program path without editing config/applications.py.
    # Example: APPLICATION_PATHS = {"chrome": r"D:\Apps\chrome.exe"}
    APPLICATION_PATHS = {}

    # Register your own programs here. Each entry needs a name and either an
    # executable on PATH or one or more full paths.
    # Example:
    # APPLICATIONS_EXTRA = {
    #     "spotify": {
    #         "name": "Spotify",
    #         "executable": r"%APPDATA%\Spotify\Spotify.exe",
    #         "aliases": ("music",),
    #     },
    # }
    APPLICATIONS_EXTRA = {}


    # ==========================================
    # NATURAL-LANGUAGE TASKS
    # ==========================================

    # Allow "could you open notepad" / "turn the volume down a little".
    # The local model only chooses one allowlisted action; it never runs
    # commands or code.
    TASK_EXECUTION_ENABLED = True

    # Plan-first tasks: a request with two or more actions joined by
    # "then" becomes one checked plan of registered tool calls. Every
    # step runs through the normal tool executor with the normal
    # permissions and confirmation rules.
    TASK_PLANNING_ENABLED = True
    TASK_PLAN_MAX_STEPS = 6


    # ==========================================
    # COMPUTER CONTROL (MOUSE, KEYBOARD, SCREEN)
    # ==========================================

    # Allow "move the mouse to 500, 300" / "type Hello" / "what is on my
    # screen?" commands. Only the listed tools can run; the model never
    # runs code or shell commands.
    COMPUTER_CONTROL_ENABLED = True

    # Let the local model choose one registered tool for a loose request.
    # A direct command still uses the fast rule parser first.
    CONTROL_LLM_TOOLS = True

    # How many lines one scroll command moves.
    CONTROL_SCROLL_AMOUNT = 3

    # Delay between typed characters. Small, so typing stays quick.
    CONTROL_TYPING_INTERVAL = 0.01

    # Seconds allowed for an application to open and show a window before
    # JARVIS gives up. The window is checked again before typing.
    APP_LAUNCH_WAIT = 4.0
    APP_LAUNCH_POLL = 0.2

    # Longest text JARVIS will type into a window.
    CONTROL_MAX_TYPED_CHARS = 400

    # Ask for "confirm" before a shortcut that can close a window or lock
    # the computer, such as Alt+F4 or Win+L.
    CONTROL_CONFIRM_DESTRUCTIVE = True

    # Combined desktop controller (UI Automation controls + raw input).
    # Cap the decide-act loop, and tune its short human-like pauses.
    COMPUTER_USE_MAX_STEPS = 15
    COMPUTER_USE_VERIFY_DELAY_SECONDS = 0.25
    COMPUTER_USE_PAUSE_SECONDS = 0.15
    COMPUTER_USE_MAX_CONTROLS = 60
    COMPUTER_USE_LIST_LIMIT = 25
    COMPUTER_USE_STATE_CONTROLS = 12

    # Capture every display instead of only the main one.
    CONTROL_CAPTURE_ALL_SCREENS = True

    # OCR program. Empty means JARVIS looks in the usual install folders
    # and on PATH (C:\Program Files\Tesseract-OCR\tesseract.exe).
    CONTROL_TESSERACT_PATH = ""

    # Language and page-segmentation settings for Tesseract.
    CONTROL_OCR_LANGUAGES = "eng"
    CONTROL_OCR_CONFIG = "--psm 6"

    # How much screen text is sent to the model in one answer.
    CONTROL_SCREEN_MAX_CHARS = 4000


    # ==========================================
    # SCREEN CAPTURE AND OCR TOOLS
    # ==========================================

    # Master switch for screen access. False removes the capture and OCR
    # tools completely.
    SCREEN_CAPTURE_ENABLED = True

    # Ask for "confirm" before the first capture of a session. The picture
    # is deleted at once and never leaves this computer.
    SCREEN_CONFIRM_FIRST_CAPTURE = True

    # Largest image file the OCR tool will read.
    SCREEN_MAX_IMAGE_BYTES = 20_000_000

    # How much tool data is sent back to the model in one answer.
    TOOL_RESULT_MAX_CHARS = 4000

    # How much of the answer is spoken when the model is not available.
    CONTROL_SCREEN_SPOKEN_CHARS = 900


    # ==========================================
    # UNIFIED TOOL SYSTEM
    # ==========================================

    # One tool registry and one executor for typed and spoken messages.
    # The model may ask for a tool; it never runs code.
    TOOL_SYSTEM_ENABLED = True

        # MCP (Model Context Protocol) gives JARVIS standard tool servers.
    # The desktop app connects the servers in config/mcp_servers.json.
    # Set JARVIS_MCP_ENABLED=0 to turn MCP off.
    # JARVIS_MCP_SERVERS can hold the same JSON.
    MCP_ENABLED = os.environ.get(
        "JARVIS_MCP_ENABLED", "1"
    ).strip().lower() in {
        "1", "true", "yes", "on"
    }

    # Seconds to wait for a server and for one tool call.
    MCP_START_TIMEOUT = 90
    MCP_CALL_TIMEOUT = 120

    # Ask for "confirm" before every MCP tool that is not read-only.
    # False still asks for file, shell, process and registry tools.
    MCP_CONFIRM_ALL_TOOLS = False

    # How the model asks for a tool:
    #   auto   - native function calling first, then strict JSON
    #   native - OpenAI-compatible tool_calls only
    #   json   - strict JSON text only
    # The Granite model in LM Studio supports native tool calls.
    TOOL_CALLING_MODE = "auto"

    # Permission scopes this session grants to tools. "computer" covers the
    # real mouse and keyboard tools; it is only used when
    # COMPUTER_CONTROL_ENABLED is True.
    TOOL_PERMISSIONS = (
        "read_only",
        "computer",
        "screen",
        "weather",
        "web",
        "write",
    )

    # Tool names that are always refused.
    TOOL_BLOCKED_TOOLS = ()

    # Ask for "confirm" before a destructive tool runs.
    TOOL_CONFIRM_DESTRUCTIVE = True

    # Most tool calls one message may cause. Stops model loops while
    # leaving room for a short multi-step task.
    TOOL_MAX_STEPS = 8

    # How many earlier messages the tool chooser sees.
    TOOL_HISTORY_MESSAGES = 6

    # Most recent user and assistant messages kept in the assistant brain.
    # The system message is always kept as well.
    CHAT_HISTORY_MESSAGES = 40

    # Tool calls kept in the in-memory log.
    TOOL_AUDIT_LIMIT = 200

    # Optional JSONL file for the tool log. Empty means memory only.
    # Example: PROJECT_ROOT / "memory" / "tool_calls.log"
    TOOL_AUDIT_PATH = ""


    # ==========================================
    # SAARTHI STUDIO CONNECTION (Phase 3.1)
    # ==========================================

    # Off by default. See app/saarthi/config.py for strict validation.
    # WTJSE local browser bridge. Disabled by default and loopback only.
    # WTJSE_BRIDGE_TOKEN is read from the environment only and never stored here.
    WTJSE_BRIDGE_ENABLED = False
    # 8765 is used by the Maya engine service and Saarthi Studio's desktop UI,
    # and 8766 by the Saarthi Host API. Keep the bridge on its own free port.
    WTJSE_BRIDGE_PORT = 8767

    SAARTHI_ENABLED = False
    SAARTHI_HOST_API_URL = "https://127.0.0.1:8766"
    # TLS verification cannot be disabled. True is the only accepted value.
    SAARTHI_VERIFY_TLS = True
    # Optional path to a CA certificate bundle. Empty means system trust.
    SAARTHI_CA_CERT_PATH = ""
    SAARTHI_CONNECT_TIMEOUT = 2.0
    SAARTHI_READ_TIMEOUT = 10.0
    # Clamped to 1..10 seconds by the Saarthi configuration loader.
    SAARTHI_POLL_INTERVAL = 2.0
    SAARTHI_POLL_INTERVAL_MIN = 1.0
    SAARTHI_POLL_INTERVAL_MAX = 10.0
    # The bearer token is read only from the SAARTHI_HOST_TOKEN environment
    # variable by app.saarthi.config. It is never stored in this file or in
    # UI preferences.


    # ==========================================
    # WEB SEARCH
    # ==========================================

    # Allow "search the web for ..." / "google ..." commands.
    # A search API key is read from the environment; it is never stored in
    # this file. "tavily" and "brave" are the supported providers.
    WEB_SEARCH_ENABLED = True
    WEB_SEARCH_PROVIDER = "tavily"

    # Tavily: https://tavily.com (free tier, no card).
    WEB_SEARCH_API_KEY = os.environ.get("TAVILY_API_KEY", "")

    # Brave Search: https://brave.com/search/api (free tier).
    BRAVE_SEARCH_API_KEY = os.environ.get("BRAVE_SEARCH_API_KEY", "")

    WEB_SEARCH_MAX_RESULTS = 5
    WEB_SEARCH_MAX_RESULT_LIMIT = 10
    WEB_SEARCH_MAX_QUERY_CHARS = 300
    WEB_SEARCH_TIMEOUT = 10

    # How many of the best pages are downloaded and read.
    WEB_PAGE_LIMIT = 3
    WEB_PAGE_TIMEOUT = 10
    WEB_PAGE_MAX_BYTES = 2_000_000
    WEB_PAGE_MAX_CHARS = 4000
    WEB_PAGE_MAX_TITLE_CHARS = 200

    # Redirects are followed only after each new address is checked.
    WEB_PAGE_MAX_REDIRECTS = 5

    # Longest summary returned by summarize_webpage.
    WEB_SUMMARY_MAX_CHARS = 1200

    # Total characters of page text sent to the model in one answer.
    WEB_CONTEXT_MAX_CHARS = 12000

    WEB_SEARCH_USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36 JARVIS/1.0"
    )


    # ==========================================
    # WEATHER (OPEN-METEO, NO API KEY)
    # ==========================================

    # Allow "what's the weather in ..." / "forecast for ..." commands.
    WEATHER_ENABLED = True
    WEATHER_PROVIDER = "open-meteo"

    # Used when the user names no place. Empty means JARVIS asks which city.
    # Example: WEATHER_DEFAULT_LOCATION = "Pune"
    WEATHER_DEFAULT_LOCATION = ""

    WEATHER_FORECAST_DAYS = 5
    WEATHER_TIMEOUT = 10

    # A place only wins if it is this much larger than the next match;
    # otherwise JARVIS asks which place is meant.
    WEATHER_AMBIGUITY_RATIO = 3.0


    # ==========================================
    # NEWS (PUBLIC RSS FEEDS, NO API KEY)
    # ==========================================

    NEWS_ENABLED = True

    NEWS_MAX_HEADLINES = 5
    NEWS_MAX_AGE_HOURS = 72
    NEWS_TIMEOUT = 10

    # top, world, technology, ai, science, business, india
    NEWS_DEFAULT_CATEGORY = "top"

    # Google News edition used for "top", "india" and topic searches.
    NEWS_LANGUAGE = "en-IN"
    NEWS_COUNTRY = "IN"

    NEWS_SNIPPET_CHARS = 300
    NEWS_CONTEXT_MAX_CHARS = 6000


    # ==========================================
    # CALENDAR (LOCAL FILE, NO ACCOUNT)
    # ==========================================

    # Allow "what's on tomorrow", "add dentist tomorrow at 10 am" commands.
    CALENDAR_ENABLED = True

    # Local JSON file. Relative paths are from the project root.
    CALENDAR_FILE = "memory/calendar.json"

    # Most events shown in one list answer.
    CALENDAR_MAX_LIST = 20
