"""Agents that live in their own modules and can be registered."""

from agents.base import Agent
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
from agents.librarian_agent import (
    GitHubAgent,
    LibrarianAgent,
    RepoAgent,
    RepoResearcherAgent,
)
from agents.location_agent import LocationAgent
from agents.registry import AGENT_CLASSES, build_agents, get_agent

__all__ = [
    "Agent",
    "AnalysisAgent",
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
    "LibrarianAgent",
    "LocationAgent",
    "PdfAgent",
    "PdfReader",
    "ReaderAgent",
    "RepoAgent",
    "RepoResearcherAgent",
    "AGENT_CLASSES",
    "build_agents",
    "get_agent",
]