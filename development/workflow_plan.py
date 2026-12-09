"""
Workflow planning.

One natural-language development request becomes a plan: the intent, the
project, the target file, the ordered stages and the known risks.
"""

import re
from dataclasses import dataclass, field

from development.errors import WorkflowError
from development.generator import (
    detect_language,
    select_project_files,
    unsupported_language,
)
from development.service import ProjectService
from development.workflow import (
    ANALYSIS_STAGES,
    CREATE_STAGES,
    MODIFY_STAGES,
    STAGE_TITLES,
)

FILE_SEARCH = re.compile(
    r"[A-Za-z0-9_][A-Za-z0-9_./\\-]*\.[A-Za-z0-9]{1,5}"
    r"(?![A-Za-z0-9_])"
)

EXPLAIN = re.compile(
    r"\b(explain|describe|understand|analys(?:e|is)|review|document|"
    r"how\s+does|what\s+is|show\s+me\s+how)\b",
    re.IGNORECASE,
)

CREATE = re.compile(
    r"^(?:please\s+)?(?:create|build|implement|make|generate|write|"
    r"set\s+up|start|add)\b",
    re.IGNORECASE,
)

MODIFY = re.compile(
    r"^(?:please\s+)?(?:fix|refactor|improve|update|change|modify|rename|"
    r"remove|repair|rewrite|add|insert|delete|clean)\b",
    re.IGNORECASE,
)

MAX_GOAL = 400


@dataclass
class WorkflowPlan:
    request: str
    goal: str
    intent: str
    stages: tuple
    location: str
    project: str
    language: str = ""
    frameworks: tuple = field(default_factory=tuple)
    target_file: str = ""
    inspected_files: tuple = field(default_factory=tuple)
    symbols: tuple = field(default_factory=tuple)
    plan_steps: tuple = field(default_factory=tuple)
    risks: tuple = field(default_factory=tuple)
    warnings: tuple = field(default_factory=tuple)


class WorkflowPlanner:
    """Builds a plan from a request and the project report."""

    def __init__(self, service=None):
        self.service = service if service is not None else ProjectService()

    # ------------------------------------------------------------------

    def plan(self, request, path=None):
        text = " ".join(str(request or "").split())

        if len(text) < 8 or len(text.split()) < 3:
            raise WorkflowError(
                "Tell me the development goal, for example: 'start a "
                "workflow to add a login system'."
            )

        if len(text) > MAX_GOAL:
            text = text[:MAX_GOAL]

        blocked = unsupported_language(text)

        if blocked:
            raise WorkflowError(
                f"I cannot write {blocked} code, so I cannot plan that "
                "workflow."
            )

        report = self.service.analyze(path)
        file_name = self._file_name(text)
        intent = self._intent(text, file_name)
        language = detect_language(
            text,
            fallback=next(iter(report.languages), "") or "Python",
        )
        related = select_project_files(
            self.service, report.location, text, report=report
        )
        inspected = tuple(info.relative_path for info in related)
        symbols = []

        for info in related:
            symbols.extend(info.classes)
            symbols.extend(info.functions)

        target = ""
        warnings = []

        if intent == "modify":
            if file_name:
                target = file_name
            elif inspected:
                target = inspected[0]
                warnings.append(
                    f"I chose '{target}' as the related file. Say the file "
                    "name if you meant another file."
                )
            else:
                raise WorkflowError(
                    "I need the file to change. For example: 'start a "
                    "workflow to add error handling in helper.py'."
                )

        stages = {
            "explain": ANALYSIS_STAGES,
            "create": CREATE_STAGES,
            "modify": MODIFY_STAGES,
        }[intent]

        plan_steps = []
        notes = {
            "inspect_files": ", ".join(inspected) or "the main files",
            "implementation_plan": f"Build a short plan for: {text}",
            "generate_code": f"Ask the local model for the code: {text}",
            "prepare_proposal": (
                f"Prepare the change for '{target or 'the new file'}'"
            ),
        }

        for stage in stages:
            plan_steps.append((
                STAGE_TITLES.get(stage, stage),
                notes.get(stage, ""),
            ))

        risks = [
            "The code is not run and not tested.",
            "Only one file is proposed.",
            "No dependency is installed.",
        ]

        if intent == "modify":
            risks.append("The current file is replaced after approval.")

        if intent == "create":
            risks.append("The new file is made only after approval.")

        plan = WorkflowPlan(
            request=text,
            goal=text,
            intent=intent,
            stages=stages,
            location=str(report.location),
            project=report.name,
            language=language,
            frameworks=report.frameworks,
            target_file=target,
            inspected_files=inspected,
            symbols=tuple(dict.fromkeys(symbols))[:10],
            plan_steps=tuple(plan_steps),
            risks=tuple(risks),
            warnings=tuple(warnings),
        )

        return plan

    # ------------------------------------------------------------------

    @staticmethod
    def _file_name(text):
        matches = FILE_SEARCH.findall(text)

        return matches[-1] if matches else ""

    @staticmethod
    def _intent(text, file_name):
        if EXPLAIN.search(text) and not file_name:
            return "explain"

        if file_name:
            return "modify"

        if CREATE.match(text):
            return "create"

        if MODIFY.match(text):
            return "modify"

        return "create"
