# Saarthi Studio Integration (Phase 3.1 through Phase 3.4)

This document describes the JARVIS side of the Phase 3.1 connection foundation,
Phase 3.2 project and workspace management, Phase 3.3 development task
submission, and Phase 3.4 background task monitoring. JARVIS and Saarthi Studio
remain separate repositories and separate applications. JARVIS talks to
Saarthi Studio only through Saarthi's existing authenticated HTTPS Host API.

> **Status: connection foundation, project management, confirmed task
> submission and read-only background monitoring.** JARVIS can check whether a
> configured local Saarthi Studio Host API is reachable, authenticate, read its
> API version and capabilities, verify `features.agent_runs == true`, list
> projects, create a project, request explicit-confirmation activation of a
> project's workspace, submit one development task after explicit confirmation,
> and poll submitted runs for status, progress, approval notices, and final
> output. It does **not** execute approvals or rejections, cancel runs, retry
> or resume runs, approve actions, write files, run commands, or enable
> `allowWrites`, `allowCommands`, `autoApprove`, or `allowMcp`. There are no
> Saarthi UI controls or voice commands yet. Full JARVIS/Saarthi integration is
> not complete.

## Configuration

The integration is **disabled by default**. JARVIS does not contact Saarthi when
it is disabled.

Defaults are defined in `config/settings.py` and validated strictly in
`app/saarthi/config.py`. Phase 3.4 does not change any configuration rule.

| Environment variable | Default | Notes |
| --- | --- | --- |
| `SAARTHI_ENABLED` | `false` | Must be `true` or `false`. No connection is attempted while disabled. |
| `SAARTHI_HOST_API_URL` | `https://127.0.0.1:8766` | HTTPS origin only. Loopback IP address (`127.0.0.0/8`, `::1`) or `localhost` only. No path other than `/`, no query, no fragment, no userinfo. |
| `SAARTHI_HOST_TOKEN` | unset | Required when enabled. Read **only** from the environment. Not stored in settings, preferences, documentation, or logs. |
| `SAARTHI_VERIFY_TLS` | `true` | Only `true` is accepted. TLS certificate verification cannot be disabled. |
| `SAARTHI_CA_CERT_PATH` | unset | Optional path to an existing CA certificate bundle (PEM). Empty uses the system trust store. |
| `SAARTHI_CONNECT_TIMEOUT` | `2` | Connection timeout in seconds. Must be a positive finite number. |
| `SAARTHI_READ_TIMEOUT` | `10` | Read timeout in seconds. Must be a positive finite number. |
| `SAARTHI_POLL_INTERVAL` | `2` | Background poll interval in seconds. Must be finite; clamped to `1`–`10` seconds. |

Malformed configuration is rejected with `SaarthiConfigError`. Configuration
errors never include the token value. When integration is enabled from
`DesktopService` and configuration is invalid, JARVIS posts a safe
`saarthi_status` event with `error_category: "configuration"` and keeps running
normally.

### Setting the token without publishing it

Use a session environment variable, a secret manager, or your operating
system's user environment store. Never write the token into a tracked file,
screenshot, chat message, issue, or log.

Windows PowerShell (session only; the value is not written to configuration
files):

```powershell
$env:SAARTHI_ENABLED = "true"
$env:SAARTHI_HOST_API_URL = "https://127.0.0.1:8766"
$env:SAARTHI_HOST_TOKEN = Read-Host "Saarthi Host API token"
$env:SAARTHI_VERIFY_TLS = "true"
# Optional, for a private CA:
# $env:SAARTHI_CA_CERT_PATH = "C:\path\to\ca.pem"
```

macOS / Linux shell (session only):

```sh
export SAARTHI_ENABLED=true
export SAARTHI_HOST_API_URL="https://127.0.0.1:8766"
export SAARTHI_VERIFY_TLS=true
read -r -s -p "Saarthi Host API token: " SAARTHI_HOST_TOKEN; echo
export SAARTHI_HOST_TOKEN
```

Then start JARVIS normally (`.venv\Scripts\python.exe -m app.main`). Do not
echo or print `SAARTHI_HOST_TOKEN` after setting it. Restart the process after
changing environment variables.

The token is issued and configured in Saarthi Studio. JARVIS never generates,
stores, or displays it.

## Security behavior

- HTTPS only; plain HTTP URLs are rejected.
- Loopback only; non-loopback hosts are rejected.
- Certificate verification is always on. `SAARTHI_VERIFY_TLS=false` and any
  non-`true` value are rejected.
