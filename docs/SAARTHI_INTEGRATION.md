# Saarthi Studio Integration (Phase 3.1 through Phase 6)

This document describes the JARVIS side of the Phase 3.1 connection foundation,
Phase 3.2 project and workspace management, Phase 3.3 development task
submission, Phase 3.4 background task monitoring, and Phase 3.5 Qt user
interface integration. JARVIS and Saarthi Studio remain separate repositories
and separate applications. JARVIS talks to Saarthi Studio only through
Saarthi's existing authenticated HTTPS Host API.

> **Status: UI integration implemented for connection, projects, confirmed
> submission, monitoring, approvals, cancellation, final results and natural
> chat drafts.** JARVIS can show Saarthi connection state in Settings, list and
> create Saarthi projects, activate a workspace only after explicit
> confirmation and verified `workspace.open == true`, submit one task after the
> Phase 3.3 confirmation, watch active and recent runs, view final output, and
> explicitly approve, reject or cancel a run using the verified APIs below.
> Permissions stay fixed at `allowWrites=false`, `allowCommands=false`,
> `autoApprove=false`, `allowMcp=false`. JARVIS never approves automatically,
> never submits a task automatically, never activates a workspace silently, and
> never opens or applies generated files. There are no Saarthi voice commands;
> only important status notifications and final results are voice-eligible.
> Live integration checks against a running Saarthi Studio instance are **not
> verified**. See "Phase 6 — Final validation" for the current state and the
> exact blocker. All automated checks use mocked HTTP sessions, local loopback
> HTTPS mock servers, or offscreen Qt with fake workers. No automated test
> contacts Saarthi Studio.

## Configuration

The integration is **disabled by default**. JARVIS does not contact Saarthi when
it is disabled.

Defaults are defined in `config/settings.py` and validated strictly in
`app/saarthi/config.py`. Phase 3.5 does not change any configuration rule.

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

### Run approval and cancellation (Phase 3.5)

Verified from Saarthi Studio's authoritative `approve_run` and `cancel_run`
handlers in `app/src/agent/agent.rs` and the Host API route/auth wall:

- Approve/reject: `POST /api/host/v1/runs/{id}/approve` with JSON body
  `{"approve": true|false}`. Saarthi requires the run to be in
  `awaiting_approval` with a non-empty `pendingAction`; otherwise it returns
  HTTP 400. An approval returns `{"ok": true, "status": ...}`. A rejection
  records a `rejected` step, finishes the run as `failed`, and returns
  `{"ok": true, "status": "failed"}`. Missing `approve` returns HTTP 400
  `"Provide approve: true or false."`. Unknown runs return HTTP 404
  `"No such run."`. Approval is refused if the run's stored permissions deny
  the action.
- Cancellation: `POST /api/host/v1/runs/{id}/cancel` with no required body.
  Saarthi allows only `running`, `awaiting_approval`, `paused`, or `queued`
  runs; other statuses return HTTP 400 `"Run is not running."`. Success returns
  `{"ok": true, "status": "cancelled"}`. If the run finishes between the
  status check and the cancel write, Saarthi returns the same HTTP 400.
- JARVIS prepares approval with `GET /api/host/v1/runs/{id}` and verifies
  `status == awaiting_approval` and a valid `pendingAction` before showing a
  confirmation. JARVIS prepares cancellation with the same GET and refuses
  terminal runs before showing a confirmation. Each confirmation is single-use,
  bound to the exact run and action, and no POST is retried automatically.
