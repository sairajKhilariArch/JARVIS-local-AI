"""
A code modification proposal.

A proposal holds the original text, the proposed text and the diff between
them. Creating one changes nothing on disk.
"""

import difflib
import hashlib
from dataclasses import dataclass, field


def fingerprint(text):
    """A short hash of one file's text."""

    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()


@dataclass
class ModificationProposal:
    id: str
    project: str
    location: str
    relative_path: str
    instruction: str
    original: str
    proposed: str
    reason: str = ""
    explanation: str = ""
    impact: str = ""
    risks: tuple = field(default_factory=tuple)
    created_at: float = 0.0
    critical: bool = False
    creation: bool = False

    @property
    def absolute_path(self):
        from pathlib import Path

        return Path(self.location) / self.relative_path

    @property
    def original_fingerprint(self):
        return fingerprint(self.original)

    def diff(self, context=3):
        """A unified diff from the original text to the proposed text."""

        before = self.original.splitlines(keepends=True)
        after = self.proposed.splitlines(keepends=True)

        if not before:
            before = []

        lines = difflib.unified_diff(
            before,
            after,
            fromfile=f"a/{self.relative_path}",
            tofile=f"b/{self.relative_path}",
            n=context,
        )

        text = ""

        for line in lines:
            if line.endswith("\n"):
                text += line
            else:
                text += line + "\n"

        return text.rstrip("\n")

    def to_text(self):
        """The full review text: facts, diff and the approval hint."""

        added, removed = self.change_counts()

        lines = [
            f"Proposal {self.id} for {self.project}/{self.relative_path}",
            f"Request: {self.instruction}",
            f"Reason: {self.reason or 'not given'}",
            f"Explanation: {self.explanation or 'not given'}",
            f"Expected impact: {self.impact or 'not stated'}",
            "Risks: " + ("; ".join(self.risks) or "none stated"),
            f"Change size: {added} lines added, {removed} lines removed",
        ]

        if self.creation:
            lines.append("This proposal creates a new file.")

        if self.critical:
            lines.append(
                "This is a critical file. To write it, the approval must "
                "include the word 'confirm'."
            )

        lines.append("")
        lines.append("--- diff ---")
        lines.append(self.diff() or "(no text changes)")
        lines.append("--- end of diff ---")
        lines.append("")
        lines.append(
            f"Nothing has been written. Say 'apply' to write proposal "
            f"{self.id}, 'reject' to discard it, or 'revise: ...' to ask "
            "for a different change."
        )

        return "\n".join(lines)

    def change_counts(self):
        added = 0
        removed = 0

        for line in self.diff().splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1

        return added, removed

    def stale(self, current_text):
        """True when the file no longer matches the proposal."""

        return fingerprint(current_text) != self.original_fingerprint
