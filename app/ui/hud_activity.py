"""
Live activity truth for the HUD (Phase 4).

This module only reads real objects that already exist:
- DesktopService busy / cancel / activity text
- ToolPipeline pending confirmation (tools/pipeline.py)
- ToolAuditLog records (tools/audit.py, already secret-cleaned)
- WorkflowEngine current workflow (development/workflow_engine.py)

It never starts work, never approves, and never invents a state.
A state shows only when the matching real operation is happening:
busy means thinking, a pending tool means waiting for approval,
a running workflow stage means that stage, and so on.

Approval actions go through the existing paths only:
- tool pending -> send "confirm" / "no" through DesktopService.send,
  which the pipeline already understands (tools/pipeline.py).
- workflow -> WorkflowController.handle("approve the workflow") etc.,
  which calls WorkflowEngine.approve/reject/cancel. The engine still
  re-checks proposal freshness and critical-file rules itself.
"""

import re
import time

from app.ui.services import tool_label

READY = "Ready"
THINKING = "Thinking"
PLANNING = "Planning"
READING = "Reading"
SEARCHING = "Searching"
WRITING = "Writing"
EXECUTING = "Executing"
CONTROLLING = "Controlling computer"
WAITING_APPROVAL = "Waiting for approval"
COMPLETED = "Completed"
FAILED = "Failed"
CANCELLED = "Cancelled"
LISTENING = "Listening"
SPEAKING = "Speaking"
STOPPING = "Stopping"
WORKING_BG = "Working in background"

# Tool name -> display verb state. Keyed by real tool names in the
# registries (computer_control/*_toolset.py, weather, websearch...).
READ_TOOLS = frozenset({
    "list_directory", "open_folder", "search_files",
    "capture_screen", "capture_active_window", "extract_screen_text",
    "extract_text_from_image", "get_screen_information",
    "describe_screen", "list_screen_windows", "capture_screen_region",
    "get_mouse_position", "get_screen_size", "read_clipboard",
    "get_current_weather", "get_weather_forecast",
    "list_calendar_events", "fetch_webpage", "summarize_webpage",
    "get_system_info", "get_battery",
})
SEARCH_TOOLS = frozenset({
    "search_files", "search_web",
})
WRITE_TOOLS = frozenset({
    "write_file", "edit_file", "create_folder", "add_calendar_event",
    "write_clipboard",
})
EXECUTE_TOOLS = frozenset({
    "open_folder",
})
CONTROL_TOOLS = frozenset({
    "move_mouse", "drag_mouse", "click_mouse", "double_click",
    "right_click", "scroll_mouse", "type_text",
    "type_text_in_application", "focus_application", "press_key",
    "press_shortcut", "set_volume", "set_brightness", "mute",
    "unmute", "minimize_window", "maximize_window", "close_window",
    "focus_window", "open_app", "open_website", "delete_calendar_event",
})

# Workflow stage -> display state. Keys are real stage names.
# Planning-style stages show Planning/Reading; apply shows Writing;
# test stages show Executing.
STAGE_STATE = {
    "understand_project": PLANNING,
    "detect_language": PLANNING,
    "inspect_files": READING,
    "analyze_existing": READING,
    "implementation_plan": PLANNING,
    "generate_code": WRITING,
    "prepare_proposal": PLANNING,
    "present_changes": PLANNING,
    "apply_changes": WRITING,
    "verify_result": READING,
    "static_validation": READING,
    "discover_tests": SEARCHING,
    "await_test_approval": WAITING_APPROVAL,
    "run_tests": EXECUTING,
    "validation_report": READING,
}

STATUS_OK = "ok"
STATUS_ERROR = "error"
STATUS_CONFIRM = "confirmation_required"


def state_for_tool(tool_name, status=""):
    """Display state for one tool name. Falls back to Executing."""
    name = str(tool_name or "")
    if name in SEARCH_TOOLS:
        return SEARCHING
    if name in WRITE_TOOLS:
        return WRITING
    if name in READ_TOOLS:
        return READING
    if name in CONTROL_TOOLS:
        return CONTROLLING
    if name in EXECUTE_TOOLS:
        return EXECUTING
    return EXECUTING