- A custom CA bundle can be supplied with `SAARTHI_CA_CERT_PATH`.
- HTTP redirects are not followed.
- The bearer token is sent only in the `Authorization` header to the verified
  endpoints listed below. No token is placed in URLs, JSON bodies, files, logs,
  or events.
- Tokens are excluded from config `repr`/`str`, status events, project events,
  exception messages, and server-provided error messages. Bearer-like strings
  and raw response bodies are not exposed in errors.
- Project creation and workspace activation send one POST request only. JARVIS
  never retries a POST after a timeout, transport error, HTTP error, malformed
  response, or invalid activation response.
- Configuration, connection, and project errors use distinct categories:
  `connection_refused`, `timeout`, `tls`, `authentication`, `forbidden`,
  `not_found`, `rate_limit`, `server`, `http`, `invalid_response`,
  `validation`, `operation_in_progress`, `confirmation_required`,
  `workspace_not_open`, and `configuration`.

## Verified API contract

The Phase 2 Saarthi Studio Host API contract (Saarthi Studio
`app/src/server/host_api.rs` and the project handlers in `app/src/main.rs`)
defines these project routes. JARVIS uses only these exact paths, methods, and
fields.

### Project listing

`GET /api/host/v1/projects`

Response body:

```json
{
  "ok": true,
  "active": "project-id-or-empty",
  "projects": [
    {
      "id": "project-id",
      "name": "Project name",
      "folder": "/path/to/workspace",
      "folder_path": "/path/to/workspace",
      "created_at": 1.0,
      "updated_at": 2.0,
      "archived": false,
      "archived_at": null,
      "thinking": "",
      "model": "",
      "token_budget": 0
    }
  ]
}
```

JARVIS validates the response structure, types, project identity fields,
timestamps, archived flag, preferences, token budget, and duplicate project IDs.
An empty `projects` array is valid. A malformed response is rejected with
`SaarthiInvalidResponseError`. JARVIS does not invent project details or
workspace state.

### Project creation

`POST /api/host/v1/projects`

Request body:

```json
{
  "name": "Project name",
  "folder": "/path/to/workspace"
}
```

`name` is the mandatory field. `folder` is optional in the Saarthi contract;
JARVIS sends an empty string when no folder is supplied. JARVIS validates before
sending:

- The name must be text, must contain no control characters, must not be empty
  after whitespace normalization, and must be at most 64 characters. JARVIS
  normalizes repeated whitespace before sending.
- The folder must be text, must contain no control characters, and must be at
  most 4000 characters. Leading and trailing whitespace is removed.

Saarthi returns HTTP 201 with:

```json
{
  "ok": true,
  "id": "project-id",
  "name": "Project name",
  "folder": "/path/to/workspace",
  "folder_path": "/path/to/workspace",
  "project": {
    "id": "project-id",
    "name": "Project name",
    "folder": "/path/to/workspace",
    "folder_path": "/path/to/workspace"
  }
}
```

JARVIS validates the top-level and nested project identity, checks that they
match, and checks that the returned name and folder match the request. Creation
never activates the project.

### Workspace activation

`POST /api/host/v1/projects/{id}/activate`

Request body: `{}` (matching the Phase 2 host client). JARVIS URL-encodes the
project ID as one path segment and validates that the ID is a bounded safe
identifier before sending.

Saarthi responds with HTTP 200 in both success and workspace-open-failure cases:

```json
{
  "ok": true,
  "id": "project-id",
  "name": "Project name",
  "folder": "/path/to/workspace",
  "folder_path": "/path/to/workspace",
  "workspace": {
    "open": true,
    "name": "Workspace name",
    "path": "/displayed/workspace/path"
  }
}
```

or:

```json
{
  "ok": true,
  "id": "project-id",
  "name": "Project name",
  "folder": "/path/to/workspace",
  "folder_path": "/path/to/workspace",
  "workspace": {
    "open": false,
    "message": "Optional reason"
  }
}
```

JARVIS accepts activation only when:

1. The response is a valid JSON object with `ok == true`.
2. The returned project ID matches the requested and confirmed project.
3. The returned name and folder match the confirmed project.
4. `workspace` is an object and `workspace.open` is the boolean `true`.
5. `workspace.name` and `workspace.path` are non-empty strings.

An HTTP 200 response with `ok == true` and `workspace.open == false` is treated
as an unsuccessful activation and reported with `SaarthiWorkspaceActivationError`
(category `workspace_not_open`). An HTTP 200 response with an invalid shape or a
missing/invalid `workspace.open` is rejected with
`SaarthiInvalidResponseError`. JARVIS never assumes that HTTP 200 means the
workspace is ready.

### Development task submission (Phase 3.3)

