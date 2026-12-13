"""Compatibility shim. The implementation lives in agents.document_agent."""

from agents.document_agent import (
    DocumentAgent,
    FileAnalysisAgent,
    FileReaderAgent,
    DocumentReaderAgent,
    FileAnalyserAgent,
    AnalysisAgent,
    ReaderAgent,
)

__all__ = [
    "DocumentAgent",
    "FileAnalysisAgent",
    "FileReaderAgent",
    "DocumentReaderAgent",
    "FileAnalyserAgent",
    "AnalysisAgent",
    "ReaderAgent",
]