_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|"
    r"AKIA[0-9A-Z]{12,}|-----BEGIN [A-Z ]+-----|"
    r"(password|passwd|secret|token|api[_-]?key|access[_-]?key|"
    r"private[_-]?key|credential)\s*[:=]\s*\S+)",
    re.IGNORECASE,
)


def clean_activity_text(text, limit=200):
    """Short secret-free text for HUD lines. Audit text is pre-cleaned;
    this second pass catches anything a tool message slipped in."""
    value = " ".join(str(text or "").split())
    if _SECRET_RE.search(value):
        value = _SECRET_RE.sub("[removed]", value)
    if len(value) > limit:
        value = value[: limit - 3].rstrip() + "..."
    return value.strip()


def format_time(ts):
    """HH:MM:SS local time, or empty for a bad value."""
    try:
        return time.strftime("%H:%M:%S", time.localtime(float(ts)))
    except Exception:
        return ""


def _get(obj, name, default=None):
    try:
        return getattr(obj, name, default)
    except Exception:
        return default


def workflow_snapshot(assistant):
    """Current workflow facts, or None. Reads WorkflowEngine only."""
    controller = _get(assistant, "workflows", None)
    engine = _get(controller, "engine", None) if controller else None
    if engine is None:
        return None
    workflow = None
    try:
        workflow = engine.status()
    except Exception:
        workflow = None
    if workflow is None:
        # status() raises when there is no workflow; treat as none.
        try:
            workflow = engine.workflows.get(engine.current_id)  # type: ignore[attr-defined]
        except Exception:
            workflow = None
    if workflow is None:
        return None
    stages = list(getattr(workflow, "stages", ()) or ())
    completed = list(getattr(workflow, "completed", []) or [])
    current = str(getattr(workflow, "current", "") or "")
    status = str(getattr(workflow, "status", "") or "")
    goal = str(getattr(workflow, "goal", "") or "")
    wf_id = str(getattr(workflow, "id", "") or "")
    proposal = getattr(workflow, "proposal", None)
    target = ""
    critical = False
    if proposal is not None:
        target = str(getattr(proposal, "relative_path", "") or "")
        critical = bool(getattr(proposal, "critical", False))
    if not target:
        target = str(getattr(workflow, "target_file", "") or "")
    steps = []
    for stage in stages:
        if stage in completed:
            mark = "done"
        elif stage == current:
            mark = "current"
        elif status == "failed" and stage == current:
            mark = "failed"
        else:
            mark = "pending"
        steps.append({"stage": stage, "mark": mark})
    # Failed stage: engine records "stage: message" in errors.
    errors = list(getattr(workflow, "errors", []) or [])
    failed_stage = ""
    if errors:
        head = str(errors[-1]).split(":", 1)[0].strip()
        if head in stages:
            failed_stage = head
            for step in steps:
                if step["stage"] == failed_stage and step["mark"] != "done":
                    step["mark"] = "failed"
    total = len(stages)
    done = sum(1 for s in steps if s["mark"] == "done")
    needs_approval = False
    needs_test_approval = False
    try:
        needs_approval = bool(workflow.needs_approval())
    except Exception:
        needs_approval = status == "awaiting_approval" and proposal is not None
    try:
        needs_test_approval = bool(workflow.needs_test_approval())
    except Exception:
        needs_test_approval = status == "awaiting_test_approval"
    return {
        "id": wf_id,
        "goal": clean_activity_text(goal, 120),
        "status": status,
        "current": current,
        "steps": steps,
        "done": done,
        "total": total,
        "needs_approval": needs_approval,
        "needs_test_approval": needs_test_approval,
        "target": clean_activity_text(target, 160),
        "critical": critical,
        "result": clean_activity_text(getattr(workflow, "result", ""), 300),
        "errors": [clean_activity_text(e, 200) for e in errors[-3:]],
        "warnings": [
            clean_activity_text(w, 200)
            for w in list(getattr(workflow, "warnings", []) or [])[-3:]
        ],
        "project": clean_activity_text(getattr(workflow, "project", ""), 120),
        "written": bool(getattr(workflow, "written", False)),
    }