- JARVIS reports a run as cancelled only when Saarthi answers `ok: true` and
  `status: "cancelled"`. An HTTP 400 race is reported as a cancellation race,
  the current run detail is refreshed, and the run is not called cancelled.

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
UI confirmation controls were added in Phase 3.5; the prompt is delivered
through the worker event queue and shown as an explicit Qt confirmation dialog.
No Saarthi voice commands were added.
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
| `request_run_approval(run_id)` | Queue a read-only run check and approval confirmation prompt; never sends approve/reject |
| `confirm_run_approval(confirmation_id, approved)` | Queue the explicit approve or reject decision; sends one approval POST only |
| `request_run_cancellation(run_id)` | Queue a read-only non-terminal check and cancellation confirmation prompt; never sends cancel |
| `confirm_run_cancellation(confirmation_id)` | Queue one explicitly confirmed cancellation POST |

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
| `saarthi_approval_confirmation_required` | Verified approval request prompt: includes `confirmation_id`, `run_id`, `project_id`, `task_description`, `status`, `pending_action`, permissions, `prompt`, `requires_confirmation` |
| `saarthi_approval_result` | Approval decision result: `{"ok": true, "run_id", "approved": bool, "action": "approve"|"reject", "status", "message"}` or `ok: false` with `error` |
| `saarthi_cancellation_confirmation_required` | Verified cancellation prompt: includes `confirmation_id`, `run_id`, `project_id`, `task_description`, current `status`, `prompt`, `requires_confirmation` |
| `saarthi_cancellation_result` | Cancellation result: `{"ok": true, "cancelled": true, "status": "cancelled", "run_id", "message"}` or `ok: false` with `race: false` and `error` |
| `saarthi_cancellation_race` | Run finished or changed before cancel: `{"ok": false, "race": true, "cancelled": false, "run_id", "status": current status, "terminal": bool, "message"}` |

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

Run the Phase 3.5 UI integration tests:

```powershell
.venv\Scripts\python.exe -m unittest tests.test_saarthi_ui -v
```

The Phase 3.5 tests cover connection states and reconnect notices, project
listing/creation/selection, activation confirmation and `workspace.open == false`
rejection, submission validation and fixed permissions, no automatic submission,
ambiguous outcomes, all eight run statuses, progress deduplication, multiple
runs, final and missing output, failed/interrupted display, approval/rejection
confirmations without automatic calls, cancellation confirmation and race
handling, terminal-run restrictions, natural-language chat drafts, normal chat
remaining unaffected, progress not sent to TTS, theme/resize/focus behavior,
worker event delivery, and shutdown. They use fake workers and offscreen Qt;
no live Saarthi Studio instance is contacted.

Run the full existing suite:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Qt UI integration (Phase 3.5)

- **Settings > Saarthi**: shows enabled/disabled, connection status (Disabled,
  Disconnected, Connecting, Connected, Authentication failed, TLS verification
  failed, Server unavailable), Host API address, TLS verification status (always
  on), last successful connection in this session, connection error, and a
  background Check connection/Reconnect button. The bearer token is never shown
  and cannot be edited or stored in preferences. The Settings dialog polls only
  the worker's in-memory status; it never calls the API.
- **Saarthi page** (visible Saarthi button in the left sidebar, separate from
  Code Studio): connection summary, project list with active workspace,
  Load projects, Create project (name + optional folder; never activates),
  Activate workspace, Development task editor with fixed permission display and
  Review task and permissions, and Active and recent runs. Saarthi projects are
  not added to the JARVIS Code Studio file tree or workspace selection.
- **Workspace activation**: shows project name, location/identity and explains
  that Saarthi's active workspace will change. Only the explicit answer is sent
  to the worker. Success is shown only when the verified activation event has
  `workspace.open === true`; an HTTP 200 or `ok: true` alone is not enough.
- **Task submission**: validates a non-empty task (up to 5000 characters) and a
  selected project, then calls the existing Phase 3.3 prepare operation. The
  confirmation dialog displays project, task, `File writes: not allowed`,
  `Commands: not allowed`, `Automatic approval: off`, and `MCP: not allowed`.
  Nothing is submitted unless the user confirms. No second submission path or
  automatic retry was added.
- **Run monitoring**: one card per run shows task description, project, run ID,
  symbol + text status for all eight statuses, current step, up to three newly
  completed steps, last update time, approval request, monitoring error, and
  final-output availability. There are no invented percentages or progress bars.
  View details opens a read-only dialog with all completed steps and the exact
  final output (selectable, never auto-opened or executed). The page sends no
  API requests and only receives events from the existing poll loop.
