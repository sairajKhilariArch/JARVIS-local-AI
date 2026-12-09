"""
Project understanding service.

This file connects the safe paths, the scanner, the report and the
explainer. Every call is read-only.
"""

from pathlib import Path

from config.settings import Settings
from development.errors import ProjectError
from development.explainer import ProjectExplainer
from development.paths import ProjectPaths
from development.report import ProjectReport
from development.scanner import ProjectScanner, describe_file


class ProjectService:
    """Answers questions about one project folder."""

    def __init__(self, llm=None, paths=None, scanner=None, explainer=None):

        self.paths = paths if paths is not None else ProjectPaths()
        self.scanner = scanner if scanner is not None else ProjectScanner()
        self.explainer = (
            explainer if explainer is not None else ProjectExplainer(llm)
        )

        self._cache = {}

    # ------------------------------------------------------------------

    def analyze(self, path=None):
        """A structured report for one project folder."""

        root = self.paths.resolve(path)

        cached = self._cache.get(root)

        if cached is not None:
            return cached

        scan = self.scanner.scan(root)

        report = ProjectReport(
            name=root.name,
            location=str(root),
            languages=scan.languages,
            frameworks=scan.frameworks,
            important_directories=self._important_directories(scan),
            entry_points=scan.entry_points[:6],
            configuration_files=self._names(scan, "is_config"),
            dependency_files=self._names(scan, "is_dependency"),
            documentation_files=self._names(scan, "is_documentation"),
            purpose=scan.purpose,
            tree=scan.tree,
            file_count=len(scan.files),
            code_file_count=sum(
                1 for info in scan.files
                if info.language not in ("", "Text") and not info.skipped
            ),
            total_lines=sum(info.lines for info in scan.files),
            relationships=build_relationships(scan.files),
            skipped_secrets=scan.skipped_secrets,
            skipped_large=scan.skipped_large,
            truncated=scan.truncated,
        )

        self._cache[root] = report

        return report

    # ------------------------------------------------------------------

    def structure(self, path=None):
        """The short text tree of the project."""

        return self.analyze(path).tree

    def entry_point(self, path=None):
        """A spoken answer about the main file."""

        report = self.analyze(path)

        if not report.entry_points:
            return (
                f"I did not find a main file in {report.name}. "
                "I looked for files like main.py, app.py or index.js."
            )

        return (
            f"The main file of {report.name} is probably "
            f"{report.entry_points[0]}."
            + (
                " Other entry points: "
                + ", ".join(report.entry_points[1:])
                + "."
                if len(report.entry_points) > 1
                else ""
            )
        )

    def dependencies(self, path=None):
        """A spoken answer about dependency files and detected libraries."""

        report = self.analyze(path)
        lines = []

        if report.dependency_files:
            lines.append(
                "Dependency files: " + ", ".join(report.dependency_files) + "."
            )
        else:
            lines.append(f"{report.name} has no dependency file I know.")

        if report.frameworks:
            lines.append(
                "Libraries I recognised: " + ", ".join(report.frameworks) + "."
            )

        return " ".join(lines)

    def file_summary(self, path=None, file_name=None):
        """A short summary of one file inside the project."""

        root = self.paths.resolve(path)
        file_path = self.paths.resolve_file(root, file_name)

        info = describe_file(
            file_path, root, Settings.PROJECT_MAX_FILE_BYTES
        )

        parts = [info.summary()]

        if info.imports:
            parts.append(
                "It imports: " + ", ".join(info.imports[:8]) + "."
            )

        if info.classes:
            parts.append("Classes: " + ", ".join(info.classes[:6]) + ".")

        if info.functions:
            parts.append(
                "Functions: " + ", ".join(info.functions[:8]) + "."
            )

        if info.has_main_block:
            parts.append("It can run on its own.")

        if info.skipped:
            parts.append(f"I did not read the whole file ({info.skipped}).")

        return " ".join(parts)

    def explain(self, path=None, question=None):
        """A model explanation of the project, from scanned data."""

        report = self.analyze(path)
        root = Path(report.location)

        return self.explainer.explain(
            report, question, excerpts=self._excerpts(root, report)
        )

    # ------------------------------------------------------------------

    @staticmethod
    def _names(scan, flag):
        return tuple(
            info.relative_path for info in scan.files if getattr(info, flag)
        )[:10]

    @staticmethod
    def _important_directories(scan):
        top_level = set()

        for info in scan.files:
            parts = info.relative_path.split("/")

            if len(parts) > 1:
                top_level.add(parts[0])

        return tuple(sorted(top_level))[:12]

    def _excerpts(self, root, report):
        """Small code excerpts from one or two important files."""

        chosen = report.entry_points[:2]
        blocks = []
        budget = Settings.PROJECT_MAX_TEXT_CHARS

        for relative in chosen:
            path = root / relative

            if not path.is_file() or budget <= 0:
                continue

            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            text = text[:budget]

            blocks.append(f"--- {relative} ---\n{text}")
            budget -= len(text)

        return "\n\n".join(blocks)


def build_relationships(files):
    """'a.py imports b.py' links for Python files in the project."""

    modules = {}

    for info in files:
        if info.suffix != ".py":
            continue

        module = info.relative_path[:-3].replace("/", ".")

        if module.endswith(".__init__"):
            module = module[: -len(".__init__")]

        modules[module] = info.relative_path

    links = []

    for info in files:
        if info.suffix != ".py":
            continue

        for imported in info.imports:
            parts = imported.split(".")
            target = None

            for size in range(len(parts), 0, -1):
                target = modules.get(".".join(parts[:size]))

                if target:
                    break

            if target and target != info.relative_path:
                links.append(f"{info.relative_path} imports {target}")

    return tuple(dict.fromkeys(links))


def fallback_error_message(error):
    return str(error or "I could not read that project.")


__all__ = [
    "ProjectService",
    "build_relationships",
    "ProjectError",
]
