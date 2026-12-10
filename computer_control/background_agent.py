"""Compatibility import path; the file agent lives in agents/file_agent.py."""

from agents.file_agent import FileAgent as BackgroundAgent

__all__ = ["BackgroundAgent"]