def pending_tool_snapshot(assistant):
    """Pending tool confirmation facts, or None. Reads pipeline only."""
    pipeline = _get(assistant, "tool_system", None)
    pending = _get(pipeline, "pending", None) if pipeline else None
    if not pending:
        return None
    request = pending.get("request") if isinstance(pending, dict) else None
    name = str(getattr(request, "name", "") or "")
    args = getattr(request, "arguments", {}) or {}
    detail = ""
    if isinstance(args, dict) and args:
        bits = []
        for key in sorted(args)[:4]:
            value = args[key]
            if isinstance(value, str):
                bits.append(f"{key}: {clean_activity_text(value, 80)}")
            elif isinstance(value, (int, float, bool)):
                bits.append(f"{key}: {value}")
        detail = ", ".join(bits)
    stage = state_for_tool(name)
    impact = {
        WRITING: "Changes a file on disk.",
        CONTROLLING: "Moves the mouse, types, or changes a window.",
        EXECUTING: "Runs a command or opens the target.",
        READING: "Reads the screen or a file and captures one picture.",
        SEARCHING: "Searches files or the web.",
    }.get(stage, "Runs the tool once.")
    return {
        "kind": "tool",
        "tool": name,
        "label": tool_label(name),
        "detail": detail,
        "impact": impact,
        "state": WAITING_APPROVAL,
    }


def pending_modification_snapshot(assistant):
    """Pending code-change proposal facts, or None.

    Reads ModificationController.pending only (the one proposal the
    assistant holds). Nothing is created here; the card shows the
    real proposal file and request. Stale is checked honestly
    against the file on disk: a stale proposal still shows, marked
    stale, and Apply still goes through the modifier, which refuses
    it. The card never writes anything itself.
    """
    controller = _get(assistant, "modifications", None)
    proposal = _get(controller, "pending", None) if controller else None
    if proposal is None:
        return None
    relative = str(getattr(proposal, "relative_path", "") or "")
    project = str(getattr(proposal, "project", "") or "")
    instruction = clean_activity_text(
        getattr(proposal, "instruction", ""), 220
    )
    explanation = clean_activity_text(
        getattr(proposal, "explanation", "")
        or getattr(proposal, "reason", ""), 220,
    )
    impact = clean_activity_text(getattr(proposal, "impact", ""), 220)
    critical = bool(getattr(proposal, "critical", False))
    stale = False
    try:
        # Read with the app's own reader, exactly as apply does, so
        # line endings (CRLF vs LF) match the proposal fingerprint.
        from development.file_edit import read_text_file as _read_file

        target = proposal.absolute_path  # type: ignore[attr-defined]
        current = _read_file(target)
        stale = bool(proposal.stale(current))  # type: ignore[attr-defined]
    except Exception:
        stale = False
    added = removed = None
    try:
        added, removed = proposal.change_counts()  # type: ignore[attr-defined]
    except Exception:
        pass
    size_line = ""
    if added is not None and removed is not None:
        size_line = f"{added} lines added, {removed} lines removed. "
    what = f"Apply code change to {relative}" if relative else "Apply code change"
    if instruction:
        what = f"{what}: {instruction}"
    why_bits = []
    if explanation:
        why_bits.append(explanation)
    elif instruction:
        why_bits.append("You asked for this change.")
    if size_line:
        why_bits.append(size_line.strip() + ".")
    target_line = relative
    if project and relative:
        target_line = f"{project}/{relative}"
    impact_bits = []
    if impact:
        impact_bits.append(impact)
    else:
        impact_bits.append("Writes the approved change to disk (with a backup).")
    if critical:
        impact_bits.append(
            "This is a critical file; approval needs confirm."
        )
    if stale:
        impact_bits.append(
            "The file changed since this proposal, so it is stale "
            "and cannot be applied."
        )
    return {
        "kind": "modification",
        "id": str(getattr(proposal, "id", "") or ""),
        "what": clean_activity_text(what, 260),
        "why": clean_activity_text(" ".join(why_bits), 300),
        "target": clean_activity_text(target_line, 200),
        "impact": clean_activity_text(" ".join(impact_bits), 300),
        "critical": critical,
        "stale": stale,
        "state": WAITING_APPROVAL,
    }