Verified from Saarthi Studio's authoritative `app/src/agent/agent.rs` and
`app/src/server/host_api.rs`: JARVIS uses only `POST /api/host/v1/runs` for task
creation and `GET /api/host/v1/runs` to inspect recent runs after an ambiguous
POST outcome. It does not use `GET /api/host/v1/runs/{id}` in this phase.

Request body sent by JARVIS has exactly these fields:

```json
{
  "goal": "<trimmed task description, 1..5000 characters>",
  "allowWrites": false,
  "allowCommands": false,
  "autoApprove": false,
  "allowMcp": false
}
```

`goal` is required, must be non-empty after trimming, and is limited to 5000
characters. The four permission booleans are explicit and are always sent as
`false` in Phase 3.3. JARVIS does not send optional Saarthi fields such as
`skill`, `model`, `maxSteps`, or `profile`, and does not send project/workspace
fields because Saarthi associates a run with its server-side active project and
open workspace.

Successful submission response (HTTP 200):

```json
{"ok": true, "run": {"id": "<UUID v4>", "status": "queued", "queuePosition": 1}}
```

JARVIS validates `ok == true`, a canonical UUID v4 run ID, a known status, and
`queuePosition` (positive integer or `null`). If the response includes
`projectId`, it must match the confirmed project ID; Saarthi's current response
has no project association field. Known run statuses are `queued`, `running`,
`awaiting_approval`, `paused`, `succeeded`, `failed`, `cancelled`, and
`interrupted`.

`GET /api/host/v1/runs` returns `{"runs": [...]}` (newest 50, no top-level
`ok`). Each run includes `id`, `projectId`, `goal`, `status`, `createdAt`,
`allowWrites`, `allowCommands`, `autoApprove`, and `allowMcp`, among other
fields. JARVIS validates these fields and compares project association, exact
task description, safe permission flags, and creation time to reconcile an
ambiguous POST.

JARVIS preflight requires the selected project to exist, match the confirmed
identity, not be archived, be the active project reported by
`GET /api/host/v1/projects`, and have a non-empty workspace folder. The project
list response does not expose an explicit workspace-open flag. If Saarthi still
rejects a POST with HTTP 400/409/422 (for example because the workspace is not
open), JARVIS reports it as a server rejection and does not invent a cause.

### Run detail and monitoring (Phase 3.4)

Verified from Saarthi Studio's authoritative `get_run` handler and
`run_json`/step query in `app/src/agent/agent.rs`:

- JARVIS uses `GET /api/host/v1/runs/{id}` for monitoring. There is no query
  parameter and no dedicated agent-run SSE endpoint; monitoring uses polling.
- The path ID is a canonical lowercase UUID v4. JARVIS validates it before any
  request and rejects invalid IDs without network access.
- The detail response is the run object (no top-level `ok`) plus these fields:
  `id`, `projectId`, `goal`, `status`, `allowWrites`, `allowCommands`,
  `autoApprove`, `allowMcp`, `steps` (count), `createdAt`, `updatedAt`,
  `pendingAction` (`null` or `{"tag": "...", "summary": "..."}`), `error`,
  `queuePosition`, `startedAt`, `stepList`, and optional `worktree`.
- `stepList` is ordered by step number. Each step has `seq`, `action`,
  `summary`, `output`, `at`, `hasCheckpoint`, and `status`. Saarthi uses
  `status: "running"` only for an in-flight placeholder step; completed steps
  have `status: ""`. Saarthi deletes the running placeholder when the real
  step lands.
- Helpful step actions include `read`, `list`, `write`, `command`, `verify`,
  `review`, `think`, `done`, and `fail`, but JARVIS does not assume a fixed
  action list.
- There is no dedicated final report field. The final output is the final
  completed `done` step's `output` string.
- Unknown run IDs return HTTP 404 with `{"error": "No such run."}`. The host
  bearer wall and standard error envelopes apply as in earlier phases.

JARVIS validates the full detail structure: run ID matches the requested ID,
project ID is non-empty, status is one of the eight documented statuses,
permission flags are booleans, timestamps are numeric, `pendingAction` is valid,
`steps` matches `stepList`, step numbers are unique, step status is `""` or
`"running"`, and step output is text or `null`. Step lists are sorted by `seq`
for progress handling. An unknown run status or malformed detail is an invalid
response, never successful completion.

### Error behavior

The client handles the three Phase 3.1 error body shapes plus the string error
shape used by Saarthi's merged project handlers:

- Standard host envelope: `{"error": {"code", "message", "request_id"}}`.
- Compact guard envelope (for example HTTP 429 and 503):
  `{"error": {"code", "message"}}` with optional `Retry-After` seconds.
