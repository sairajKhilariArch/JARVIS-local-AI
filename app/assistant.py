import re

from pathlib import Path



from app.llm_client import LLMClient, StreamStopped

from agents.document_agent import DocumentAgent

from agents.code_reviewer_agent import CodeReviewerAgent
from agents.librarian_agent import LibrarianAgent
from agents.memory_agent import MemoryAgent
from agents.code_runner_agent import CodeRunnerAgent
from agents.delegation_agent import DelegationAgent
from agents.scheduler_agent import SchedulerAgent
from agents.session_search_agent import SessionSearchAgent
from agents.tts_text_agent import TtsTextAgent

from agents.location_agent import LocationAgent
from agents.app_discovery_agent import AppDiscoveryAgent

from computer_control.clipboard_commands import ClipboardController

from computer_control.control_commands import (

    ControlController,

    looks_like_control_request,

)

from computer_control.keyboard import KeyboardControl

from computer_control.mouse import MouseControl

from computer_control.ocr import OcrEngine

from computer_control.screen import ScreenCapture

from computer_control.screen_toolset import build_screen_registry

from computer_control.app_focus import AppFocus

from computer_control.app_toolset import build_application_registry

from computer_control.computer_use import (

    ComputerUseAgent,

    build_computer_use_registry,

)

from computer_control.action_toolset import build_action_registry

from mcp_host import McpHost, build_mcp_registry, load_mcp_servers

from computer_control.toolset import build_mouse_keyboard_registry

from computer_control.file_commands import (

    FileController,

    looks_like_file_request,

)

from computer_control.file_toolset import build_file_registry

from computer_control.files import FileAccessError

from computer_control.folder_access import FolderAccessStore

from computer_control.launch_commands import LaunchController

from computer_control.system_commands import SystemController

from computer_control.web_commands import WebsiteController

from computer_control.window_commands import WindowController

from config.settings import Settings

from development.code_commands import CodeController

from development.commands import ProjectController

from development.history_commands import HistoryController

from development.modification_commands import (

    ModificationController,

    is_code_studio_question,

)

from development.workflow_commands import WorkflowController

from language.detector import detect_language

from language.prompts import (

    CLARIFICATION_MESSAGE,

    SUPPORTED_LANGUAGES,

    system_prompt,

)

from monitoring.commands import MonitorController

from news.commands import NewsController

from news.service import NewsService

from app.model_commands import ModelController

from tasks.controller import TaskController

from tasks.planner import TaskPlanner

from weather.service import WeatherService

from weather.toolset import build_weather_registry, looks_like_weather_request

from tools.pipeline import ToolPipeline

from tools.registry import ToolRegistry

from weather.commands import WeatherController

from localcalendar.commands import CalendarController

from localcalendar.service import CalendarService

from localcalendar.toolset import build_calendar_registry, looks_like_calendar_request

from websearch.commands import WebController

from websearch.service import WebSearchService

from websearch.toolset import build_web_registry, looks_like_web_request





AGENT_ACTION = re.compile(

    r"\b(?:open|launch|start|close|focus|switch|search|find|play|pause|"

    r"write|type|click|press|scroll|visit|show|read|take|create|delete|"

    r"rename|move|copy|run|use|set|turn|change|make|download|upload|"

    r"install|send|save|go)\b",

    re.IGNORECASE,

)



def tools_gate(text):

    """True when a sentence may need a real computer or data tool.



    This is only a fast router. It does not parse the task: the model

    still chooses every tool and argument.

    """



    message = str(text or "")



    return (

        bool(AGENT_ACTION.search(message))

        or looks_like_control_request(message)

        or looks_like_weather_request(message)

        or looks_like_web_request(message)

        or looks_like_file_request(message)

        or looks_like_calendar_request(message)

    )





WINDOWS_PATH = re.compile(r"[A-Za-z]:[\\/][^\s`\"'<>|]*")

FOLLOW_FOLDER = re.compile(

    r"^(?:op+en|show)\s+(?:me\s+)?"

    r"(?:(?:that|this|the)\s+(?:folder|directory)|it)\s*[.!?]*$",

    re.IGNORECASE,

)