def approval_snapshot(assistant):
    """
    The one pending approval, if any. Workflow wins over tool pending
    because a workflow approval is the larger, explicit gate. A
    pending code modification proposal is included next, before a
    tool pending, when no workflow needs approval. Returns a dict
    or None. Never invents an approval.
    """
    snap = workflow_snapshot(assistant)
    if snap and (snap["needs_approval"] or snap["needs_test_approval"]):
        if snap["needs_approval"]:
            what_bits = [f"Apply changes for workflow {snap['id']}" ]
            if snap["goal"]:
                what_bits.append(snap["goal"])
            target_line = (
                f"File: {snap['target']}" if snap["target"]
                else "File: (see proposal in chat)"
            )
            impact = "Writes the approved code change to disk."
            if snap["critical"]:
                impact += " This is a critical file; approval needs confirm."
            return {
                "kind": "workflow",
                "id": snap["id"],
                "what": clean_activity_text(" ".join(what_bits), 220),
                "why": "The workflow prepared a proposal and stopped "
                       "before writing anything.",
                "target": target_line,
                "impact": impact,
                "critical": snap["critical"],
                "state": WAITING_APPROVAL,
            }
        return {
            "kind": "workflow_tests",
            "id": snap["id"],
            "what": clean_activity_text(
                f"Run the tests for workflow {snap['id']}", 220
            ),
            "why": "Validation finished. Tests run only after approval.",
            "target": f"Project: {snap['project'] or '(workflow project)'}",
            "impact": "Runs the project's test command in a sandbox.",
            "critical": False,
            "state": WAITING_APPROVAL,
        }
    modification = pending_modification_snapshot(assistant)
    if modification:
        return modification
    tool = pending_tool_snapshot(assistant)
    if tool:
        return {
            "kind": "tool",
            "id": "",
            "what": clean_activity_text(
                f"{tool['label']} ({tool['tool']})", 220
            ),
            "why": "This tool can change something, so JARVIS asked "
                   "for confirmation before running it.",
            "target": tool["detail"] or tool["tool"],
            "impact": tool["impact"],
            "critical": False,
            "state": WAITING_APPROVAL,
        }
    return None


def activity_history(service, limit=12):
    """
    Recent audit entries as HUD rows. Audit records are already
    secret-cleaned at record time; clean again before display.
    Newest first. Each row: time text, label, status, message, args.
    """
    audit = None
    try:
        audit = service._audit()  # noqa: SLF001 - same app, read-only
    except Exception:
        audit = None
    if audit is None:
        return []
    rows = []
    for record in list(getattr(audit, "records", []) or [])[-limit:]:
        args = getattr(record, "arguments", {}) or {}
        arg_bits = []
        if isinstance(args, dict):
            for key in sorted(args)[:5]:
                value = args[key]
                if isinstance(value, str):
                    arg_bits.append(
                        f"{key}: {clean_activity_text(value, 60)}"
                    )
                elif value is not None:
                    arg_bits.append(f"{key}: {value}")
        rows.append({
            "time": format_time(getattr(record, "time", 0)),
            "tool": str(getattr(record, "tool", "") or ""),
            "label": tool_label(str(getattr(record, "tool", "") or "")),
            "status": str(getattr(record, "status", "") or ""),
            "code": str(getattr(record, "code", "") or ""),
            "message": clean_activity_text(
                getattr(record, "message", ""), 200
            ),
            "detail": clean_activity_text(", ".join(arg_bits), 240),
            "duration": float(getattr(record, "duration", 0) or 0),
            "state": state_for_tool(
                str(getattr(record, "tool", "") or ""),
                str(getattr(record, "status", "") or ""),
            ),
        })
    rows.reverse()
    return rows


