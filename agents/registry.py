"""Registry of the agents JARVIS can run."""

from agents.document_agent import DocumentAgent
from agents.file_agent import FileAgent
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


AGENT_CLASSES = {
    "file": FileAgent,
    "location": LocationAgent,
    "app_discovery": AppDiscoveryAgent,
    "application_discovery": AppDiscoveryAgent,
    "app_search": AppDiscoveryAgent,
    "discover_apps": AppDiscoveryAgent,
    "app_discovery_agent": AppDiscoveryAgent,
    "application_discovery_agent": AppDiscoveryAgent,
    "apps": AppDiscoveryAgent,
    "installed_apps": AppDiscoveryAgent,
    "installed_applications": AppDiscoveryAgent,
    "document": DocumentAgent,
    "documents": DocumentAgent,
    "document_analyzer": DocumentAgent,
    "document_reader": DocumentAgent,
    "file_analysis": DocumentAgent,
    "file_analyzer": DocumentAgent,
    "file_reader": DocumentAgent,
    "analyzer": DocumentAgent,
    "analysis": DocumentAgent,
    "reader": DocumentAgent,
    "pdf": DocumentAgent,
    "librarian": LibrarianAgent,
    "repo": LibrarianAgent,
    "github": LibrarianAgent,
    "repository": LibrarianAgent,
    "memory": MemoryAgent,
    "persistent_memory": MemoryAgent,
    "hermes_memory": MemoryAgent,
    "tts_text": TtsTextAgent,
    "speech_text": TtsTextAgent,
    "voice_text": TtsTextAgent,
    "session_search": SessionSearchAgent,
    "history_search": SessionSearchAgent,
    "past_chats": SessionSearchAgent,
    "conversation_search": SessionSearchAgent,
    "scheduler": SchedulerAgent,
    "cron": SchedulerAgent,
    "cronjob": SchedulerAgent,
    "reminders": SchedulerAgent,
    "code_runner": CodeRunnerAgent,
    "execute_code": CodeRunnerAgent,
    "python_runner": CodeRunnerAgent,
    "code_execution": CodeRunnerAgent,
    "delegation": DelegationAgent,
    "delegate": DelegationAgent,
    "subagent": DelegationAgent,
    "parallel": DelegationAgent,
    "reviewer": CodeReviewerAgent,
    "code_reviewer": CodeReviewerAgent,
    "code-reviewer": CodeReviewerAgent,
    "review": CodeReviewerAgent,
}


def build_agents(manager=None):
    """Build one instance per registered agent."""

    return {
        name: agent_class(manager=manager)
        for name, agent_class in AGENT_CLASSES.items()
    }


def get_agent(name, manager=None):
    """Build one named agent, or raise KeyError when it is unknown."""

    try:
        agent_class = AGENT_CLASSES[name]
    except KeyError:
        raise KeyError(f"Unknown agent: {name}") from None

    return agent_class(manager=manager)