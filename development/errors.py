"""Errors raised by the project understanding engine."""


class ProjectError(Exception):
    """A project cannot be read, or the request is outside the rules."""


class ModificationError(ProjectError):
    """A code change cannot be proposed, applied or rolled back safely."""


class StaleProposalError(ModificationError):
    """The file changed after the proposal was made."""