def derive_state(service, assistant, voice=None, recording=False,
                 speaking=False):
    """
    The one truthful HUD state right now. Priority follows reality:
    approval wait first (work is paused), then workflow stage, then
    busy tool/work, then voice, then terminal workflow result, else
    Ready. Terminal results fade by caller policy, not here.
    """
    approval = approval_snapshot(assistant)
    if approval:
        return WAITING_APPROVAL

    snap = workflow_snapshot(assistant)
    busy = bool(getattr(service, "busy", False))
    activity_text = str(getattr(service, "activity", "") or "")

    if snap:
        status = snap["status"]
        if status in ("planning",) and snap["current"]:
            return STAGE_STATE.get(snap["current"], PLANNING)
        if status == "failed":
            return FAILED
        if status == "completed":
            return COMPLETED
        if status == "rejected":
            return CANCELLED
        if status == "cancelled":
            return CANCELLED
        if snap["current"]:
            return STAGE_STATE.get(snap["current"], THINKING)

    if activity_text == "Stopping":
        return STOPPING
    if activity_text == "Working in background":
        return WORKING_BG

    if busy:
        # Latest audit record this run says what is really happening.
        try:
            hist = activity_history(service, limit=1)
        except Exception:
            hist = []
        if hist and hist[0]["status"] == STATUS_CONFIRM:
            return WAITING_APPROVAL
        if hist:
            return hist[0]["state"]
        return THINKING

    if recording:
        return LISTENING
    if speaking:
        return SPEAKING
    if voice is not None and bool(getattr(voice, "recording", False)):
        return LISTENING
    if voice is not None and bool(getattr(voice, "speaking", False)):
        return SPEAKING
    return READY


def task_steps_snapshot(service, assistant):
    """
    Multi-step progress from real data only.
    Prefers the workflow stages. Falls back to this-run audit records
    as steps (each tool call is one step). Returns dict or None.
    Progress text uses done/total counts only. No percentages.
    """
    snap = workflow_snapshot(assistant)
    if snap and snap["steps"]:
        return {
            "kind": "workflow",
            "title": clean_activity_text(
                snap["goal"] or f"Workflow {snap['id']}", 120
            ),
            "steps": snap["steps"],
            "done": snap["done"],
            "total": snap["total"],
            "status": snap["status"],
            "current": snap["current"],
        }
    # Tool-run steps from audit history (newest run only is unknown,
    # so show the last few records in time order).
    hist = activity_history(service, limit=8)
    if not hist:
        return None
    ordered = list(reversed(hist))
    steps = []
    for row in ordered:
        if row["status"] == STATUS_OK:
            mark = "done"
        elif row["status"] == STATUS_ERROR:
            mark = "failed"
        elif row["status"] == STATUS_CONFIRM:
            mark = "current"
        else:
            mark = "done"
        steps.append({
            "stage": row["label"],
            "mark": mark,
            "tool": row["tool"],
            "status": row["status"],
        })
    done = sum(1 for s in steps if s["mark"] == "done")
    return {
        "kind": "tools",
        "title": "Recent steps",
        "steps": steps,
        "done": done,
        "total": len(steps),
        "status": "",
        "current": "",
    }


# ----------------------------------------------------------------------
# Approval actions: existing paths only, never bypass checks.
# ----------------------------------------------------------------------

def approve(service):
    """
    Approve the current pending operation through its own system.
    Returns (ok, message). Tool pending -> send "confirm".
    Workflow -> handle("approve the workflow") on the controller.
    Critical workflow files still need the engine's confirm flag;
    the HUD sends the plain approve sentence, and the engine refuses
    critical writes without confirm, which the reply will explain.
    For critical proposals the caller should use approve_critical().
    """
    assistant = getattr(service, "assistant", None)
    snap = approval_snapshot(assistant)
    if snap is None:
        return False, "Nothing is waiting for approval right now."
    if snap["kind"] == "modification":
        if snap.get("stale"):
            return False, (
                "That proposal is stale: the file changed after it "
                "was made. Ask for the change again."
            )
        if snap.get("critical"):
            return _send(service, "confirm apply")
        return _send(service, "apply")
    if snap["kind"] == "workflow":
        return _workflow_command(assistant, "approve the workflow")
    if snap["kind"] == "workflow_tests":
        return _workflow_command(assistant, "run the tests")
    return _send(service, "confirm")


def approve_critical(service):
    """Approve a critical-file proposal (explicit confirm).

    Handles both a critical workflow proposal and a critical code
    modification proposal, each through its own existing path.
    """
    assistant = getattr(service, "assistant", None)
    snap = approval_snapshot(assistant)
    if snap is None:
        return False, "Nothing is waiting for approval right now."
    if snap["kind"] == "modification":
        if not snap.get("critical"):
            return approve(service)
        if snap.get("stale"):
            return False, (
                "That proposal is stale: the file changed after it "
                "was made. Ask for the change again."
            )
        return _send(service, "confirm apply")
    if snap["kind"] != "workflow":
        return False, "No workflow approval is waiting."
    if not snap.get("critical"):
        return approve(service)
    return _workflow_command(assistant, "confirm approve the workflow")