- **Approval**: an `awaiting_approval` notification and chat message show the
  actual `pendingAction` summary/tag. Review approval requests a read-only run
  check, then a dialog shows the operation and permissions with Approve, Reject
  and Close choices; rejection has a second destructive confirmation. No
  automatic approval or rejection happens. Permissions are never changed.
- **Cancellation**: eligible active runs have a destructive Cancel run button.
  The dialog shows task, project, current status, and interruption warning.
  Cancel is sent only after explicit confirmation. Terminal runs have no Cancel
  button, and the client refuses terminal runs before POST. A 400 race is shown
  as a cancellation race, not as cancelled.
- **Final result**: the exact Phase 3.4 output is preserved in the run record
  and details dialog. Missing output explains that the run succeeded but output
  could not be retrieved. Failed/interrupted runs show only sanitized error
  information from worker events.
- **Chat**: clear natural-language development requests (for example "Build a
  student management system using Python and SQLite.") are detected only when
  Saarthi is enabled. JARVIS checks connection/project availability, asks for
  missing information, and otherwise writes a draft into the Saarthi page with
  the project, task and fixed permissions and says it has not been submitted.
  General questions and ordinary chat continue through the normal JARVIS LLM
  path. Saarthi progress milestones, approval requests, failures and final
  output appear as chat bubbles without ending an in-progress normal reply.
- **Notifications and voice**: connection lost/restored, task submitted,
  started, approval required, completed, failed, cancelled, interrupted and
  cancellation races use the existing HUD notification API with per-event keys
  to avoid duplicates. Only approval/final/failure/connection-loss events are
  marked voice-eligible; progress events never call TTS. Existing notification
  and voice preferences still apply.
- **Accessibility**: descriptive labels, tooltips/accessibility names on main
  inputs/buttons, empty and loading text, text status labels plus symbols (not
  color alone), focusable standard Qt controls with theme focus styling, a
  scrollable responsive page, dark/light palette updates, and separate
  destructive styling for Cancel/Reject.

## Current implementation status

Implemented and tested on the JARVIS side:

- Phase 3.1 connection configuration, HTTPS client, health and capability
  checks, readiness rule, error parsing, token redaction, and background worker.
- Phase 3.2 project listing, project creation, explicit-confirmation workspace
  activation, strict response validation, duplicate operation prevention, safe
  shutdown, and worker event delivery.
- Phase 3.3 development task submission with the exact verified POST schema,
  explicit single-use confirmation, fixed false permissions, recent-run
  inspection for ambiguous POST outcomes, structured results/errors, safe
  worker cancellation/shutdown, and no automatic POST retry.
- Phase 3.4 read-only run-detail polling on the existing worker thread, status
  and step progress events, approval-required notices, final `done` output
  extraction, temporary error retry with Retry-After bounds, fatal
  monitoring-stop handling, safe JSON run-state persistence, and recovery of
  non-terminal watching runs on restart.
- Phase 3.5 Qt Settings connection page, Saarthi main-window page, project and
  workspace confirmation UI, task confirmation UI, run monitoring/details UI,
  explicit approval/rejection and cancellation run controls with verified
  endpoints and race handling, final result display, natural-language chat
  guidance, existing-notification integration, theme/accessibility support, and
  mocked/offscreen UI tests.
- Mocked tests, local HTTPS mock-host tests for Phases 3.1–3.4, and offscreen
  Qt tests with fake workers. Live checks against a running Saarthi Studio Host
  API are not verified; see "Phase 6 — Final validation".

Not implemented or not verified:

- Any live end-to-end development task with generated files against a running
  Saarthi Studio instance. No live check has been performed or verified.
- Saarthi voice commands. Only important notifications/final results are
  voice-eligible through existing JARVIS voice settings.
- Run retry, resume, pause, restore, apply or discard controls; only approve,
  reject and cancel were part of Phase 3.5.
- Changes to Saarthi's permission system, automatic permission grants, file
  writes, command execution, MCP, automatic file open/apply, or automatic
  workspace activation.
- Editing the Host API address or bearer token inside JARVIS Preferences;
  configuration remains environment-only.

## Phase 3.7 remediation (reliability improvements)

### Critical event delivery and recovery

Event delivery and state recovery are two separate mechanisms.

Delivery:

- Event types are classified as critical or non-critical. Critical event
  types are approval requests and results, cancellation requests and results,
  submission results, run success, run failure, run cancellation, run
  interruption, final output, monitoring errors, and worker errors. Progress
  and status updates are not critical.
- Every critical event gets an `event_id` (UUID hex) before it is delivered.
- A critical event is written to a durable journal first, then put on the
  bounded `critical_events` queue (`maxsize=64`) and on the normal `events`
  queue (`maxsize=256`). Both copies have the same `event_id`.
- The UI poll loop drains `critical_events` first, then `events`. It keeps a
  bounded set of the 512 most recent `event_id` values and drops a duplicate.
  So a user sees one notification even when the event is in both queues or
  arrives again after recovery.
- All queue puts are non-blocking. Non-critical events may be dropped when
  the normal queue is full. A critical event makes room by dropping one
  non-critical event first, and never drops another critical event to make
  room for progress.

Journal (`app/saarthi/event_log.py`, `memory/saarthi_critical_events.jsonl`):

- Append-only JSON lines. Each record has `event_id`, `delivered: false` and
  a timestamp. The UI acknowledges a record with `mark_delivered`, which
  appends a small `ack` line.
- Hard caps: 1 MiB and 512 records. The oldest records are evicted first and
  counted. When eviction happens the file is compacted so disk and memory stay
  inside the caps.
- On start the worker re-delivers every unread record with its original
  `event_id` and `recovered: true`. The UI deduplicates on the id, so a
  recovered event is shown once, and the record is acknowledged normally.

Recovery guarantees and limits:

- Guarantee: a critical event that the worker emitted is not lost while the
  UI is not reading, because it is on disk before delivery is attempted.
- Guarantee: after a restart, an unacknowledged critical event is delivered
  again.
- Guarantee: the journal and both queues have fixed size limits.
- Limit: the journal is not transactional. A process crash between the write
  and the flush of one line loses at most that one line; `fsync` runs on each
  append, so a completed append is durable.
- Limit: a delivered event can be shown twice if the process crashes after the
  UI showed it but before `mark_delivered` reached disk. Acknowledgement is at
  least once, not exactly once.
- Limit: if the critical queue is full, the oldest queued event is evicted from
  the queue (it stays in the journal). The worker then emits
  `saarthi_event_gap` with the drop count. The page marks the gap and refreshes
  run state from the run store. That refresh is state recovery; it does not
  replay the missing notification.

### Reliable worker shutdown

- `stop()` sets the stop flag and wakes the worker before it closes the HTTP
  client, so the worker starts no new request after shutdown begins.
- The worker checks `_stop` after each operation, after each poll, and after
  each connection check, and `_poll_run` checks it before and after
  `get_run`.
- `stop()` joins the thread with the caller's timeout and returns `False`
  when the thread is still alive. It never claims a clean shutdown it did not
  get. Repeated calls are safe and return the same answer.
- Measured limitation: `stop()` cannot interrupt a request that is already
  blocked. `requests.Session.close()` clears the connection pool, but a socket
  that a worker thread is blocked on is checked out of that pool, so the
  blocked `recv` continues until the read timeout, the server response, or a
  TCP reset. `stop()` reports `False` in that window. This is verified with a
  real HTTPS server whose handler blocks (`tests/test_saarthi_shutdown_real_server.py`).
- Concurrency protection is the stop flag plus single-owner access: only the
  caller's thread calls `close()`, the worker thread owns the client for the
  whole request, and `join(timeout)` bounds the wait. Closing a shared session
  is not treated as thread-safe by itself.
- The critical journal is flushed and closed after the join.
- Shutdown while idle, during polling, during a blocked request, during
  retry/backoff, repeated stop requests, and restart-after-shutdown are
  covered by tests.

### Network interruption and recovery

- Connection timeouts, connection refusal, HTTP 429, HTTP 503, and Saarthi
  becoming available again are covered by automated tests.
- Monitoring resumes for the original run IDs after recovery.
- No duplicate task is submitted during recovery (the worker never retries
  POST submissions).
- Terminal states are not overwritten by stale responses.
- Approval-pending runs remain approval-pending after recovery.
- Permanent failures do not cause infinite retry loops.

### Diagnostics independent of UI availability

- Each worker owns one `RotatingFileHandler` on
  `memory/saarthi_diagnostics.log`: 1 MiB maximum, three backups, UTF-8.
- The worker writes a line for every connection check result, every critical
  event, every connection-check exception (class name only), and every stop.
- Lines carry a short per-worker tag. Messages are cut to 500 characters and
  the host token is replaced with `[REDACTED]` before writing.
- The handler belongs to the worker, not to a shared logger, so stopping one
  worker does not close another worker's log.
- The file handler has no dependency on the UI. It keeps writing when the UI
  queue is full, when nothing polls it, and after the UI closes.
- A logging failure is caught and never reaches the worker loop.
- User-facing messages remain simple and safe.

### Test results (Phase 3.7 final)

Commands and results are listed in the Phase 3.7 report. Summary:

- Each of the 11 Saarthi test files passes on its own: 250 tests in total.
- The 11 files together pass: `Ran 250 tests ... OK`. Phase 4 and Phase 5
  add two more files, so the current total is 308 tests in 13 files.
- Full project suite: `Ran 1569 tests`, 2 failures and 12 errors, all outside
  the Saarthi integration. They reproduce on a clean checkout of the previous
  commit: 12 module import errors for the missing optional package
  `sounddevice`, one `Preferences` default-theme assertion, and one hands-free
  voice assertion.

## Phase 4 — Development task delegation

JARVIS understands a development request, prepares it, and hands it to Saarthi
Studio through the existing Phase 3 confirmation and submission path. JARVIS
stays the orchestrator. Saarthi Studio stays the execution engine. The two
repositories remain separate.

### Recognition

`detect_development_request` in `app/saarthi/ui_model.py` accepts only a clear
request to build or change software: a build/change verb plus a software
object, and no question or "how do I" form. So "Build a student management
system" is delegated, while "Explain Python classes", "What is a REST API?" and
"How do I fix this error?" stay in normal chat. Words such as build, code,
Python or project alone never delegate.

### Task preparation

`prepare_task_description` keeps the user's own words. Only a polite lead-in
("JARVIS, please ...") and extra whitespace are removed, the text is capped at
Saarthi's 5000-character limit, and no requirement is added. A request with no
goal ("build it", "fix that") returns `needs_clarification` and JARVIS asks one
question instead of guessing.

### Project and workspace selection

`prepare_development_delegation` returns one of these states:

| status | meaning |
| --- | --- |
| `not_development` | normal chat, nothing prepared |
| `disabled` | Saarthi integration is off |
| `unavailable` | Saarthi is not connected, or no worker is running |
| `no_projects` | no Saarthi project is known yet |
| `needs_project` | projects exist but none is chosen or active |
| `ambiguous_project` | the request names more than one project |
| `needs_clarification` | the goal is too vague to send |
| `ready` | draft prepared and placed on the Saarthi page |

- A project named as a whole word in the request is selected. Only the
  selection changes; the workspace does not.
- Otherwise the current selection, then the active project, is used.
- Two or more named projects are reported as ambiguous and JARVIS asks which
  one to use.
- `needs_activation` is true when the chosen project is not the active
  workspace. The reply tells the user to activate it on the Saarthi page and
  confirm there. JARVIS never activates or switches the workspace itself, and
  an activation answer is only accepted when Saarthi reports
  `workspace.open == true`.

### Confirmation, submission and result

- Chat and voice only prepare a draft on the Saarthi page. They never submit.
- Submission uses the Phase 3 path: `request_task_submission` performs read-only
  GET checks and shows the confirmation prompt with the project, project ID,
  workspace folder, task description, the four permission flags and the note
  that a development run will be created. Nothing is sent before the user
  answers that prompt.
- The four permission flags stay `false` (`allowWrites`, `allowCommands`,
  `autoApprove`, `allowMcp`). `TaskPermissions` rejects any other value at the
  client, so no chat or voice path can enable them.
- A task POST is sent once. An ambiguous outcome is inspected through
  `GET /api/host/v1/runs` and reported as unknown; it is never retried blindly.
- A success reply reports the run ID, project and status, stores the run
  reference in `memory/saarthi_runs.json`, and says that the run was submitted,
  not that development is complete.

### Chat and voice

Both inputs reach `SaarthiPage.chat_guidance`, which calls the same
`prepare_development_delegation`. Voice does not bypass confirmation. When
Saarthi is disabled or not connected, chat returns a short explanation, and a
request without a Saarthi worker still reaches the normal assistant.

### Limits

- Recognition is rule based. An unusual phrasing may need the user to select
  the project and press Review on the Saarthi page.
- The task text is the user's request. JARVIS does not split it into a plan or
  add technical detail that the user did not give.
- Delegation is single-turn. Multi-step conversations and progress follow-up
  improvements belong to Phase 5.
- The Phase 3.6 live development workflow check (real project files created and
  tests run through JARVIS to Saarthi) is still outstanding.

## Phase 5 — Progress tracking, approvals and results

JARVIS now manages the workflow after a task is submitted. The worker, client,
run store, event journal and confirmation dialogs from Phase 3 are reused. No
second monitoring or approval system was added.

### Progress tracking

- The page shows the project, task, run ID, status badge, current step, newest
  completed steps, last update time, approval request, error and final-output
  state for every run.
- Queued runs show the queue position and "waiting to start". A queued task is
  never shown as running.
- A status change from `queued` to `running` now raises one start notification.
  Before this phase the previous status was read after the new one was stored,
  so the start notification never fired.
- No percentage or activity is invented. Steps come only from Saarthi.

### History after a restart

- On start the worker reads `memory/saarthi_runs.json` and sends one
  `saarthi_run_history` event with at most 100 safe records (run ID, project,
  task text, last status, last step, monitoring state, timestamp).
- The UI restores a run only when that run ID is not already known, so saved
  data never overwrites live data.
- History raises no notifications. Records with a bad run ID or bad fields are
  skipped, and a corrupted store file is treated as empty.
- The run store still keeps no token and no run output.

### Chat and voice questions

`run_status_answer` answers these from stored run data. Text and voice use the
same function through the Saarthi page.

| Question | Answer source |
| --- | --- |
| What is Saarthi working on? What's the progress? | newest active run: status, current step, last update |
| Is Saarthi waiting for my approval? | runs with status `awaiting_approval` and the pending action |
| Which project is being developed? | project of the newest run |
| What did it complete? | newest terminal run and its reported steps |
| Why did the task fail? | saved error, or "will not guess" when none |
| Show me the latest result | stored final output, or the honest "not available" |
| Show history / previous runs | counts per status |
| What did I miss? | the newest 10 notifications of this session |
| Tell me when the task finishes | explains that notifications already cover it |

- Answers never invent a run, a step, a percentage or a result.
- When Saarthi is not connected the answer starts with that fact and then gives
  the last known state.
- Voice speaks a short version (at most 300 characters, no JSON). A voice
  question never approves, rejects, cancels or submits anything.

### Notifications

- Existing notifications: task submitted, run queued, run started, approval
  required, success with result, failure, cancellation, interruption, monitoring
  error, connection lost and connection restored.
- Each notification is keyed per run and per change, so repeated polling does
  not show it twice.
- The newest 50 notifications are kept in the UI model so the user can ask what
they missed. The worker's critical-event journal still handles delivery while
  the UI is closed.
- Notification delivery is non-blocking queue puts, as in Phase 3.7.

### Approvals

- `awaiting_approval` shows the requested operation and the four permission
  flags in the approval dialog.
- The user must choose Approve, Reject or Close. A rejection asks for a second
  confirmation. Nothing is approved automatically.
- A confirmation ID is single use. A second decision for the same ID is
  refused with "No matching Saarthi approval confirmation is pending", and no
  second API call is made.
- A failed decision is reported. The user can ask again; a new approval
  request is required, and it is not sent automatically.
- After a decision the run is polled again so the page shows the real status.

### Cancellation

- Cancellation needs an explicit confirmation and is reported only after
  Saarthi confirms it.
- A run that finished before the request is reported as a race and is not
  reported as cancelled. Terminal runs have no Cancel action.

### Limits

- History is the saved monitoring data only: no step output and no full log.
- Notifications are in memory for the session. The journal covers delivery,
  not a long-term notification list.
- Answers are rule based. An unusual question falls back to normal chat.
- The Phase 3.6 live development workflow check (real files created and tests
  run through JARVIS to Saarthi) is still outstanding.

## Phase 6 — Final validation

Phase 6 adds no new feature. It audits the completed integration, reruns all
checks, and records what is verified and what is not.

### What is verified by automated tests

| Area | Evidence |
| --- | --- |
| HTTPS only, loopback only, certificate verification always on | `tests/test_saarthi.py`, `tests/test_saarthi_projects.py`, `tests/test_saarthi_submission.py` |
| Bearer authentication and token redaction in events, errors, store and diagnostics log | `tests/test_saarthi.py`, `tests/test_saarthi_diagnostics.py`, `tests/test_saarthi_critical_events.py` |
| Project listing, creation, explicit-confirmation workspace activation | `tests/test_saarthi_projects.py` |
| Confirmed task submission, fixed false permissions, duplicate protection, ambiguous POST reconciliation | `tests/test_saarthi_submission.py` |
| Run polling, progress events, final `done` output, terminal stop | `tests/test_saarthi_monitoring.py` |
| Approval and cancellation confirmations, single-use IDs, cancellation race | `tests/test_saarthi_ui.py`, `tests/test_saarthi_progress.py` |
| Chat and voice delegation, status answers, no confirmation bypass | `tests/test_saarthi_delegation.py`, `tests/test_saarthi_progress.py`, `tests/test_saarthi_ui.py` |
| Critical-event journal, duplicate delivery, overflow, restart re-delivery | `tests/test_saarthi_critical_events.py` |
| Network interruption, recovery without duplicate submission | `tests/test_saarthi_network_recovery.py` |
| Worker shutdown during idle, polling, timeout, retry, blocked socket, restart | `tests/test_saarthi_shutdown.py`, `tests/test_saarthi_shutdown_concurrency.py`, `tests/test_saarthi_shutdown_real_server.py` |
| Saved history after restart, corrupted history ignored | `tests/test_saarthi_progress.py` |
| Offscreen Qt page behavior, confirmation dialogs, notifications | `tests/test_saarthi_ui.py` |
| Real loopback HTTPS mock host (throwaway OpenSSL certificate) for connection, projects, submission and polling | `tests/test_saarthi_projects.py`, `tests/test_saarthi_submission.py`, `tests/test_saarthi_monitoring.py` |

### Not verified

- **Live end-to-end development workflow against a real Saarthi Studio
  instance.** This includes JARVIS authenticating to the running Host API,
  submitting a harmless task to a disposable project, observing real progress,
  approving or rejecting a real approval request, letting Saarthi create a test
  file and run a test command, reading the real result, and cancelling a real
  run.
- **Update (2026-12-26):** the local Saarthi Studio checkout now builds and
  its Host API answered on `https://127.0.0.1:8766` with TLS and token
  verification. JARVIS connected through the real worker, listed projects and
  prepared a read-only WTJSE handoff draft (real LM Studio was also used for
  the WTJSE bridge). The full live development workflow below (submit, monitor,
  approve or reject, cancel) is still outstanding.
- **Manual visual inspection of the running JARVIS desktop window.** UI
  behavior is covered by offscreen Qt tests with fake workers.
- **Voice microphone end-to-end.** Voice shares the text path through
  `SaarthiPage.chat_guidance`; this is covered by tests with a fake speech
  input, not by a microphone session.

To perform the live check when a Saarthi Studio build is available:

1. Start Saarthi Studio with `FREE_AI_STUDIO_HOST_API_ENABLED=true`, its TLS
   certificate and key, and a host token; use a disposable project only.
2. Set the JARVIS environment variables in the table above. Set
   `SAARTHI_CA_CERT_PATH` if the certificate is self-signed.
3. Start JARVIS, open the Saarthi page, and press Check connection.
4. Load or create the disposable project and confirm activation.
5. Type a harmless task and confirm submission.
6. Watch progress. Decide any approval request explicitly.
7. Check the real result and the created file in the disposable workspace.
8. Test cancellation on a second run.
9. Remove only the disposable project and its files.

### Known limitations

- `stop()` cannot interrupt a blocking socket read; it returns `False` until
  the read finishes. See "Reliable worker shutdown".
- Chat and voice answers are rule based. Unusual questions fall back to normal
  chat.
- Saved history holds monitoring metadata only: no step output and no full log.
- Session notifications are kept in memory only.
- JARVIS cannot enable writes, commands, MCP or automatic approval; these are
  fixed `false` in the client.

### Troubleshooting

| Symptom | Check |
| --- | --- |
| Settings shows Disabled | `SAARTHI_ENABLED=true`, then restart JARVIS |
| Configuration error | URL must be `https://127.0.0.1:<port>` or `localhost`; token must be set; `SAARTHI_VERIFY_TLS` must be `true` |
| Authentication failed | Token value from Saarthi Studio Host API setup |
| TLS verification failed | Set `SAARTHI_CA_CERT_PATH` to the CA that signed the Saarthi certificate |
| Server unavailable | Start Saarthi Studio, enable its Host API, check port `8766` |
| No workspace open | Activate the project on the Saarthi page and confirm the dialog |
| No progress shown | Check the Saarthi page connection summary and `memory/saarthi_diagnostics.log` |
| Recovered duplicate notification | Acknowledgement is at least once; a crash can show one event twice |

### Running the tests

```powershell
python -m compileall -q app tests
python -m unittest tests.test_saarthi tests.test_saarthi_critical_events tests.test_saarthi_delegation tests.test_saarthi_diagnostics tests.test_saarthi_monitoring tests.test_saarthi_network_recovery tests.test_saarthi_progress tests.test_saarthi_projects tests.test_saarthi_shutdown tests.test_saarthi_shutdown_concurrency tests.test_saarthi_shutdown_real_server tests.test_saarthi_submission tests.test_saarthi_ui
python -m unittest discover -s tests -t .
```

Tests use temporary stores and isolated diagnostics logs. They do not contact
Saarthi Studio and do not modify `memory/` user data.

### Final regression baseline (Phase 6)

- `python -m compileall -q app tests`: exit code 0.
- The 13 Saarthi test files: `Ran 308 tests ... OK`.
- Full suite `python -m unittest discover -s tests -t .`: `Ran 1627 tests`,
  2 failures, 12 errors, 2 skipped. All 14 problems are outside the Saarthi
  integration and match the earlier baseline: 11 errors come from the missing
  optional package `sounddevice`; `PreferenceTests.test_defaults`
  (`'OpenCode' != 'studio'`), one window smoke test (`KeyError: 'studio'` in
  the theme palette), and `HudVoiceTests.test_handsfree_needs_explicit_on`
  (`False is not true`) are pre-existing default-theme and hands-free voice
  assertions.

### Roadmap status

All planned phases (1, 2, 2.5, 2.6, 3.1–3.7, 4, 5, 6) are implemented on the
JARVIS side. The connection, project listing and a prepared read-only handoff
draft were verified live against a running Saarthi Studio instance on
2026-12-26. The live end-to-end workflow (submit, monitor, approve or reject,
cancel) remains outstanding, so the integration is not yet fully verified for
production use.
