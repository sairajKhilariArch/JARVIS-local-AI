"""Agents that live in their own modules and can be registered."""

from agents.base import Agent
from agents.code_reviewer_agent import (
    CodeReviewAgent,
    CodeReviewerAgent,
    ReviewAgent,
    ReviewerAgent,
)
from agents.delegation_agent import (
    DelegationAgent,
    ParallelAgent,
    SubagentAgent,
    TaskDelegationAgent,
)
from agents.code_runner_agent import (
    CodeExecutionAgent,
    CodeRunnerAgent,
    ExecuteCodeAgent,
    PythonRunnerAgent,
)
from agents.document_agent import (
    AnalysisAgent,
    DocumentAgent,
    DocumentAnalyzer,
    DocumentAnalyzerAgent,
    DocumentReader,
    DocumentReaderAgent,
    FileAnalysisAgent,
    FileAnalyzer,
    FileAnalyzerAgent,
    FileAnalyserAgent,
    FileReader,
    FileReaderAgent,
    PdfAgent,
    PdfReader,
    ReaderAgent,
)
from agents.file_agent import FileAgent
from agents.memory_agent import (
    HermesMemoryAgent,
    MemoryAgent,
    PersistentMemoryAgent,
)
from agents.scheduler_agent import (
    CronAgent,
    CronJobAgent,
    ReminderAgent,
    SchedulerAgent,
    TaskSchedulerAgent,
)
from agents.session_search_agent import (
    ConversationSearchAgent,
    HistorySearchAgent,
    PastChatAgent,
    SessionSearchAgent,
)
from agents.tts_text_agent import (
    SpeechTextAgent,
    TtsAgent,
    TtsTextAgent,
    VoiceTextAgent,
)
from agents.librarian_agent import (
    GitHubAgent,
    LibrarianAgent,
    RepoAgent,
    RepoResearcherAgent,
)
from agents.location_agent import LocationAgent
from agents.app_discovery_agent import (
    AppDiscoveryAgent,
    ApplicationDiscoveryAgent,
)
from agents.registry import AGENT_CLASSES, build_agents, get_agent

__all__ = [
    "Agent",
    "AnalysisAgent",
    "CodeExecutionAgent",
    "CodeReviewAgent",
    "CodeReviewerAgent",
    "DelegationAgent",
    "ParallelAgent",
    "SubagentAgent",
    "TaskDelegationAgent",
    "CodeRunnerAgent",
    "ExecuteCodeAgent",
    "PythonRunnerAgent",
    "DocumentAgent",
    "DocumentAnalyzer",
    "DocumentAnalyzerAgent",
    "DocumentReader",
    "DocumentReaderAgent",
    "FileAnalysisAgent",
    "FileAnalyzer",
    "FileAnalyzerAgent",
    "FileAnalyserAgent",
    "FileAgent",
    "FileReader",
    "FileReaderAgent",
    "GitHubAgent",
    "HermesMemoryAgent",
    "LibrarianAgent",
    "LocationAgent",
    "MemoryAgent",
    "PersistentMemoryAgent",
    "PdfAgent",
    "PdfReader",
    "ReaderAgent",
    "ReviewAgent",
    "ReviewerAgent",
    "SpeechTextAgent",
    "TtsAgent",
    "TtsTextAgent",
    "VoiceTextAgent",
    "RepoAgent",
    "RepoResearcherAgent",
    "ReminderAgent",
    "SchedulerAgent",
    "CronAgent",
    "CronJobAgent",
    "TaskSchedulerAgent",
    "AppDiscoveryAgent",
    "ApplicationDiscoveryAgent",
    "SessionSearchAgent",
    "ConversationSearchAgent",
    "HistorySearchAgent",
    "PastChatAgent",
    "AGENT_CLASSES",
    "build_agents",
    "get_agent",
]