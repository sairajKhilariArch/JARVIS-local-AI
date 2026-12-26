"""Saarthi Studio page for the JARVIS Qt window (Phase 3.5).

All network work stays in SaarthiConnectionWorker on its own daemon thread.
This page only draws state from ``SaarthiUiModel`` and sends worker commands.
Widgets never import the HTTP client and never call the Saarthi API directly.
"""

import os
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.saarthi.ui_model import (
    ACTIVE_CANCELLABLE_STATUSES,
    SaarthiUiModel,
    development_chat_guidance,
    prepare_development_delegation,
    run_status_answer,
    run_status_kind,
    run_status_label,
    run_status_symbol,
)
from app.ui import design_tokens
from app.ui.design_system import Badge, Button, Card, FlowWidget, heading_label, icon


def _short_time(stamp):
    if not stamp:
        return "Never"
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(stamp)))
    except (TypeError, ValueError, OSError):
        return "Unknown"


class RunDetailsDialog(QDialog):
    """Read-only view of one Saarthi run and its exact final output."""

    def __init__(self, record, colors, fonts, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Saarthi run details")
        self.setObjectName("saarthiRunDetails")
        self.resize(760, 620)
        self.setMinimumSize(520, 420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        title = heading_label("Saarthi run details", 1)
        layout.addWidget(title)

        info = QLabel(
            f"Task: {record.get('task_description') or 'Unknown'}\n"
            f"Run ID: {record.get('run_id') or 'Unknown'}\n"
            f"Project: {(record.get('project') or {}).get('name') or (record.get('project') or {}).get('id') or 'Unknown'}\n"
            f"Status: {run_status_symbol(record.get('status'))} "
            f"{run_status_label(record.get('status'))}\n"
            f"Last update: {record.get('last_update') or 'Not yet'}"
        )
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(info)

        steps = record.get("completed_steps") or []
        step_lines = []
        for step in steps:
            step_lines.append(
                f"{step.get('seq', '?')}. {step.get('action', '')} — "
                f"{step.get('summary', '')}"
            )
        current = record.get("running_step")
        if isinstance(current, dict):
            step_lines.append(
                f"Current: {current.get('action', '')} — {current.get('summary', '')}"
            )
        steps_view = QPlainTextEdit("\n".join(step_lines))
        steps_view.setReadOnly(True)
        steps_view.setMaximumHeight(130)
        steps_view.setPlaceholderText("No steps reported yet.")
        layout.addWidget(QLabel("Steps"))
        layout.addWidget(steps_view)

        layout.addWidget(QLabel("Final result"))
        final = record.get("final_output")
        if isinstance(final, dict) and final.get("received"):
            if final.get("available"):
                output_text = final.get("output")
                output_text = output_text if isinstance(output_text, str) else ""
            else:
                output_text = (
                    "The run succeeded, but its final output could not be "
                    "retrieved. Nothing was invented to fill the gap."
                )
        else:
            output_text = (
                "No final result has been received yet."
                if record.get("status") not in ("succeeded",)
                else "The run succeeded, but its final output could not be retrieved."
            )
        output_view = QPlainTextEdit(output_text)
        output_view.setReadOnly(True)
        output_view.setObjectName("saarthiFinalOutput")
        layout.addWidget(output_view, 1)

        if record.get("error"):
            error = QLabel(f"Error: {record['error']}")
            error.setWordWrap(True)
            error.setProperty("role", "error")
            layout.addWidget(error)

        close = Button("Close", kind="secondary", colors=colors)
        close.clicked.connect(self.accept)
        layout.addWidget(close, 0, Qt.AlignRight)


class SaarthiPage(QWidget):
    """Main-window page for Saarthi Studio connection, tasks and runs."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.colors = app.colors
        self.fonts = app.fonts
        self.setObjectName("saarthiPage")
        self.last_notifications = []
        self.chat_log = []
        self._confirming = False
        self._on_back = None
        self._approval_intent = set()
        self._cancel_intent = set()
        self._project_signature = None
        self._runs_signature = None
        self._header_compact = None

        worker = getattr(getattr(app, "service", None), "saarthi", None)
        info = self._config_info(worker)
        self.model = SaarthiUiModel(
            enabled=info["enabled"],
            host_url=info["host_url"],
            tls_status=info["tls_status"],
        )

        self._build()
        self.refresh()

    # -- navigation ----------------------------------------------------
    def set_on_back(self, callback):
        """Set the action for the Back button and show it when wired."""
        self._on_back = callback if callable(callback) else None
        if hasattr(self, "back_button"):
            self.back_button.setVisible(self._on_back is not None)

    def set_back_target(self, label):
        """Name the section the Back button returns to."""
        target = str(label or "").strip()
        if target:
            self.back_button.setText(f"Back to {target}")
            self.back_button.setToolTip(f"Return to {target} without changing it")
        else:
            self.back_button.setText("Back")
            self.back_button.setToolTip("Return to the previous JARVIS section")

    def back_target(self):
        return self.back_button.text()

    def _request_back(self, _checked=False):
        if self._on_back is None:
            return False
        try:
            return bool(self._on_back())
        except Exception:
            return False

    # -- configuration display ----------------------------------------
    def _config_info(self, worker):
        config = getattr(worker, "config", None)
        if config is None:
            try:
                from app.saarthi.config import SaarthiConfig

                config = SaarthiConfig.from_env()
            except Exception:
                config = None
        if config is not None:
            return {
                "enabled": bool(config.enabled),
                "host_url": str(config.base_url),
                "tls_status": (
                    "TLS verification on — certificates are always verified"
                ),
            }
        env_enabled = (
            os.environ.get("SAARTHI_ENABLED", "").strip().lower() == "true"
        )
        return {
            "enabled": env_enabled,
            "host_url": os.environ.get("SAARTHI_HOST_API_URL", "Not configured"),
            "tls_status": "TLS verification on — certificates are always verified",
        }

    # -- build ---------------------------------------------------------
    def _build(self):
        colors = self.colors
        fonts = self.fonts
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setMinimumWidth(0)
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(18, 14, 18, 20)
        layout.setSpacing(12)
        scroll.setWidget(inner)
        outer.addWidget(scroll)

        self.back_button = Button(
            "Back",
            kind="secondary",
            icon_name="chevron-left",
            colors=colors,
        )
        self.back_button.setObjectName("saarthiBackButton")
        self.back_button.setToolTip("Return to the previous JARVIS section")
        self.back_button.clicked.connect(self._request_back)
        self.back_button.setVisible(False)
        self._header_title = heading_label("Saarthi Studio", 1)
        self._header_title.setObjectName("saarthiTitle")
        self._header_title.setFont(fonts["title"])
        self._header_title.setMinimumWidth(0)
        self._header_subtitle = QLabel(
            "Development tasks handled by Saarthi Studio. Saarthi projects "
            "are separate from JARVIS Code Studio workspaces."
        )
        self._header_subtitle.setObjectName("saarthiSubtitle")
        self._header_subtitle.setWordWrap(True)
        self._header_subtitle.setFont(fonts["small"])
        self._header_subtitle.setMinimumWidth(0)
        self._header_subtitle.setProperty("role", "muted")
        self.connection_badge = Badge("Disabled", "muted")
        self.check_button = Button(
            "Reconnect", kind="secondary", icon_name="refresh", colors=colors
        )
        self.check_button.setToolTip("Check the Saarthi Studio connection in the background")
        self.check_button.clicked.connect(self.request_check)
        self._header = QWidget(inner)
        self._header.setObjectName("saarthiHeader")
        self._header_grid = QGridLayout(self._header)
        self._header_grid.setContentsMargins(0, 0, 0, 0)
        self._header_grid.setHorizontalSpacing(8)
        self._header_grid.setVerticalSpacing(4)
        self._arrange_header(True)
        layout.addWidget(self._header)

        self.setup_hint = QLabel("")
        self.setup_hint.setWordWrap(True)
        self.setup_hint.setFont(fonts["small"])
        self.setup_hint.setProperty("role", "muted")
        layout.addWidget(self.setup_hint)

        self.page_error = QLabel("")
        self.page_error.setWordWrap(True)
        self.page_error.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.page_error.setProperty("role", "error")
        self.page_error.setVisible(False)
        layout.addWidget(self.page_error)

        self._build_connection(layout)
        self._build_projects(layout)
        self._build_task(layout)
        self._build_runs(layout)
        layout.addStretch(1)

    def _arrange_header(self, compact):
        """Place header controls in one row or two rows for narrow pages."""
        compact = bool(compact)
        grid = self._header_grid
        widgets = (
            self.back_button,
            self._header_title,
            self._header_subtitle,
            self.connection_badge,
            self.check_button,
        )
        while grid.count():
            item = grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(self._header)
        for column in range(4):
            grid.setColumnStretch(column, 0)
        if compact:
            # Top row: Back (when shown) | badge | Reconnect.
            # Title and subtitle get full width below, so neither is squeezed.
            grid.addWidget(self.back_button, 0, 0, Qt.AlignTop)
            grid.setColumnStretch(1, 1)
            grid.addWidget(self.connection_badge, 0, 2, Qt.AlignTop | Qt.AlignRight)
            grid.addWidget(self.check_button, 0, 3, Qt.AlignTop)
            grid.addWidget(self._header_title, 1, 0, 1, 4)
            grid.addWidget(self._header_subtitle, 2, 0, 1, 4)
        else:
            grid.addWidget(self.back_button, 0, 0, Qt.AlignTop)
            grid.addWidget(self._header_title, 0, 1)
            grid.addWidget(self._header_subtitle, 1, 1)
            grid.addWidget(self.connection_badge, 0, 2, Qt.AlignTop)
            grid.addWidget(self.check_button, 0, 3, Qt.AlignTop)
            grid.setColumnStretch(1, 1)
        self._header_compact = compact
        grid.invalidate()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_header_grid"):
            compact = event.size().width() < design_tokens.BREAKPOINT_CONTENT_COMPACT
            if compact != self._header_compact:
                self._arrange_header(compact)

    def _build_connection(self, parent_layout):
        colors = self.colors
        card = Card("plain")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 14)
        box.setSpacing(6)
        box.addWidget(heading_label("Connection"))
        self.enabled_label = QLabel("")
        self.enabled_label.setWordWrap(True)
        box.addWidget(self.enabled_label)
        self.host_label = QLabel("")
        self.host_label.setWordWrap(True)
        self.host_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.host_label)
        self.tls_label = QLabel("")
        self.tls_label.setWordWrap(True)
        box.addWidget(self.tls_label)
        self.last_connected_label = QLabel("")
        self.last_connected_label.setWordWrap(True)
        box.addWidget(self.last_connected_label)
        self.connection_error_label = QLabel("")
        self.connection_error_label.setWordWrap(True)
        self.connection_error_label.setProperty("role", "error")
        box.addWidget(self.connection_error_label)
        self.connection_note = QLabel("")
        self.connection_note.setWordWrap(True)
        self.connection_note.setFont(self.fonts["small"])
        self.connection_note.setProperty("role", "muted")
        box.addWidget(self.connection_note)
        parent_layout.addWidget(card)

    def _build_projects(self, parent_layout):
        colors = self.colors
        card = Card("plain")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 14)
        box.setSpacing(6)
        box.addWidget(heading_label("Saarthi projects and workspace"))
        self.active_workspace_label = QLabel("Active workspace: not loaded yet.")
        self.active_workspace_label.setWordWrap(True)
        box.addWidget(self.active_workspace_label)

        self.project_list = QListWidget()
        self.project_list.setObjectName("saarthiProjectList")
        self.project_list.setMaximumHeight(120)
        self.project_list.setTextElideMode(Qt.ElideRight)
        self.project_list.currentItemChanged.connect(self._project_row_changed)
        self.project_list.itemActivated.connect(self._project_row_activated)
        box.addWidget(self.project_list)
        side_host = FlowWidget(spacing=6, row_spacing=6)
        side = side_host.flow
        self.refresh_projects_button = Button(
            "Load projects", kind="secondary", icon_name="refresh", colors=colors
        )
        self.refresh_projects_button.clicked.connect(self.request_projects)
        side.addWidget(self.refresh_projects_button)
        self.activate_button = Button(
            "Activate workspace", kind="primary", colors=colors
        )
        self.activate_button.setToolTip(
            "Ask Saarthi Studio to open the selected project workspace"
        )
        self.activate_button.clicked.connect(self.request_activation)
        side.addWidget(self.activate_button)
        box.addWidget(side_host)

        self.projects_empty = QLabel(
            "No Saarthi projects loaded yet. Use Load projects after connecting."
        )
        self.projects_empty.setWordWrap(True)
        self.projects_empty.setFont(self.fonts["small"])
        self.projects_empty.setProperty("role", "muted")
        box.addWidget(self.projects_empty)

        create_fields = QHBoxLayout()
        create_fields.setSpacing(6)
        self.new_project_name = QLineEdit()
        self.new_project_name.setPlaceholderText("New project name")
        self.new_project_name.setAccessibleName("New Saarthi project name")
        self.new_project_name.setMinimumWidth(80)
        self.new_project_name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        create_fields.addWidget(self.new_project_name, 1)
        self.new_project_folder = QLineEdit()
        self.new_project_folder.setPlaceholderText("Folder (optional)")
        self.new_project_folder.setAccessibleName("New Saarthi project folder")
        self.new_project_folder.setMinimumWidth(80)
        self.new_project_folder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        create_fields.addWidget(self.new_project_folder, 1)
        box.addLayout(create_fields)
        create_actions = QHBoxLayout()
        create_actions.setContentsMargins(0, 0, 0, 0)
        create_actions.addStretch(1)
        self.create_button = Button(
            "Create project", kind="secondary", icon_name="plus", colors=colors
        )
        self.create_button.clicked.connect(self.request_create_project)
        create_actions.addWidget(self.create_button)
        box.addLayout(create_actions)

        self.project_message = QLabel("")
        self.project_message.setWordWrap(True)
        self.project_message.setFont(self.fonts["small"])
        box.addWidget(self.project_message)
        self.project_error = QLabel("")
        self.project_error.setWordWrap(True)
        self.project_error.setFont(self.fonts["small"])
        self.project_error.setProperty("role", "error")
        box.addWidget(self.project_error)
        parent_layout.addWidget(card)

    def _build_task(self, parent_layout):
        colors = self.colors
        card = Card("plain")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 14)
        box.setSpacing(6)
        box.addWidget(heading_label("Development task"))
        intro = QLabel(
            "Describe the task in your own words. Review it, then confirm "
            "explicitly. JARVIS never submits a task by itself."
        )
        intro.setWordWrap(True)
        intro.setFont(self.fonts["small"])
        intro.setProperty("role", "muted")
        box.addWidget(intro)

        self.task_edit = QPlainTextEdit()
        self.task_edit.setObjectName("saarthiTaskInput")
        self.task_edit.setPlaceholderText(
            "Example: Build a student management system using Python and SQLite."
        )
        self.task_edit.setAccessibleName("Development task description")
        self.task_edit.setMinimumHeight(76)
        self.task_edit.setMaximumHeight(140)
        box.addWidget(self.task_edit)

        perm = QLabel(
            "Permissions for new tasks (fixed defaults):\n"
            "File writes: Not allowed\n"
            "Commands: Not allowed\n"
            "Automatic approval: Off\n"
            "MCP: Not allowed"
        )
        perm.setFont(self.fonts["small"])
        perm.setWordWrap(True)
        box.addWidget(perm)

        self.task_message = QLabel("")
        self.task_message.setWordWrap(True)
        self.task_message.setFont(self.fonts["small"])
        self.task_message.setProperty("role", "error")
        box.addWidget(self.task_message)

        row = QHBoxLayout()
        row.addStretch(1)
        self.review_button = Button(
            "Review task and permissions", kind="primary", colors=colors
        )
        self.review_button.setToolTip(
            "Prepare a Saarthi confirmation for the task in the box"
        )
        self.review_button.clicked.connect(self.request_task_submission)
        row.addWidget(self.review_button)
        box.addLayout(row)
        parent_layout.addWidget(card)

    def _build_runs(self, parent_layout):
        colors = self.colors
        card = Card("plain")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 14)
        box.setSpacing(8)
        box.addWidget(heading_label("Active and recent runs"))
        note = QLabel(
            "Updates arrive from the background Saarthi monitor. Progress is "
            "shown only when Saarthi reports real steps or status."
        )
        note.setWordWrap(True)
        note.setFont(self.fonts["small"])
        note.setProperty("role", "muted")
        box.addWidget(note)
        self.runs_empty = QLabel(
            "No Saarthi runs yet. Submitted tasks will appear here."
        )
        self.runs_empty.setWordWrap(True)
        self.runs_empty.setFont(self.fonts["small"])
        self.runs_empty.setProperty("role", "muted")
        box.addWidget(self.runs_empty)
        self.runs_container = QWidget()
        self.runs_layout = QVBoxLayout(self.runs_container)
        self.runs_layout.setContentsMargins(0, 0, 0, 0)
        self.runs_layout.setSpacing(8)
        box.addWidget(self.runs_container)
        parent_layout.addWidget(card)

    # -- worker helpers ------------------------------------------------
    def _worker(self):
        return getattr(getattr(self.app, "service", None), "saarthi", None)

    def _call_worker(self, method_name, *args):
        worker = self._worker()
        if worker is None:
            self._set_inline_message(
                "Saarthi integration is disabled. Set SAARTHI_ENABLED=true and "
                "SAARTHI_HOST_TOKEN, then restart JARVIS."
            )
            return False
        method = getattr(worker, method_name, None)
        if not callable(method):
            self._set_inline_message(
                "This Saarthi worker does not support that action."
            )
            return False
        try:
            accepted = bool(method(*args))
        except Exception:
            accepted = False
        if not accepted:
            self._set_inline_message(
                "That Saarthi action could not be queued. Wait for the current "
                "connection check or reload the connection."
            )
        return accepted

    def _set_inline_message(self, message):
        self.task_message.setText(str(message or ""))

    def _clear_transient_task_message(self):
        text = self.task_message.text()
        if text.startswith(
            (
                "Submitting task",
                "Sending approval",
                "Sending rejection",
                "Sending cancellation",
            )
        ):
            self.task_message.clear()

    # -- user commands -------------------------------------------------
    def request_check(self):
        worker = self._worker()
        if worker is None:
            self.refresh()
            return
        self.model.enabled = bool(getattr(worker.config, "enabled", self.model.enabled))
        if not self.model.enabled:
            self.refresh()
            return
        self.model.begin_check()
        self._call_worker("request_check")
        self.refresh()

    def request_projects(self):
        if self._call_worker("list_projects"):
            self.projects_empty.setText("Loading Saarthi projects…")
            self.projects_empty.setVisible(True)

    def refresh_projects_for_handoff(self):
        """Load Saarthi projects for a WTJSE handoff without page navigation."""

        worker = self._worker()
        if worker is None:
            return False
        config = getattr(worker, "config", None)
        if config is not None:
            self.model.enabled = bool(config.enabled)
        if not self.model.enabled:
            return False
        try:
            accepted = bool(worker.list_projects())
        except Exception:
            accepted = False
        if accepted:
            self.projects_empty.setText("Loading Saarthi projects…")
            self.projects_empty.setVisible(True)
        return accepted

    def _project_row_changed(self, current, _previous=None):
        if current is None:
            return
        project_id = current.data(Qt.UserRole)
        if project_id:
            self.model.select_project(project_id)
            self.refresh()

    def _project_row_activated(self, item):
        if item is not None:
            project_id = item.data(Qt.UserRole)
            if project_id:
                self.model.select_project(project_id)
                self.refresh()

    def request_create_project(self):
        name = self.new_project_name.text().strip()
        folder = self.new_project_folder.text().strip()
        if not name:
            self.project_error.setText("Enter a project name first.")
            return
        if self._call_worker("create_project", name, folder):
            self.project_error.setText("")
            self.project_message.setText("Creating Saarthi project…")

    def request_activation(self):
        project = self.model.selected_project()
        if project is None:
            self.project_error.setText("Select a Saarthi project first.")
            return
        if self._call_worker("request_activation", project["id"]):
            self.project_error.setText("")
            self.project_message.setText(
                "Preparing workspace activation confirmation for "
                f"{project.get('name') or project['id']}…"
            )

    def request_task_submission(self):
        task = self.task_edit.toPlainText().strip()
        if not task:
            self.task_message.setText("Enter a development task first.")
            return
        project = self.model.selected_project()
        if project is None:
            self.task_message.setText("Select a Saarthi project first.")
            return
        if len(task) > 5000:
            self.task_message.setText(
                "The task description is too long. Keep it under 5000 characters."
            )
            return
        if self._call_worker("request_task_submission", project["id"], task):
            self.task_message.setText(
                "Preparing the task confirmation. Nothing has been submitted yet."
            )

    def _project_for_run(self, record):
        project = record.get("project") or {}
        if project.get("name"):
            return project["name"]
        for item in self.model.projects:
            if item.get("id") == project.get("id"):
                return item.get("name") or item.get("id")
        return project.get("id") or "Unknown project"

    def request_run_approval(self, run_id):
        self._approval_intent.add(str(run_id))
        if not self._call_worker("request_run_approval", run_id):
            self._approval_intent.discard(str(run_id))

    def request_run_cancellation(self, run_id):
        self._cancel_intent.add(str(run_id))
        if not self._call_worker("request_run_cancellation", run_id):
            self._cancel_intent.discard(str(run_id))

    # -- dialogs -------------------------------------------------------
    def ask_confirm(self, title, text, *, confirm_label="Confirm", destructive=False):
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Warning if destructive else QMessageBox.Question)
        box.setText(text)
        yes = box.addButton(confirm_label, QMessageBox.AcceptRole)
        no = box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() is yes

    def ask_approval_choice(self, text):
        box = QMessageBox(self)
        box.setWindowTitle("Saarthi approval request")
        box.setIcon(QMessageBox.Question)
        box.setText(text)
        approve = box.addButton("Approve", QMessageBox.AcceptRole)
        reject = box.addButton("Reject", QMessageBox.DestructiveRole)
        cancel = box.addButton("Close", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is approve:
            return "approve"
        if clicked is reject:
            return "reject"
        return "cancel"

    def _maybe_handle_confirmations(self):
        if self._confirming or not self.isVisible():
            return
        self._confirming = True
        try:
            self._handle_activation_confirmation()
            self._handle_submission_confirmation()
            self._handle_approval_confirmation()
            self._handle_cancellation_confirmation()
        finally:
            self._confirming = False

    def _handle_activation_confirmation(self):
        confirmation = self.model.activation_confirmation
        if not confirmation or not confirmation.get("confirmation_id"):
            return
        project = confirmation.get("project") or {}
        name = project.get("name") or project.get("id") or "this project"
        location = project.get("folder_path") or project.get("folder") or project.get("id") or "not reported"
        text = (
            f"Activate the Saarthi Studio workspace for {name}?\n\n"
            f"Project name: {name}\n"
            f"Project location: {location}\n\n"
            "This will change Saarthi Studio's active workspace. It does not "
            "change JARVIS's own Code Studio workspace. JARVIS will verify that "
            "Saarthi reports the workspace as open."
        )
        accepted = self.ask_confirm(
            "Activate Saarthi workspace", text, confirm_label="Activate workspace"
        )
        self.model.activation_confirmation = None
        self._call_worker(
            "confirm_activation", confirmation["confirmation_id"], bool(accepted)
        )
        if not accepted:
            self.project_message.setText("Workspace activation was cancelled.")

    def _handle_submission_confirmation(self):
        confirmation = self.model.submission_confirmation
        if not confirmation or not confirmation.get("confirmation_id"):
            return
        project = confirmation.get("project") or {}
        name = project.get("name") or project.get("id") or "Unknown project"
        task = confirmation.get("task_description") or ""
        permissions = confirmation.get("permissions") or {}
        text = (
            "Submit this development task to Saarthi Studio?\n\n"
            f"Project: {name}\n"
            f"Task: {task}\n\n"
            f"File writes: {'allowed' if permissions.get('allowWrites') else 'not allowed'}\n"
            f"Commands: {'allowed' if permissions.get('allowCommands') else 'not allowed'}\n"
            f"Automatic approval: {'on' if permissions.get('autoApprove') else 'off'}\n"
            f"MCP: {'allowed' if permissions.get('allowMcp') else 'not allowed'}\n\n"
            "Only confirm if you want Saarthi Studio to start this task."
        )
        accepted = self.ask_confirm(
            "Confirm Saarthi task submission", text, confirm_label="Submit task"
        )
        self.model.submission_confirmation = None
        self._call_worker(
            "confirm_task_submission", confirmation["confirmation_id"], bool(accepted)
        )
        if not accepted:
            self.task_message.setText("Task submission was cancelled.")
        else:
            self.task_message.setText("Submitting task to Saarthi Studio…")

    def _handle_approval_confirmation(self):
        confirmation = self.model.approval_confirmation
        if not confirmation or not confirmation.get("confirmation_id"):
            return
        run_id = confirmation.get("run_id") or ""
        if run_id not in self._approval_intent:
            return
        self._approval_intent.discard(run_id)
        pending = confirmation.get("pending_action") or {}
        operation = pending.get("summary") or pending.get("tag") or "Unspecified operation"
        permissions = confirmation.get("permissions") or {}
        text = (
            "Saarthi Studio is requesting permission to run an operation.\n\n"
            f"Operation: {operation}\n"
            f"Task: {confirmation.get('task_description') or 'Unknown'}\n"
            f"Run ID: {run_id}\n\n"
            f"File writes: {'allowed' if permissions.get('allowWrites') else 'not allowed'}\n"
            f"Commands: {'allowed' if permissions.get('allowCommands') else 'not allowed'}\n"
            f"Automatic approval: {'on' if permissions.get('autoApprove') else 'off'}\n"
            f"MCP: {'allowed' if permissions.get('allowMcp') else 'not allowed'}\n\n"
            "Approve or reject only after you understand this operation."
        )
        choice = self.ask_approval_choice(text)
        self.model.approval_confirmation = None
        if choice == "approve":
            self._call_worker(
                "confirm_run_approval", confirmation["confirmation_id"], True
            )
            self.task_message.setText("Sending approval decision to Saarthi Studio…")
        elif choice == "reject":
            if self.ask_confirm(
                "Reject Saarthi operation",
                "Reject this requested operation?\n\n"
                f"Operation: {operation}\n\n"
                "Saarthi Studio will stop the run because the required action "
                "was rejected. This is an explicit rejection.",
                confirm_label="Reject operation",
                destructive=True,
            ):
                self._call_worker(
                    "confirm_run_approval", confirmation["confirmation_id"], False
                )
                self.task_message.setText("Sending rejection to Saarthi Studio…")

    def _handle_cancellation_confirmation(self):
        confirmation = self.model.cancellation_confirmation
        if not confirmation or not confirmation.get("confirmation_id"):
            return
        run_id = confirmation.get("run_id") or ""
        if run_id not in self._cancel_intent:
            return
        self._cancel_intent.discard(run_id)
        record = self.model.run(run_id) or {}
        project = self._project_for_run(record) if record else confirmation.get("project_id") or "Unknown"
        text = (
            "Cancel this Saarthi Studio run?\n\n"
            f"Task: {confirmation.get('task_description') or record.get('task_description') or 'Unknown'}\n"
            f"Project: {project}\n"
            f"Current status: {run_status_label(confirmation.get('status') or record.get('status'))}\n\n"
            "Cancellation may interrupt execution in the middle of a step. "
            "JARVIS will report the run as cancelled only after Saarthi Studio "
            "confirms it."
        )
        accepted = self.ask_confirm(
            "Cancel Saarthi run", text, confirm_label="Cancel run", destructive=True
        )
        self.model.cancellation_confirmation = None
        if accepted:
            self._call_worker("confirm_run_cancellation", confirmation["confirmation_id"])
            self.task_message.setText("Sending cancellation request to Saarthi Studio…")
        else:
            self.task_message.setText("Cancellation was not requested.")

    # -- events from the main window -----------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._maybe_handle_confirmations)

    def apply_event(self, event):
        result = self.model.apply_event(event)
        kind = event.get("type") if isinstance(event, dict) else ""
        if kind == "saarthi_submission_succeeded":
            self.task_edit.clear()
        if kind in (
            "saarthi_submission_succeeded",
            "saarthi_submission_failed",
            "saarthi_submission_outcome_unknown",
            "saarthi_submission_cancelled",
            "saarthi_run_succeeded",
            "saarthi_run_failed",
            "saarthi_run_cancelled",
            "saarthi_run_interrupted",
            "saarthi_run_final_output",
            "saarthi_approval_result",
            "saarthi_cancellation_result",
            "saarthi_cancellation_race",
        ):
            self._clear_transient_task_message()
        if result.get("notify"):
            self.last_notifications.extend(result["notify"])
        if result.get("changed"):
            self.refresh()
            if self.isVisible():
                QTimer.singleShot(0, self._maybe_handle_confirmations)
        self.sync_bridge_state()
        return result

    def chat_guidance(self, text):
        """Return a Saarthi chat reply for a clear development request.

        Text chat and voice input both call this method. It prepares a draft in
        this page. It never submits a task: the user must press the review
        button and answer the confirmation dialog.
        """

        if self._worker() is None:
            return None
        # A question about Saarthi runs is answered from stored run data.
        status_answer = run_status_answer(text, self.model, worker_available=True)
        if status_answer:
            return status_answer
        prepared = prepare_development_delegation(
            text, self.model, worker_available=True
        )
        if prepared["status"] == "not_development":
            return None
        guidance = development_chat_guidance(
            text, self.model, worker_available=True
        )
        if prepared["status"] == "ready" and self.model.draft_task:
            self.task_edit.setPlainText(self.model.draft_task)
        self.refresh()
        if prepared["status"] == "ready":
            try:
                self.task_edit.setFocus()
            except Exception:
                pass
        return guidance

    # -- WTJSE bridge handoff -----------------------------------------
    def bridge_snapshot(self):
        """Safe Saarthi state for the JARVIS WTJSE bridge coordinator."""

        model = self.model
        projects = []
        for item in model.projects:
            if not isinstance(item, dict):
                continue
            project_id = str(item.get("id") or "").strip()
            if not project_id:
                continue
            projects.append(
                {
                    "id": project_id[:128],
                    "name": str(item.get("name") or "")[:64],
                    "folder": str(item.get("folder") or "")[:4000],
                    "folder_path": str(item.get("folder_path") or "")[:4000],
                }
            )
        return {
            "enabled": bool(model.enabled),
            "worker_available": self._worker() is not None,
            "connected": bool(model.connected),
            "projects": projects,
            "active_project_id": str(model.active_project_id or ""),
            "selected_project_id": str(model.selected_project_id or ""),
        }

    def sync_bridge_state(self):
        coordinator = getattr(self.app, "wt_handoff", None)
        if coordinator is None:
            return
        try:
            coordinator.update_state(self.bridge_snapshot())
        except Exception:
            pass

    def apply_bridge_handoff(self, handoff):
        """Show a WTJSE draft for review. No submission is started."""

        if not isinstance(handoff, dict):
            return False
        task = str(handoff.get("task") or "").strip()
        if not task:
            return False
        project = handoff.get("project") if isinstance(handoff.get("project"), dict) else {}
        project_id = str(project.get("id") or "").strip()
        if project_id:
            self.model.select_project(project_id)
        self.model.draft_task = task
        self.task_edit.setPlainText(task)
        self.task_message.setText(
            "Handoff from WTJSE prepared in JARVIS. Review this draft and "
            "confirm submission explicitly. Nothing has been submitted yet."
        )
        self.refresh()
        try:
            self.task_edit.setFocus()
        except Exception:
            pass
        return True

    # -- theme ---------------------------------------------------------
    def apply_theme(self, colors, fonts):
        self.colors = colors
        self.fonts = fonts
        for label, token in (
            (getattr(self, "_header_subtitle", None), "muted"),
            (getattr(self, "connection_error_label", None), "error_text"),
            (getattr(self, "project_error", None), "error_text"),
            (getattr(self, "task_message", None), "error_text"),
            (getattr(self, "page_error", None), "error_text"),
            (getattr(self, "setup_hint", None), "muted"),
            (getattr(self, "connection_note", None), "muted"),
            (getattr(self, "projects_empty", None), "muted"),
            (getattr(self, "runs_empty", None), "muted"),
        ):
            if label is not None:
                label.setStyleSheet(f"color:{colors.get(token, colors['text'])};")
        self._runs_signature = None
        self._project_signature = None
        self.refresh()

    # -- rendering -----------------------------------------------------
    def refresh(self):
        if not hasattr(self, "connection_badge"):
            return
        worker = self._worker()
        if worker is not None:
            config = getattr(worker, "config", None)
            if config is not None:
                self.model.enabled = bool(config.enabled)
                self.model.host_url = str(config.base_url)
        model = self.model
        if not model.enabled:
            model.connection = {
                "key": "disabled",
                "label": "Disabled",
                "kind": "muted",
            }
        colors = self.colors

        if hasattr(self.app, "prefs") and self.app.prefs.get("nav_section") == "saarthi":
            self.setup_hint.setText(
                "Saarthi Studio is the development engine. JARVIS Code Studio "
                "continues to use its own workspace and files."
            )
        else:
            self.setup_hint.setText(
                "Find development tasks, workspace activation, approvals and "
                "run results here."
            )
        self.connection_badge.setText(model.connection_label())
        self.connection_badge.setProperty("kind", model.connection["kind"])
        self.connection_badge.style().unpolish(self.connection_badge)
        self.connection_badge.style().polish(self.connection_badge)
        self.check_button.setEnabled(model.enabled and worker is not None)
        self.check_button.setText("Check connection" if model.connected else "Reconnect")
        self.enabled_label.setText(
            "Integration enabled." if model.enabled else "Integration disabled."
        )
        self.host_label.setText(f"Host API address: {model.host_url or 'Not configured'}")
        self.tls_label.setText(f"TLS verification: {model.tls_status}")
        self.last_connected_label.setText(
            f"Last successful connection: {_short_time(model.last_connected_at)}"
        )
        self.connection_error_label.setText(model.connection_error)
        self.connection_error_label.setVisible(bool(model.connection_error))
        self.page_error.setText(model.last_error)
        self.page_error.setVisible(bool(model.last_error))
        if not model.enabled:
            note = (
                "Saarthi is off by default. Set SAARTHI_ENABLED=true, "
                "SAARTHI_HOST_API_URL, and SAARTHI_HOST_TOKEN in the environment, "
                "then restart JARVIS. The token is never shown or stored here."
            )
        elif worker is None:
            note = (
                "Saarthi configuration is not valid. Check the environment "
                "variables and restart JARVIS."
            )
        else:
            note = (
                "Connection checks run in the background over HTTPS on this "
                "computer only. JARVIS never disables TLS verification or "
                "trusts unknown certificates."
            )
        self.connection_note.setText(note)

        self._refresh_projects()
        self._refresh_runs()
        self.review_button.setEnabled(worker is not None and model.enabled)
        self.create_button.setEnabled(worker is not None and model.enabled)
        self.refresh_projects_button.setEnabled(worker is not None and model.enabled)
        self.activate_button.setEnabled(
            worker is not None and model.enabled and model.selected_project() is not None
        )
        self.sync_bridge_state()

    def _refresh_projects(self):
        model = self.model
        active = model.active_project()
        if active:
            self.active_workspace_label.setText(
                "Active Saarthi workspace: "
                f"{active.get('name') or active.get('id')} "
                f"({active.get('folder_path') or active.get('folder') or active.get('id')})"
            )
        else:
            self.active_workspace_label.setText(
                "Active Saarthi workspace: not confirmed by Saarthi yet."
            )
        self.project_message.setText(model.project_message)
        self.project_error.setText(model.project_error)
        signature = (
            tuple(
                (item.get("id"), item.get("name"), item.get("folder"), item.get("folder_path"))
                for item in model.projects
            ),
            model.selected_project_id,
            model.active_project_id,
        )
        if signature == self._project_signature:
            return
        self._project_signature = signature
        self.project_list.blockSignals(True)
        self.project_list.clear()
        for item in model.projects:
            label = item.get("name") or item.get("id")
            if item.get("id") == model.active_project_id:
                label += "  (active)"
            row = QListWidgetItem(label)
            row.setData(Qt.UserRole, item.get("id"))
            tip = str(label)
            folder_text = item.get("folder_path") or item.get("folder")
            if folder_text:
                tip += f"\n{folder_text}"
            row.setToolTip(tip)
            self.project_list.addItem(row)
            if item.get("id") == model.selected_project_id:
                self.project_list.setCurrentItem(row)
        self.project_list.blockSignals(False)
        has_projects = bool(model.projects)
        self.project_list.setVisible(has_projects)
        self.projects_empty.setVisible(not has_projects)

    def _runs_signature_value(self):
        parts = []
        for record in self.model.sorted_runs():
            final = record.get("final_output") or {}
            parts.append(
                (
                    record.get("run_id"),
                    record.get("status"),
                    record.get("updated_ts"),
                    len(record.get("completed_steps") or []),
                    (record.get("running_step") or {}).get("seq")
                    if isinstance(record.get("running_step"), dict) else None,
                    record.get("task_description"),
                    record.get("error"),
                    final.get("available"),
                    final.get("reason"),
                )
            )
        return tuple(parts)

    def _refresh_runs(self):
        runs = self.model.sorted_runs()
        self.runs_empty.setVisible(not runs)
        signature = self._runs_signature_value()
        if signature == self._runs_signature:
            return
        self._runs_signature = signature
        while self.runs_layout.count():
            item = self.runs_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for record in runs:
            self.runs_layout.addWidget(self._run_card(record))

    def _run_card(self, record):
        colors = self.colors
        card = Card("alt")
        box = QVBoxLayout(card)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(4)

        top = QHBoxLayout()
        title = QLabel(record.get("task_description") or "Saarthi task")
        title.setFont(self.fonts["bold"])
        title.setWordWrap(True)
        title.setMinimumWidth(0)
        top.addWidget(title, 1)
        status = record.get("status") or ""
        badge = Badge(
            f"{run_status_symbol(status)} {run_status_label(status)}",
            run_status_kind(status),
        )
        top.addWidget(badge, 0, Qt.AlignTop)
        box.addLayout(top)

        def _card_label(text, small=False):
            label = QLabel(text)
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            if small:
                label.setFont(self.fonts["small"])
            return label

        project_name = self._project_for_run(record)
        box.addWidget(_card_label(f"Project: {project_name}"))
        run_label = _card_label(f"Run ID: {record.get('run_id') or 'Unknown'}", small=True)
        run_label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        box.addWidget(run_label)

        current = record.get("running_step")
        if isinstance(current, dict):
            box.addWidget(_card_label(
                f"Current step: {current.get('action', '')} — {current.get('summary', '')}"
            ))
        elif status == "queued":
            position = record.get("queue_position")
            box.addWidget(_card_label(
                "Current step: waiting to start"
                + (f" (queue position {position})" if position else "")
            ))
        else:
            box.addWidget(_card_label("Current step: none reported"))

        steps = record.get("completed_steps") or []
        if steps:
            recent = steps[-3:]
            lines = "\n".join(
                f"✓ {step.get('seq', '?')}. {step.get('summary') or step.get('action', '')}"
                for step in recent
            )
            completed_label = QLabel(f"Newly completed steps:\n{lines}")
            completed_label.setWordWrap(True)
            completed_label.setFont(self.fonts["small"])
            box.addWidget(completed_label)
        if record.get("last_update"):
            box.addWidget(_card_label(f"Last update: {record.get('last_update')}"))
        if record.get("pending_action"):
            pending = record["pending_action"]
            box.addWidget(_card_label(
                "Approval request: "
                + (pending.get("summary") or pending.get("tag") or "Action waiting")
            ))
        if record.get("error"):
            error = QLabel(f"Error: {record['error']}")
            error.setWordWrap(True)
            error.setProperty("role", "error")
            box.addWidget(error)
        final = record.get("final_output")
        if isinstance(final, dict):
            if final.get("available"):
                box.addWidget(_card_label(
                    "Final output: available. Open details to read the exact result."
                ))
            elif final.get("received") or status == "succeeded":
                box.addWidget(_card_label(
                    "Final output: not available. The run succeeded, but its "
                    "output could not be retrieved."
                ))
        if record.get("monitoring_error"):
            box.addWidget(_card_label(
                f"Monitoring: {record['monitoring_error']}"
            ))

        actions_host = FlowWidget(spacing=6, row_spacing=6)
        actions = actions_host.flow
        details = Button("View details", kind="secondary", colors=colors)
        details.setToolTip(f"Open details for run {record.get('run_id')}")
        details.clicked.connect(
            lambda _checked=False, rid=record.get("run_id"): self.show_run_details(rid)
        )
        actions.addWidget(details)
        if status == "awaiting_approval":
            approve = Button("Review approval", kind="primary", colors=colors)
            approve.clicked.connect(
                lambda _checked=False, rid=record.get("run_id"):
                self.request_run_approval(rid)
            )
            actions.addWidget(approve)
        if status in ACTIVE_CANCELLABLE_STATUSES:
            cancel = Button(
                "Cancel run", kind="danger", icon_name="trash", colors=colors
            )
            cancel.setToolTip(
                "Ask Saarthi to cancel this run after explicit confirmation"
            )
            cancel.clicked.connect(
                lambda _checked=False, rid=record.get("run_id"):
                self.request_run_cancellation(rid)
            )
            actions.addWidget(cancel)
        box.addWidget(actions_host)
        return card

    def show_run_details(self, run_id):
        record = self.model.run(run_id)
        if record is None:
            return None
        dialog = RunDetailsDialog(record, self.colors, self.fonts, self)
        dialog.exec()
        return dialog