- Non-JSON or empty error body.
- Merged-handler string error: `{"error": "No such project."}` (for example
  HTTP 404).

Mapped failures include:

| Condition | Exception / category |
| --- | --- |
| Saarthi offline / connection refused | `SaarthiConnectionError` / `connection_refused` |
| Connection or read timeout | `SaarthiTimeoutError` / `timeout` |
| TLS verification failure | `SaarthiTLSError` / `tls` |
| HTTP 401 | `SaarthiAuthenticationError` / `authentication` |
| HTTP 403 | `SaarthiForbiddenError` / `forbidden` |
| HTTP 404 / missing project | `SaarthiNotFoundError` / `not_found` |
| HTTP 429 with `Retry-After` | `SaarthiRateLimitError` / `rate_limit` |
| HTTP 503 with `Retry-After` | `SaarthiServerError` / `server` |
| Other HTTP failure | `SaarthiHttpError` / `http` |
| Malformed JSON or unexpected payload | `SaarthiInvalidResponseError` / `invalid_response` |
| Invalid local project input | `SaarthiValidationError` / `validation` |
| Duplicate overlapping mutation on one client | `SaarthiOperationInProgressError` / `operation_in_progress` |
| Activation or submission without valid user approval | `SaarthiConfirmationRequiredError` / `confirmation_required` |
| HTTP 200 activation with `workspace.open == false` | `SaarthiWorkspaceActivationError` / `workspace_not_open` |
| Invalid project identity/context (archived, inactive, changed) | `SaarthiProjectContextError` / `invalid_project_context` |
| Missing / empty project workspace folder | `SaarthiWorkspaceNotOpenError` / `workspace_not_open` |
| HTTP 400/409/422 validation rejection on task POST | `SaarthiSubmissionRejectedError` / `submission_rejected` |
| Ambiguous task POST outcome requiring inspection | `SaarthiSubmissionOutcomeUnknownError` / `submission_outcome_unknown` |

## Explicit workspace activation confirmation

Workspace activation changes Saarthi Studio's active workspace. JARVIS treats
it as a separate permission from file-write and command-execution permissions.
It never grants either of those permissions.

Activation uses a mandatory two-step flow:

1. **Resolve and show.** `SaarthiConnectionWorker.request_activation(project_id)`
   queues a GET project list request on the worker thread, finds the exact
   project by ID, and emits `saarthi_activation_confirmation_required`. The event
   contains a single-use `confirmation_id`, the exact project details, and a
   prompt with the project name, ID, folder, and a statement that activation
   does not grant file-write or command permission. No activation POST is sent.
2. **Ask the user.** The caller must show this prompt to the user and pass the
   user's explicit answer to
   `SaarthiConnectionWorker.confirm_activation(confirmation_id, approved)`.

Only `approved is True` with the matching pending confirmation ID sends the
activation POST. `approved is False` emits `saarthi_activation_cancelled` and
sends no activation request. The confirmation is single-use in the worker and
in the client. A confirmation without a matching pending prompt, or a reused
confirmation, is rejected. The client also rejects
`SaarthiClient.activate_project()` when it receives no confirmation, a
confirmation with `approved` not `true`, or a confirmation for a different
project.

JARVIS never activates a project during startup, after project creation, or
without this explicit confirmation. The Phase 3.1 approach remains: no new Qt
UI controls or voice commands are added in Phase 3.2. The confirmation prompt
is delivered through the worker event queue for a future UI or voice consumer.
Existing JARVIS UI code ignores unknown event types, so existing UI behavior is
unchanged.

## Explicit development task submission and duplicate protection

Submitting a development task creates an agent run, so JARVIS requires a
mandatory two-step confirmation even if the user described the task:

1. **Resolve and show.** `SaarthiConnectionWorker.request_task_submission(
   project_id, task_description)` performs only GET requests on the worker
   thread, validates the task description and project/workspace context, and
   emits `saarthi_submission_confirmation_required`. The event contains a
   single-use `confirmation_id`, project details, the full task description,
   all four permission defaults, and a prompt showing the project name, project
   ID, workspace folder, full task description, that a development agent run
   will be created, and that Saarthi's approval mechanism is preserved. No
   task POST is sent.
2. **Ask the user.** The caller shows this prompt and passes the answer to
   `SaarthiConnectionWorker.confirm_task_submission(confirmation_id, approved)`.
   `approved is False` emits `saarthi_submission_cancelled`, sends no POST, and
   reports that submission was cancelled. Only `approved is True` emits
   `saarthi_submission_started` and calls the client
   `submit_development_task()` method once.