def reject(service):
    """Reject the current pending operation. Nothing runs after."""
    assistant = getattr(service, "assistant", None)
    snap = approval_snapshot(assistant)
    if snap is None:
        return False, "Nothing is waiting for approval right now."
    if snap["kind"] == "modification":
        return _send(service, "discard the change")
    if snap["kind"] == "workflow":
        return _workflow_command(assistant, "reject the workflow")
    if snap["kind"] == "workflow_tests":
        return _workflow_command(assistant, "skip the tests")
    return _send(service, "no")


def cancel_current(service):
    """
    Cancel what can be cancelled, through existing paths:
    - workflow waiting (not written): engine cancel via controller.
    - busy send: DesktopService.cancel() (discards answer on arrival).
    Returns (ok, message). False when nothing is cancellable.
    """
    assistant = getattr(service, "assistant", None)
    snap = workflow_snapshot(assistant)
    if snap and snap["status"] in (
        "planning", "awaiting_approval", "awaiting_test_approval",
    ) and not snap["written"]:
        ok, msg = _workflow_command(assistant, "cancel the workflow")
        if ok:
            return ok, msg
    if bool(getattr(service, "busy", False)):
        try:
            service.cancel()
            return True, "Stopping the current answer when it arrives."
        except Exception as error:
            return False, f"I could not cancel that. {error}"
    return False, "Nothing is running that I can cancel."


def _send(service, text):
    try:
        service.send(text, source="text")
        return True, "Sent."
    except Exception as error:
        return False, f"I could not send that. {error}"


def _workflow_command(assistant, sentence):
    controller = _get(assistant, "workflows", None)
    if controller is None:
        return False, "Workflows are not available."
    try:
        reply = controller.handle(sentence)
    except Exception as error:
        return False, f"I could not do that. {error}"
    if reply is None:
        return False, "That command did not match the workflow."
    return True, clean_activity_text(str(reply), 300)


def open_target_for_row(service, row):
    """
    Open the file/app named in one audit row's arguments, when the
    argument names a real path. Returns (ok, message). HUD rows for
    tools without a path argument return False (no fake button).
    """
    import os
    from pathlib import Path

    audit = None
    try:
        audit = service._audit()  # noqa: SLF001
    except Exception:
        audit = None
    record = None
    if audit is not None:
        for candidate in reversed(list(getattr(audit, "records", []) or [])):
            if (
                str(getattr(candidate, "tool", "")) == row.get("tool")
                and format_time(getattr(candidate, "time", 0)) == row.get("time")
            ):
                record = candidate
                break
    args = {}
    if record is not None:
        args = getattr(record, "arguments", {}) or {}
    path_text = ""
    for key in ("path", "folder", "file", "image", "location", "target"):
        value = args.get(key) if isinstance(args, dict) else None
        if isinstance(value, str) and value.strip():
            path_text = value.strip()
            break
    if not path_text:
        return False, "This step has no file or folder to open."
    target = Path(path_text)
    if not target.exists():
        return False, f"That path does not exist: {path_text}"
    try:
        os.startfile(str(target))  # Windows default opener
        return True, f"Opened {path_text}"
    except Exception as error:
        return False, f"I could not open that. {error}"


def _row_has_path(service, row):
    """True when one audit row names an existing file or folder."""
    from pathlib import Path as _Path

    audit = None
    try:
        audit = service._audit()  # noqa: SLF001
    except Exception:
        audit = None
    if audit is None:
        return False
    for candidate in reversed(list(getattr(audit, "records", []) or [])):
        if (
            str(getattr(candidate, "tool", "")) == row.get("tool")
            and format_time(getattr(candidate, "time", 0)) == row.get("time")
        ):
            args = getattr(candidate, "arguments", {}) or {}
            for key in ("path", "folder", "file", "image", "location", "target"):
                value = args.get(key) if isinstance(args, dict) else None
                if isinstance(value, str) and value.strip():
                    return _Path(value.strip()).exists()
            return False
    return False