ACTION_CLAIM = re.compile(

    r"\b(?:created|saved|wrote|opened|launched|ran|executed|moved|copied|"

    r"deleted|renamed|typed|clicked|started)\b[^.\n]{0,90}"

    r"\b(?:file|folder|explorer|program|command|script|app|application|window)\b"

    r"|\b(?:opening|creating|saving|writing|launching|running)\b[^.\n]{0,90}"

    r"\b(?:now|for you)\b"

    r"|\bthe file is ready\b"

    r"|\bhas been (?:created|saved|opened|written)\b"

    r"|\byou should see\b",

    re.IGNORECASE,

)

NEGATED = (

    "did not", "didn't", "have not", "haven't", "cannot", "can't",

    "could not", "couldn't", "not able", "was not", "wasn't",

)



HONEST_ACTION_REPLY = (

    "I have not done that, so I cannot confirm it. No file or folder was "

    "created or opened by my last answer. Tell me the exact file name and "

    "folder, for example: create notes.txt in Documents."

)





def claims_unperformed_action(text):

    """True when a plain model answer claims a real computer action."""



    for sentence in re.split(r"(?<=[.!?])\s+", str(text or "")):

        lowered = sentence.lower()



        if any(phrase in lowered for phrase in NEGATED):

            continue



        if ACTION_CLAIM.search(sentence):

            return True



    return False





def default_language():

    """The configured reply language, or English when it is unknown."""



    code = str(Settings.DEFAULT_REPLY_LANGUAGE or "").lower()



    return code if code in SUPPORTED_LANGUAGES else "en"