`SaarthiClient.prepare_task_submission()` only GETs projects and returns a
`TaskSubmissionProposal`; `submit_development_task()` requires an approved,
project-matching, task-matching confirmation with the fixed safe permissions.
Confirmations are single-use in both the worker and the client. The description
is never submitted as an implicit side effect of describing it.

Permissions stay fixed at the Phase 2 defaults: `allowWrites=false`,
`allowCommands=false`, `autoApprove=false`, and `allowMcp=false`. The
`TaskPermissions` type rejects any attempt to set a field to `true` or a
non-boolean. JARVIS never grants file-write or command permission, never enables
automatic approval, and preserves Saarthi's own approval gates; an initial
`awaiting_approval` status is returned as-is without any approval call.

Because Saarthi has no idempotency key, JARVIS never blindly repeats a task
POST. On a timeout, connection close, HTTP 5xx other than 503, malformed JSON,
invalid run ID, or other malformed 2xx response, JARVIS performs one
`GET /api/host/v1/runs` inspection and compares exact project ID, task
description, all four permission flags (all false), and creation time within a
small clock-skew window:

- Exactly one plausible match: JARVIS adopts it only after full run-entry
  validation and reports a structured result with `adopted_existing: true`,
  `possible_existing_submission: true`, and `confirmed_by: "recent_runs"`.
- No match, multiple matches, or a failed/malformed inspection: JARVIS raises
  `SaarthiSubmissionOutcomeUnknownError` and reports `submission_outcome_unknown`
  with the inspection reason. It asks the user to inspect Saarthi Studio before
  attempting another submission.
- HTTP 503 with `Retry-After` and HTTP 429 with `Retry-After` are reported
  directly with the `Retry-After` value and are not treated as ambiguous POST
  outcomes. HTTP 400/409/422 server validation errors are reported as
  `submission_rejected`. Authentication (401), permission (403), and TLS
  verification failures are reported accurately without exposing the token.
- A successful result is reported only after a valid run ID and successful
  response validation, or after the inspected single-run adoption above; no
  progress polling or monitoring is implemented in Phase 3.3.

## Background task monitoring (Phase 3.4)

`SaarthiConnectionWorker` polls `GET /api/host/v1/runs/{id}` on the existing
daemon worker thread. No second threading system is added. Polling uses the
configured `SAARTHI_POLL_INTERVAL` clamped to 1–10 seconds. Normal polling waits
the full interval between requests after each response. A successful run
submission automatically starts monitoring for the returned run ID when the
client supports run detail; `start_run_monitoring(run_id, ...)` (also
`monitor_run`) can start monitoring explicitly, and `stop_run_monitoring(run_id)`
can stop it safely. Duplicate polling loops for the same run ID are rejected.
Multiple run IDs are kept independently in a dictionary and polled one at a
time in due-time order on the same worker thread.

Status handling:

- `queued`: report waiting to start (with queue position when available) and
  continue monitoring.
- `running`: report that Saarthi is working and continue monitoring.
- `awaiting_approval`: emit a status event and an approval-required event with
  the run ID and `pendingAction` tag/summary. Monitoring continues. JARVIS does
  not approve or reject, does not call Saarthi approval endpoints, and does not
  change permission flags.
- `paused`: report paused and continue monitoring; paused is not terminal.
- `succeeded`: stop polling, emit a succeeded event, locate the final completed
  `done` step, and emit the final output event. If the `done` step or its output
  is missing/empty, report that the run succeeded but final output could not be
  retrieved; preserve the run ID and do not invent a report.
- `failed`: stop polling and report failure with the available error text
  redacted for tokens.
- `cancelled`: stop polling and report cancellation.
- `interrupted`: stop polling and report interruption. JARVIS does not restart
  the run.
- Unknown status: rejected by the client as an invalid response; the worker
  reports a monitoring error and never treats it as success.

Progress handling:

- Completed steps are steps whose status is not `running`.
- New completed steps are detected by step number greater than the last
  processed completed step number. Steps are reported in ascending order.
- A currently running step is included when Saarthi exposes one.
- A progress event is emitted only when there are new completed steps or the
  running step changes. Repeated polling responses do not repeat progress.
- Events include concise step summaries, not step output. JARVIS does not
  invent a progress percentage and does not treat a created step as complete.

Network handling and safe GET retries:

- GET polling is safe to retry on later scheduled polls. JARVIS never creates a
  new run or resubmits a task when monitoring fails.
