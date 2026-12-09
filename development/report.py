"""
The structured project report and its two text forms.
"""

from dataclasses import dataclass, field


@dataclass
class ProjectReport:
    name: str
    location: str
    languages: dict
    frameworks: tuple
    important_directories: tuple
    entry_points: tuple
    configuration_files: tuple
    dependency_files: tuple
    documentation_files: tuple
    purpose: str
    tree: str
    file_count: int
    code_file_count: int
    total_lines: int
    relationships: tuple = field(default_factory=tuple)
    skipped_secrets: int = 0
    skipped_large: int = 0
    truncated: bool = False

    # ------------------------------------------------------------------

    def to_dict(self):
        return {
            "name": self.name,
            "location": self.location,
            "languages": dict(self.languages),
            "frameworks": list(self.frameworks),
            "important_directories": list(self.important_directories),
            "entry_points": list(self.entry_points),
            "configuration_files": list(self.configuration_files),
            "dependency_files": list(self.dependency_files),
            "documentation_files": list(self.documentation_files),
            "purpose": self.purpose,
            "file_count": self.file_count,
            "code_file_count": self.code_file_count,
            "total_lines": self.total_lines,
            "relationships": list(self.relationships),
            "skipped_secrets": self.skipped_secrets,
            "skipped_large": self.skipped_large,
            "truncated": self.truncated,
        }

    def to_text(self):
        """A spoken-style report for the console or for the speaker."""

        lines = [
            f"Project: {self.name}",
            f"Location: {self.location}",
            "Languages: " + (
                ", ".join(
                    f"{name} ({count} files)"
                    for name, count in self.languages.items()
                ) or "none found"
            ),
            "Frameworks and libraries: " + (
                ", ".join(self.frameworks) or "none detected"
            ),
            "Main entry points: " + (
                ", ".join(self.entry_points) or "none found"
            ),
            "Configuration files: " + (
                ", ".join(self.configuration_files) or "none found"
            ),
            "Dependency files: " + (
                ", ".join(self.dependency_files) or "none found"
            ),
            "Documentation files: " + (
                ", ".join(self.documentation_files) or "none found"
            ),
            f"Size: {self.file_count} files, {self.code_file_count} source "
            f"files, about {self.total_lines} lines",
        ]

        if self.important_directories:
            lines.append(
                "Important folders: " + ", ".join(self.important_directories)
            )

        if self.relationships:
            lines.append("File links:")
            lines.extend(f"  {link}" for link in self.relationships[:8])

        if self.purpose:
            lines.append(f"Purpose: {self.purpose}")

        if self.skipped_secrets:
            lines.append(
                f"Skipped {self.skipped_secrets} secret-looking files; "
                "I did not read them."
            )

        if self.truncated:
            lines.append("The file list was shortened to stay within limits.")

        return "\n".join(lines)

    def to_prompt_text(self, max_chars=6000):
        """The same report, kept short for the language model."""

        text = self.to_text()

        if len(text) > max_chars:
            return text[:max_chars] + "\n... (shortened)"

        return text