class JARVIS:



    def __init__(

        self,

        files=None,

        folder_access=None,

        locations=None,

        clipboard=None,

        windows=None,

        system=None,

        web=None,

        weather=None,

        calendar=None,

        news=None,

        monitoring=None,

        tasks=None,

        launch=None,

        web_commands=None,

        projects=None,

        documents=None,

                librarian=None,
        reviewer=None,
        memory=None,
        tts_text=None,
        session_search=None,
        code_runner=None,
        scheduler=None,
        delegation=None,
        code=None,

        modifications=None,

        workflows=None,

        history=None,

        control=None,

        tools=None,

        model_info=None,

    ):



        self.llm = LLMClient()



        if files is not None:

            self.files = files

        elif Settings.FILE_MANAGEMENT_ENABLED:

            self.files = FileController(access_store=folder_access)

        else:

            self.files = None



        if locations is not None:

            self.locations = locations

        elif Settings.LOCATION_AGENT_ENABLED:

            self.locations = LocationAgent(folder_access=folder_access)

        else:

            self.locations = None



        if clipboard is not None:

            self.clipboard = clipboard

        elif Settings.CLIPBOARD_ENABLED:

            # Reuse the file manager (if any) so "save my clipboard" obeys

            # the same allowed folders as every other file command.

            self.clipboard = ClipboardController(

                files=getattr(self.files, "files", None)

            )

        else:

            self.clipboard = None



        if windows is not None:

            self.windows = windows

        elif Settings.WINDOW_MANAGEMENT_ENABLED:

            self.windows = WindowController()

        else:

            self.windows = None



        if system is not None:

            self.system = system

        elif Settings.SYSTEM_CONTROL_ENABLED:

            self.system = SystemController()

        else:

            self.system = None



        if news is not None:

            self.news = news

        elif Settings.NEWS_ENABLED:

            # Headlines are summarised by the same local model, but news

            # briefings never touch the conversation history.

            self.news = NewsController(

                service=NewsService(llm=self.llm)

            )

        else:

            self.news = None



        if monitoring is not None:

            self.monitoring = monitoring

        elif Settings.SYSTEM_MONITOR_ENABLED:

            # System readings are read-only and answered locally.

            self.monitoring = MonitorController()

        else:

            self.monitoring = None



        if launch is not None:

            self.launch = launch

        elif Settings.APPLICATION_LAUNCH_ENABLED:

            # Applications start only from the allowlist, never from text.

            self.launch = LaunchController()

        else:

            self.launch = None



        if web_commands is not None:

            self.web_commands = web_commands

        elif Settings.APPLICATION_LAUNCH_ENABLED:

            # Website and search commands reuse the application allowlist

            # for a named browser. No shell and no page-load claim.

            self.web_commands = WebsiteController(

                registry=getattr(self.launch, "registry", None)

            )

        else:

            self.web_commands = None



        if projects is not None:

            self.projects = projects

        elif Settings.PROJECT_ANALYSIS_ENABLED:

            # Project answers come from allowed folders only, read-only.

            self.projects = ProjectController(llm=self.llm)

        else:

            self.projects = None



        if documents is not None:

            self.documents = documents

        elif getattr(Settings, "DOCUMENT_ANALYSIS_ENABLED", False):

            self.documents = DocumentAgent()

        else:

            self.documents = None


        if librarian is not None:
            self.librarian = librarian
        elif getattr(Settings, "REPO_RESEARCH_ENABLED", False):
            self.librarian = LibrarianAgent(llm=self.llm)
        else:
            self.librarian = None

        if reviewer is not None:
            self.reviewer = reviewer
        elif getattr(Settings, "CODE_REVIEW_ENABLED", False):
            self.reviewer = CodeReviewerAgent(llm=self.llm)
        else:
            self.reviewer = None

        if memory is not None:
            self.memory = memory
        elif getattr(Settings, "MEMORY_ENABLED", False):
            self.memory = MemoryAgent()
        else:
            self.memory = None

        if tts_text is not None:
            self.tts_text = tts_text
        elif getattr(Settings, "TTS_TEXT_ENABLED", False):
            self.tts_text = TtsTextAgent()
        else:
            self.tts_text = None

        if session_search is not None:
            self.session_search = session_search
        elif getattr(Settings, "SESSION_SEARCH_ENABLED", False):
            self.session_search = SessionSearchAgent()
        else:
            self.session_search = None

        if code_runner is not None:
            self.code_runner = code_runner
        elif getattr(Settings, "CODE_RUNNER_ENABLED", False):
            self.code_runner = CodeRunnerAgent()
        else:
            self.code_runner = None

        if scheduler is not None:
            self.scheduler = scheduler
        elif getattr(Settings, "SCHEDULER_ENABLED", False):
            self.scheduler = SchedulerAgent()
            try:
                self.scheduler.start()
            except Exception:
                pass
        else:
            self.scheduler = None

        if getattr(self, "app_discovery", None) is None:
            self.app_discovery = AppDiscoveryAgent()
            try:
                self.app_discovery.start()
            except Exception:
                pass
        self.app_discovery_agent = self.app_discovery
        self.application_discovery = self.app_discovery
        self.applications_agent = self.app_discovery

        if delegation is not None:
            self.delegation = delegation
        elif getattr(Settings, "DELEGATION_ENABLED", False):
            dispatch = {}
            if getattr(self, "documents", None) is not None:
                dispatch["documents"] = self.documents
            if getattr(self, "librarian", None) is not None:
                dispatch["librarian"] = self.librarian
            if getattr(self, "reviewer", None) is not None:
                dispatch["reviewer"] = self.reviewer
            if getattr(self, "memory", None) is not None:
                dispatch["memory"] = self.memory
            if getattr(self, "session_search", None) is not None:
                dispatch["session_search"] = self.session_search
            if getattr(self, "code_runner", None) is not None:
                dispatch["code_runner"] = self.code_runner
            if getattr(self, "tts_text", None) is not None:
                dispatch["tts_text"] = self.tts_text
            if getattr(self, "scheduler", None) is not None:
                dispatch["scheduler"] = self.scheduler
            if getattr(self, "app_discovery", None) is not None:
                dispatch["app_discovery"] = self.app_discovery
            self.delegation = DelegationAgent(llm=self.llm, agents=dispatch)
        else:
            self.delegation = None





        if code is not None:

            self.code = code

        elif Settings.CODE_GENERATION_ENABLED:

            # Generated code is shown for review; nothing is written or run.

            self.code = CodeController(llm=self.llm)

        else:

            self.code = None



        if workflows is not None:

            self.workflows = workflows

        elif Settings.WORKFLOW_ENABLED:

            # A workflow plans the stages and stops for approval.

            self.workflows = WorkflowController(llm=self.llm)

        else:

            self.workflows = None



        if history is not None:

            self.history = history

        elif Settings.DEVELOPMENT_MEMORY_ENABLED:

            # Development task memory only; chat memory is a later phase.

            self.history = HistoryController(

                engine=getattr(self.workflows, "engine", None)

            )

        else:

            self.history = None



        self._tool_system_injected = tools is not None
        self.mcp_host = None
        self.mcp_error = ""

        if tools is not None:

            self.tool_system = tools

        elif Settings.TOOL_SYSTEM_ENABLED:

            # One registry and executor for typed and spoken requests. The

            # mouse and keyboard tools are real; the master switch decides

            # whether they exist at all.

            registry = ToolRegistry()

            self.mouse_control = None

            self.keyboard_control = None

            self.screen_capture = None

            self.ocr_engine = None



            self.app_focus = None



            if Settings.COMPUTER_CONTROL_ENABLED:

                self.mouse_control = MouseControl()

                self.keyboard_control = KeyboardControl()

                build_mouse_keyboard_registry(

                    registry,

                    mouse=self.mouse_control,

                    keyboard=self.keyboard_control,

                )



                # Typing in an application needs a verified target window.

                self.app_focus = AppFocus()

                build_application_registry(

                    registry,

                    focus=self.app_focus,

                    keyboard=self.keyboard_control,

                )



            if Settings.SCREEN_CAPTURE_ENABLED:

                self.screen_capture = ScreenCapture()

                self.ocr_engine = OcrEngine()

                self.vision = None

                try:

                    from app.vision import ScreenVisionService



                    self.vision = ScreenVisionService(

                        screen=self.screen_capture,

                        ocr=self.ocr_engine,

                    )

                except Exception:

                    self.vision = None

                build_screen_registry(

                    registry,

                    screen=self.screen_capture,

                    ocr=self.ocr_engine,

                    vision=self.vision,

                )



            if Settings.COMPUTER_CONTROL_ENABLED:

                # Combined structural (UI Automation) and raw-input desktop

                # controller. UI Automation loads lazily on first use.

                self.computer_use = ComputerUseAgent(

                    focus=self.app_focus,

                    mouse=self.mouse_control,

                    keyboard=self.keyboard_control,

                    clipboard=getattr(

                        getattr(self, "clipboard", None), "clipboard", None

                    ),

                    llm=self.llm,

                )

                if Settings.SCREEN_CAPTURE_ENABLED:

                    self.computer_use.screen = self.screen_capture

                    self.computer_use.ocr = self.ocr_engine

                    self.computer_use.vision = self.vision

                build_computer_use_registry(

                    registry, agent=self.computer_use

                )



            if Settings.APPLICATION_LAUNCH_ENABLED:

                # The model may open an allowlisted app or a safe web

                # address. It builds the URL itself, so no pattern in

                # Python has to understand the request.

                build_action_registry(

                    registry,

                    browser_launcher=getattr(

                        getattr(self, "web_commands", None),

                        "launcher",

                        None,

                    ),

                    app_launcher=getattr(

                        getattr(self, "launch", None), "launcher", None

                    ),

                )



            self.weather_service = None



            if Settings.WEATHER_ENABLED:

                self.weather_service = WeatherService()

                build_weather_registry(

                    registry, service=self.weather_service

                )



            self.calendar_service = None



            if Settings.CALENDAR_ENABLED:

                self.calendar_service = CalendarService()

                build_calendar_registry(

                    registry, service=self.calendar_service

                )



            if Settings.FILE_MANAGEMENT_ENABLED:

                file_manager = getattr(

                    getattr(self, "files", None), "files", None

                )



                if file_manager is not None:

                    build_file_registry(registry, manager=file_manager)



            self.web_service = None



            if Settings.WEB_SEARCH_ENABLED:

                self.web_service = WebSearchService(llm=self.llm)

                build_web_registry(

                    registry,

                    service=self.web_service,

                    llm=self.llm,

                )



            # The model sees every registered tool. A short exact command

            # can still be answered by a local controller first, but no

            # sentence pattern decides the steps of a human-like task.

            # MCP tools are the standard hands. The model sees their real

            # schemas. A closed server is reported, never hidden.

            self.mcp_host = None

            if Settings.MCP_ENABLED:

                try:

                    servers = load_mcp_servers(

                        startup_timeout=Settings.MCP_START_TIMEOUT,

                        call_timeout=Settings.MCP_CALL_TIMEOUT,

                    )

                    self.mcp_host = McpHost(servers, enabled=True).start()

                    build_mcp_registry(

                        registry,

                        self.mcp_host,

                        confirm_all=Settings.MCP_CONFIRM_ALL_TOOLS,

                    )

                except Exception as error:  # noqa: BLE001 - keep the app usable

                    self.mcp_host = None

                    self.mcp_error = str(error)

            self.tool_system = ToolPipeline(

                llm=self.llm,

                registry=registry,

                gate=tools_gate,

            )

        else:

            self.tool_system = None



        # Plan-first tasks use the same registry and executor as every

        # other tool call. The planner only builds a plan from registered

        # tools; it cannot add a new action.

        self.planner = None



        if Settings.TASK_PLANNING_ENABLED:

            plan_registry = getattr(self.tool_system, "registry", None)

            plan_executor = getattr(self.tool_system, "executor", None)



            if plan_registry is not None and plan_executor is not None:

                self.planner = TaskPlanner(

                    llm=self.llm,

                    registry=plan_registry,

                    executor=plan_executor,

                )



        if control is not None:

            self.control = control

        elif Settings.COMPUTER_CONTROL_ENABLED:

            # Direct commands run through the same executor as model-chosen

            # tools. The screen reader stays local.

            self.control = ControlController(

                llm=self.llm,

                mouse=getattr(self, "mouse_control", None),

                keyboard=getattr(self, "keyboard_control", None),

                screen=getattr(self, "screen_capture", None),

                ocr=getattr(self, "ocr_engine", None),

                executor=getattr(self.tool_system, "executor", None),

            )

        else:

            self.control = None



        if calendar is not None:

            self.calendar = calendar

        elif Settings.CALENDAR_ENABLED:

            self.calendar = CalendarController(

                service=getattr(self, "calendar_service", None)

                or CalendarService(),

                executor=getattr(self.tool_system, "executor", None),

            )

        else:

            self.calendar = None



        if weather is not None:

            self.weather = weather

        elif Settings.WEATHER_ENABLED:

            # The weather controller uses the same service and executor as

            # the weather tools, so a direct question runs the tool too.

            self.weather = WeatherController(

                service=getattr(self, "weather_service", None),

                executor=getattr(self.tool_system, "executor", None),

            )

        else:

            self.weather = None



        if web is not None:

            self.web = web

        elif Settings.WEB_SEARCH_ENABLED:

            # Web answers are summarised by the same local LM Studio model,

            # but they never touch the conversation history. A direct

            # search runs the search_web tool when the registry has it.

            self.web = WebController(

                service=getattr(self, "web_service", None)

                or WebSearchService(llm=self.llm),

                executor=getattr(self.tool_system, "executor", None),

            )

        else:

            self.web = None



        if modifications is not None:

            self.modifications = modifications

        elif Settings.MODIFICATION_ENABLED:

            # Changes need an explicit approval and always make a backup.

            self.modifications = ModificationController(llm=self.llm)

        else:

            self.modifications = None



        if tasks is not None:

            self.tasks = tasks

        elif Settings.TASK_EXECUTION_ENABLED:

            # Natural-language tasks use a fixed allowlist of actions.

            self.tasks = TaskController(

                llm=self.llm,

                files=self.files,

                clipboard=self.clipboard,

                windows=self.windows,

                system=self.system,

                monitoring=self.monitoring,

            )

        else:

            self.tasks = None



        # Model identity answers come from the real configuration.

        self.model_info = (

            model_info if model_info is not None else ModelController()

        )



        # The last absolute path the user named. A follow-up such as

        # "open that folder" uses it without asking the model.

        self._last_path = None



        # The reply language follows the latest message. The history itself

        # is kept, so a language switch does not lose the conversation.

        self.language = default_language()



        self.conversation = [

            {

                "role": "system",

                "content": system_prompt(self.language),

            }

        ]



    def ask(self, message, on_chunk=None, should_stop=None, turn_id=None):

        """One turn. Every reply is kept in the same conversation history.



        on_chunk(full_text_so_far) and should_stop() are only used by

        the final model answer. Local controllers and tools answer in

        one shot, as before. Text is plain here; windows render it.

        """



        from tools.lifecycle import new_turn_id

        turn_id = str(turn_id or new_turn_id())
        self.current_turn_id = turn_id
        self.last_execution = None
        self.last_reply_was_local = False
        self._remember_path(message)

        before = len(self.conversation)

        reply = self._ask(
            message,
            on_chunk=on_chunk,
            should_stop=should_stop,
            turn_id=turn_id,
        )
        self.last_reply_was_local = bool(
            len(self.conversation) == before
            and str(reply or "").strip()
            and str(reply).strip() != CLARIFICATION_MESSAGE
        )
        for _owner in (
            getattr(self, "control", None),
            getattr(self, "tool_system", None),
        ):
            _execution = (
                getattr(_owner, "last_execution", None)
                if _owner is not None
                else None
            )
            if (
                _execution is not None
                and getattr(_execution, "turn_id", "") == turn_id
            ):
                self.last_execution = _execution
                break



        if (

            len(self.conversation) == before

            and str(reply or "").strip()

            and str(reply).strip() != CLARIFICATION_MESSAGE

        ):

            # A local controller answered. Its turn is still part of the

            # conversation, so a follow-up can use it. A language check

            # question is not a real answer, so it is not kept.

            self.conversation.append({

                "role": "user",

                "content": str(message),

            })

            self.conversation.append({

                "role": "assistant",

                "content": str(reply),

            })

            self._trim_conversation()



        return reply



    def _trim_conversation(self):

        """Keep the system message and the most recent turns."""



        limit = int(getattr(Settings, "CHAT_HISTORY_MESSAGES", 40))



        if len(self.conversation) > limit + 1:

            self.conversation = [self.conversation[0]] + self.conversation[-limit:]



    def _ask(self, message, on_chunk=None, should_stop=None, turn_id=None):
        self.current_turn_id = str(
            turn_id or getattr(self, "current_turn_id", "") or ""
        )
        # A test or a caller may replace the language model after JARVIS
        # was built. The tool chooser must use the same live client.
        if (
            getattr(self, "tool_system", None) is not None
            and not getattr(self, "_tool_system_injected", False)
        ):
            self.tool_system.llm = self.llm
            _selector = getattr(self.tool_system, "selector", None)

            if _selector is not None:
                _selector.llm = self.llm

        for _owner in (
            getattr(self, "control", None),
            getattr(self, "tool_system", None),
        ):
            if _owner is not None:
                _owner.current_turn_id = self.current_turn_id

        # When an MCP server is connected, its tools are the hands. The
        # old app, browser and folder parsers no longer answer those
        # requests; the model chooses an MCP tool instead.
        mcp_ready = bool(
            getattr(self, "mcp_host", None) is not None
            and getattr(self.mcp_host, "sessions", None)
            and getattr(self.mcp_host, "tools", None)
        )



        # A development workflow plans the whole task and stops for

        # approval. It runs first so "run the tests" is not taken for an

        # application launch.

        if getattr(self, "workflows", None) is not None:

            workflow_reply = self.workflows.handle(message)



            if workflow_reply is not None:

                return workflow_reply



        # Questions about saved development work come from the task history.

        if getattr(self, "history", None) is not None:

            history_reply = self.history.handle(message)



            if history_reply is not None:

                return history_reply



        # Mouse, keyboard and screen commands run real Windows actions.

        # A direct rule runs first; a loose request may use the local model

        # to choose one registered tool.

        if getattr(self, "control", None) is not None:

            control_reply = self.control.handle(message)



            if control_reply is not None:

                return control_reply



        # A request with two or more actions joined by "then" becomes

        # one checked plan. Each step runs through the normal executor.

        if getattr(self, "planner", None) is not None:

            plan_reply = self.planner.handle(

                message, should_stop=should_stop

            )



            if plan_reply is not None:

                return plan_reply



        # Clipboard commands are answered locally and never reach the LLM,

        # so clipboard text is never sent to the language model by itself.

        if self.clipboard is not None:

            clipboard_reply = self.clipboard.handle(message)



            if clipboard_reply is not None:

                return clipboard_reply



        # Volume and brightness commands are answered locally as well.

        if self.system is not None:

            system_reply = self.system.handle(message)



            if system_reply is not None:

                return system_reply



        # Focus and switch commands must use the window that is already

        # open, before the launcher treats the name as a new program.

        if self.windows is not None:

            window_reply = self.windows.handle(message)



            if window_reply is not None:

                return window_reply



        # Website and search commands run before the application launcher,

        # so "open YouTube in Brave Browser" is not one application name.

        if (
            getattr(self, "web_commands", None) is not None
            and not mcp_ready
        ):

            web_command_reply = self.web_commands.handle(message)



            if web_command_reply is not None:

                return web_command_reply



        # "open notepad" style commands start an allowlisted program.

        if getattr(self, "launch", None) is not None and not mcp_ready:

            launch_reply = self.launch.handle(message)



            if launch_reply is not None:

                return launch_reply



        # Project questions only read files inside the allowed folders.

        if getattr(self, "projects", None) is not None:

            project_reply = self.projects.handle(message)



            if project_reply is not None:

                return project_reply



        # A request that creates or writes a file must use the file tools

        # before the code modifier, which only edits existing files.

        # A Code Studio Ask JARVIS question is not a file request: file

        # words inside the shown file must not open the tool chooser, so

        # the question goes to the model in one call.

        if (

            getattr(self, "tool_system", None) is not None

            and not is_code_studio_question(message)

            and looks_like_file_request(message)

        ):

            file_tools_reply = self.tool_system.handle(

                message, history=self.conversation[1:]

            )



            if file_tools_reply is not None:

                return file_tools_reply



        # A change to an existing file goes through the approval flow.

        # It runs before code generation, because "create a new file"

        # would otherwise look like a code request.

        if getattr(self, "modifications", None) is not None:

            modification_reply = self.modifications.handle(message)



            if modification_reply is not None:

                return modification_reply



        # "Create a Python calculator" asks for code, not for a task.

        if getattr(self, "code", None) is not None:

            code_reply = self.code.handle(message)



            if code_reply is not None:

                return code_reply



        # System readings are read-only and never reach the LLM.

        if self.monitoring is not None:

            monitor_reply = self.monitoring.handle(message)



            if monitor_reply is not None:

                return monitor_reply



        # "Which model are you using?" reads the real configuration.

        if getattr(self, "model_info", None) is not None:

            model_reply = self.model_info.handle(message)



            if model_reply is not None:

                return model_reply



        # Calendar answers are built from the local calendar file only.

        if getattr(self, "calendar", None) is not None:

            calendar_reply = self.calendar.handle(message)



            if calendar_reply is not None:

                return calendar_reply



        # Weather and news answers are built from retrieved data only.

        if self.weather is not None:

            weather_reply = self.weather.handle(message)



            if weather_reply is not None:

                return weather_reply



        if self.news is not None:

            news_reply = self.news.handle(message)



            if news_reply is not None:

                return news_reply



        # Web searches are handled before file commands, because

        # "search the web for ..." also starts with "search".

        if self.web is not None:

            web_reply = self.web.handle(message)



            if web_reply is not None:

                return web_reply



        # The model is the brain for a human-like task. It sees every

        # registered tool, understands any wording itself, and chooses the

        # steps. Exact local commands above stay fast; a compound or unknown

        # request reaches this path instead of a pattern guess.

        if (

            getattr(self, "tool_system", None) is not None

            and not is_code_studio_question(message)

        ):

            tools_reply = self.tool_system.handle(

                message, history=self.conversation[1:]

            )



            if tools_reply is not None:

                return tools_reply



        # Folder-location requests always ask for permission first.

        # A Code Studio Ask JARVIS question names the project path in its

        # context header; that path is context, not a folder request.

        if (
            self.locations is not None
            and not mcp_ready
            and not is_code_studio_question(message)
        ):

            location_reply = self.locations.handle(message)



            if location_reply is not None:

                return location_reply



        # "open that folder" uses the path the user named last. This runs

        # before the parser, which cannot resolve the word "that".

        folder_reply = self._open_recent_folder(message)



        if folder_reply is not None:

            return folder_reply



        # File commands are answered locally and never reach the LLM.

        if self.files is not None and not mcp_ready:

            file_reply = self.files.handle(message)



            if file_reply is not None:

                return file_reply



        # File analysis (PDF, images, Office, archives, audio, text).

        if getattr(self, "documents", None) is not None:

            document_reply = self.documents.handle(message)



            if document_reply is not None:

                return document_reply



        # Repository research (clone a public GitHub repo, answer questions).

        if getattr(self, "librarian", None) is not None:

            librarian_reply = self.librarian.handle(message)



            if librarian_reply is not None:
                return librarian_reply

        # Code review (files, folders, or git diff).
        if getattr(self, "reviewer", None) is not None:
            reviewer_reply = self.reviewer.handle(message)

            if reviewer_reply is not None:
                return reviewer_reply

        # Persistent memory (remember / recall / forget).
        if getattr(self, "memory", None) is not None:
            memory_reply = self.memory.handle(message)

            if memory_reply is not None:
                return memory_reply

        # Speech text normalization (clean text for TTS).
        if getattr(self, "tts_text", None) is not None:
            tts_reply = self.tts_text.handle(message)

            if tts_reply is not None:
                return tts_reply

        # Search past conversations.
        if getattr(self, "session_search", None) is not None:
            session_reply = self.session_search.handle(message)

            if session_reply is not None:
                return session_reply

        # Run short Python snippets.
        if getattr(self, "code_runner", None) is not None:
            runner_reply = self.code_runner.handle(message)

            if runner_reply is not None:
                return runner_reply

        # Schedule reminders and recurring tasks.
        if getattr(self, "scheduler", None) is not None:
            scheduler_reply = self.scheduler.handle(message)

            if scheduler_reply is not None:
                return scheduler_reply

        # Delegate complex requests to several agents in parallel.
        if getattr(self, "delegation", None) is not None:
            delegation_reply = self.delegation.handle(message)

            if delegation_reply is not None:
                return delegation_reply




        # Natural-language tasks are understood by the local model, then run

        # through a fixed allowlist of existing actions.

        if self.tasks is not None:

            task_reply = self.tasks.handle(message)



            if task_reply is not None:

                return task_reply



        detection = detect_language(message)



        if detection.needs_clarification and Settings.LANGUAGE_ASK_WHEN_UNSURE:

            return CLARIFICATION_MESSAGE



        if Settings.LANGUAGE_AUTO_DETECT:

            self.language = detection.language

        else:

            self.language = default_language()



        # The system message is rebuilt for the new reply language; the

        # earlier messages stay exactly as they were.

        self.conversation[0] = {

            "role": "system",

            "content": system_prompt(self.language),

        }



        self.conversation.append({

            "role": "user",

            "content": message

        })



        try:



            if (

                getattr(Settings, "LLM_STREAMING", True)

                and on_chunk is not None

                and hasattr(self.llm, "generate_stream")

            ):

                def _forward(piece, full):

                    on_chunk(full)



                response = str(

                    self.llm.generate_stream(

                        self.conversation,

                        on_chunk=_forward,

                        should_stop=should_stop,

                    ) or ""

                )

            else:

                response = str(self.llm.generate(self.conversation) or "")



            # This branch did not run a tool or a computer controller. A

            # sentence that says a file or folder action happened is false,

            # so replace it with an honest answer.

            if claims_unperformed_action(response):

                response = HONEST_ACTION_REPLY



            self.conversation.append({

                "role": "assistant",

                "content": response

            })

            self._trim_conversation()



            return response



        except Exception:



            self.conversation.pop()



            raise



    def _remember_path(self, message):

        """Keep the last absolute path the user typed."""



        matches = WINDOWS_PATH.findall(str(message or ""))



        if not matches:

            return



        candidate = matches[-1].rstrip(".,;:!?*`'\")]}>")



        if candidate:

            self._last_path = candidate



    def _recent_path(self):

        """The last path from a user message, or None."""



        if self._last_path:

            return self._last_path



        for item in reversed(list(self.conversation[1:])):

            if item.get("role") != "user":

                continue



            matches = WINDOWS_PATH.findall(str(item.get("content", "")))



            if matches:

                self._last_path = matches[-1].rstrip(".,;:!?*`'\")]}>")

                return self._last_path



        return None



    def _open_recent_folder(self, message):

        """Open the folder the user just called "that folder"."""



        text = " ".join(str(message or "").split())



        if not FOLLOW_FOLDER.match(text):

            return None



        path = self._recent_path()



        if not path:

            return None



        target = Path(path).expanduser()



        if not target.exists():

            return f"I did not open it: {path} does not exist."



        if not target.is_dir():

            return f"I did not open it: {path} is a file, not a folder."



        manager = getattr(self.files, "files", None)



        if manager is None:

            return None



        try:

            result = manager.open(target)

        except FileAccessError as error:

            return f"I did not open it. {error}"

        except OSError:

            return "I did not open it. Windows refused the request."



        return result.message



    def reset(self):



        self._last_path = None

        self.language = default_language()

        # Privacy: forget any held screenshot and delete its temp file.

        vision = getattr(self, "vision", None)

        if vision is not None:

            try:

                vision.discard_current(keep_file=False)

            except Exception:

                pass



        self.conversation = [

            {

                "role": "system",

                "content": system_prompt(self.language),

            }

        ]





if __name__ == "__main__":



    jarvis = JARVIS(folder_access=FolderAccessStore())



    print("JARVIS AI is ready!")



    while True:



        user_input = input("\nYou: ")



        if user_input.lower().strip() in [

            "exit", "quit", "shutdown"

        ]:

            print("JARVIS: Goodbye!")

            break



        response = jarvis.ask(user_input)



        print("\nJARVIS:", response)