- Timeouts, connection failures, HTTP 429, HTTP 503, other 5xx responses,
  malformed JSON, and invalid responses are temporary monitoring errors. The
  worker emits one error event per distinct error signature and retries at the
  normal interval. For valid HTTP 429/503 `Retry-After`, the next poll waits at
  least the polling interval and at most 60 seconds.
- Authentication failure, permission denied, run not found, TLS failure,
  configuration/validation failure, run ID mismatch, and project mismatch stop
  monitoring for that run. JARVIS emits a monitoring error and a monitoring
  stopped event, persists the stopped state, and does not change the run's
  status or permissions.
- Monitoring errors never change Saarthi permissions and never approve or
  reject an action.

## Persistence and recovery (Phase 3.4)

JARVIS has no prior run store. Phase 3.4 adds a small JSON store in
`app/saarthi/store.py`, using the same atomic JSON file pattern as the existing
conversation store. The default file is `memory/saarthi_runs.json`. It stores
only safe monitoring metadata per run:

- run ID (validated canonical UUID v4),
- project identity (`id`, `name`, `folder`, `folder_path`),
- bounded task description (bearer tokens removed before saving),
- last known run status,
- last processed completed step sequence and action,
- monitoring state (`watching`, `stopped`, or `terminal`),
- last update timestamp.

It never stores bearer tokens, step output, or private execution data. Store
reads ignore malformed files and invalid records. On worker start, records in
`watching` state with a valid run ID and a non-terminal status are resumed on
the same worker thread with `recovered: true` in the monitoring-started event.
Terminal records, stopped records, and invalid run IDs are not resumed. A
terminal run is never restarted, and recovery never submits or resubmits a task.
Recovery runs only inside the existing single worker; duplicate monitoring
loops and duplicate starts are rejected. Worker shutdown during polling stops
events safely and leaves non-terminal `watching` records for recovery.

## Background worker and events

`SaarthiConnectionWorker` (`app/saarthi/worker.py`) extends the existing
JARVIS daemon-thread + `queue.Queue` architecture. It imports no Qt modules and
never touches widgets.

Worker methods (all return `False` when the worker is stopped, disabled, closed,
or the same operation is already queued or running):

| Method | Behavior |
| --- | --- |
| `list_projects()` | Queue `GET /api/host/v1/projects` |
| `create_project(name, folder="")` | Queue `POST /api/host/v1/projects`; never activates |
| `request_activation(project_id)` | Queue project resolution and emit confirmation prompt; never sends activation POST |
| `confirm_activation(confirmation_id, approved)` | Queue explicit yes/no answer; only `True` sends activation POST |
| `request_task_submission(project_id, task_description)` | Queue task/project resolution and emit submission confirmation prompt; never sends task POST |
| `confirm_task_submission(confirmation_id, approved)` | Queue explicit yes/no answer; only `True` sends one task POST |
| `start_run_monitoring(run_id, ...)` / `monitor_run(...)` | Queue read-only monitoring for a valid run ID; rejects duplicate active loops |
| `stop_run_monitoring(run_id)` | Queue a safe stop of one monitoring loop without changing the run |

Events use clear types:

| Event type | Meaning |
| --- | --- |
| `saarthi_status` | Existing Phase 3.1 connection status event, unchanged |
| `saarthi_projects` | Project list success: `{"ok": true, "active": "...", "projects": [...]}` |
| `saarthi_project_created` | Project creation success: `{"ok": true, "project": {...}, "activated": false}` |
| `saarthi_activation_confirmation_required` | Confirmation prompt: `{"ok": true, "confirmation_id": "...", "project": {...}, "prompt": "...", "requires_confirmation": true}` |
| `saarthi_activation_cancelled` | User cancelled: `{"ok": true, "cancelled": true, "confirmation_id": "...", "project": {...}, "activated": false}` |
| `saarthi_activation` | Verified activation success: `{"ok": true, "activated": true, "project_id": "...", "project": {...}, "workspace": {"open": true, "name": "...", "path": "..."}, "workspace_open": true}` |
| `saarthi_error` | Operation failure: `{"ok": false, "operation": "...", "ambiguous": bool, "confirmation_id": "..." (when relevant), "error": {"category", "message", "status_code", "code", "request_id", "retry_after"}}` |
| `saarthi_submission_confirmation_required` | Submission prompt: `{"ok": true, "confirmation_id": "...", "project": {...}, "task_description": "...", "permissions": {...all false...}, "prompt": "...", "requires_confirmation": true}` |
| `saarthi_submission_started` | One task POST is starting: includes `confirmation_id`, project, task description, permissions, `"status": "submitting"` |
| `saarthi_submission_succeeded` | Validated submission result: includes `run_id`, `status`, `queue_position`, project, task description, permissions, `adopted_existing`, `possible_existing_submission`, and `confirmed_by` (`post_response` or `recent_runs`) |
| `saarthi_submission_failed` | Submission failure: `{"ok": false, "operation": "submit_task", "stage": "prepare"|"submit", "ambiguous": false, "confirmation_id": "...", "error": {...}, ...}` |
| `saarthi_submission_outcome_unknown` | Ambiguous POST or inspection failure: `{"ok": false, "ambiguous": true, "operation": "submit_task", "reason": "no_match"|"multiple_matches"|"inspection_failed", "original_category": "...", "original_reason": "...", "matching_runs": int, "project": {...}, "task_description": "...", "permissions": {...}, "error": {...}}` |
| `saarthi_submission_cancelled` | User cancelled before any POST: `{"ok": true, "cancelled": true, "submitted": false, "confirmation_id": "...", "project": {...}, "task_description": "...", "permissions": {...}}` |
| `saarthi_run_monitoring_started` | Monitoring started: `{"ok": true, "run_id": "...", "project": {...}, "task_description": "...", "status": "..."|null, "poll_interval": seconds, "recovered": bool, "auto_started": bool, "message": "..."}` |
| `saarthi_run_status_changed` | Status change: `{"ok": true, "run_id", "project", "task_description", "previous_status", "status", "terminal": bool, "queue_position", "pending_action", "error", "message"}` |
| `saarthi_run_progress` | Meaningful step progress: `{"ok": true, "run_id", "status", "new_steps": [{seq, action, summary, status, at, hasCheckpoint}], "running_step": {...}|null, "completed_steps": int, "last_step_seq": int, "last_step_action": "..."|null, "message"}` |
| `saarthi_run_approval_required` | Approval notice: `{"ok": true, "run_id", "project", "task_description", "status": "awaiting_approval", "pending_action": {...}|null, "automatic_approval": false, "permissions": {...false...}, "message"}` |
| `saarthi_run_succeeded` | Run success: `{"ok": true, "run_id", "project", "task_description", "status": "succeeded", "terminal": true, "completed_steps": int, "final_output_available": bool, "final_output_reason": "missing_done_step"|"missing_output"|null, "message"}` |
| `saarthi_run_final_output` | Final output result: available `{"ok": true, "received": true, "available": true, "run_id", "output": "...", "step": {...}, "message"}`; unavailable `{"ok": false, "received": false, "available": false, "output": null, "reason": "missing_done_step"|"missing_output", "run_id", "message"}` |
| `saarthi_run_failed` | Terminal failure: includes `run_id`, `status: "failed"`, `terminal: true`, `error`, redacted `error_message`, `completed_steps`, `message` |
| `saarthi_run_cancelled` | Terminal cancellation: includes `run_id`, `status: "cancelled"`, `terminal: true`, `cancelled: true`, `message` |
| `saarthi_run_interrupted` | Terminal interruption: includes `run_id`, `status: "interrupted"`, `terminal: true`, `interrupted: true`, `error`, `message` noting JARVIS did not restart it |
| `saarthi_run_monitoring_error` | Monitoring error: `{"ok": false, "run_id", "project", "task_description", "last_status", "retrying": bool, "monitoring_state", "ambiguous": false, "error": {...}, "retry_in": seconds (temporary only), "message"}` |
| `saarthi_run_monitoring_stopped` | Monitoring stopped: `{"ok": true, "run_id", "status", "terminal": bool, "reason": "terminal_status"|"fatal_error"|"requested", "message"}` |

Operation error names for Phase 3.1/3.2 remain `list_projects`, `create_project`,
`prepare_activation`, and `activate_project` (confirmation errors and activation
POST errors both report `activate_project`). Phase 3.3 uses
`operation: "submit_task"` on submission outcome events; preparation failures
have `stage: "prepare"` and submission failures have `stage: "submit"`.

### Worker safety behavior

- Connection polling and project operations run on the same daemon worker
  thread. No second thread system is added.
- All network calls, including project listing, creation, and activation, run
  outside the Qt UI thread.
- Operations execute one at a time. Duplicate overlapping operations with the
  same key are rejected while queued or in flight.
- The client also allows only one mutation operation at a time.
- `stop()` sets stop/wake events, joins within the timeout, clears any pending
  confirmation, and closes the HTTP session. Results are not published after
  shutdown begins.
- If Saarthi is offline, unreachable, slow, or erroring, JARVIS continues to
  start and answer messages normally.
