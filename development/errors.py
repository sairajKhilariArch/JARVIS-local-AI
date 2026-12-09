"""Errors raised by the project understanding engine."""


class ProjectError(Exception):
    """A project cannot be read, or the request is outside the rules."""


class ModificationError(ProjectError):
    """A code change cannot be proposed, applied or rolled back safely."""


class StaleProposalError(ModificationError):
    """The file changed after the proposal was made."""


class WorkflowError(ProjectError):
    """A development workflow cannot be planned or continued."""


class ValidationError(ProjectError):
    """Code cannot be validated or tested safely."""


class SandboxUnavailable(ValidationError):
    """No safe sandbox is available, so tests cannot run."""


class HistoryError(ProjectError):
    """The development history cannot be read or written."""