- `DesktopService` still starts the worker only when the integration is enabled
  and configured correctly, and stops it from `DesktopService.close()`.

### Ambiguous outcomes

JARVIS never automatically repeats a project creation or activation POST after
an ambiguous network timeout. If creation or activation times out, or if an
activation returns HTTP 2xx with an invalid response, the `saarthi_error` event
sets `"ambiguous": true` and says that the status is unknown and that Saarthi
Studio must be inspected before trying again. For task submission, ambiguous
POST outcomes use `saarthi_submission_outcome_unknown` with
`"ambiguous": true` and the reconciliation fields described above. For
activation, the message is:

> Workspace activation status is unknown. Inspect Saarthi Studio before trying
> again.

A known unsuccessful response (`workspace.open == false`) is reported as
`workspace_not_open` with `"ambiguous": false`.

## Automated tests

Run the Phase 3.1 tests:

```powershell
.venv\Scripts\python.exe -m unittest tests.test_saarthi -v
```

Run the Phase 3.2 tests:

```powershell
.venv\Scripts\python.exe -m unittest tests.test_saarthi_projects -v
```

Run the Phase 3.3 tests:

```powershell
.venv\Scripts\python.exe -m unittest tests.test_saarthi_submission -v
```

The Phase 3.2 tests use mocked HTTP sessions for listing, creation, activation,
confirmation, error, duplicate-request, timeout, TLS, and worker scenarios.
They also include a real local loopback HTTPS test using OpenSSL to create a
throwaway certificate and a local Python `ThreadingHTTPServer`. That test
exercises verified TLS, bearer authentication, project listing, project
creation, confirmed activation, and a 401 rejection for a wrong token. It is
skipped only if `openssl` is unavailable.

The Phase 3.3 tests use mocked HTTP sessions for task validation, confirmation,
submission, permission security, ambiguous-outcome reconciliation, worker
events, duplicate prevention, shutdown, and UI responsiveness. Two real local
loopback HTTPS tests cover successful task submission with verified TLS and a
post-create dropped connection reconciled through `GET /api/host/v1/runs`, plus
wrong-CA TLS rejection. No live Saarthi Studio instance is contacted by the
tests.

Run the Phase 3.4 tests:

```powershell
.venv\Scripts\python.exe -m unittest tests.test_saarthi_monitoring -v
```

The Phase 3.4 tests cover run-detail validation, polling start/interval/clamp,
duplicate loops, multiple runs, terminal stop, shutdown, progress ordering and
deduplication, all eight statuses, unknown status handling, approval notices,
final output and missing output, error/retry behavior, Retry-After bounds,
persistence/recovery, UI responsiveness, and one real loopback HTTPS polling
test that retrieves final `done` output. No live Saarthi Studio instance is
contacted by the tests.

Run the full existing suite:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Current implementation status

Implemented and unit-tested on the JARVIS side:

- Phase 3.1 connection configuration, HTTPS client, health and capability
  checks, readiness rule, error parsing, token redaction, and background worker.
- Phase 3.2 project listing, project creation, explicit-confirmation workspace
  activation, strict response validation, duplicate operation prevention, safe
  shutdown, and worker event delivery.
- Phase 3.3 development task submission with exact verified POST schema,
  explicit single-use confirmation, fixed false permissions, recent-run
  inspection for ambiguous POST outcomes, structured results/errors, safe
  worker cancellation/shutdown, and no automatic POST retry.
- Phase 3.4 read-only run-detail polling on the existing worker thread, status
  and step progress events, approval-required notices without approval actions,
  final `done` output extraction, temporary error retry with Retry-After bounds,
  fatal monitoring-stop handling, safe JSON run-state persistence, and recovery
  of non-terminal watching runs on restart.
- Mocked tests and local HTTPS mock-host integration tests; no live Saarthi
  Studio Host API test has been run.

Not implemented in Phase 3.4:

- Approval execution or rejection submission, permission-management UI, and
  automatic approval. Approval belongs to a later explicitly approved scope.
- Run cancellation, retry, resume, or restart endpoints.
- Complete JARVIS Qt UI integration or voice commands; monitoring events are
  delivered through the existing event queue for a later UI consumer.
- File writes or command execution through Saarthi.
- Automatic workspace activation, automatic project selection, or task
  resubmission.

## Remaining work (not part of Phase 3.4)

- Phase 3.5: approval execution and permission workflow (separate approval).
- Run cancellation and run-control actions for later approved phases.
- Complete JARVIS UI integration and voice commands for Saarthi, including
  presentation of confirmation, progress, approval-required, and final output
  events.
- End-to-end tests against a running Saarthi Studio Host API.
