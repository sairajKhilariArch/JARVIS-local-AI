# Saarthi Studio Integration (Phase 3.1 and Phase 3.2)

This document describes the JARVIS side of the Phase 3.1 connection foundation
and Phase 3.2 project and workspace management. JARVIS and Saarthi Studio remain
separate repositories and separate applications. JARVIS talks to Saarthi Studio
only through Saarthi's existing authenticated HTTPS Host API.

> **Status: connection foundation and project management only.** JARVIS can
> check whether a configured local Saarthi Studio Host API is reachable,
> authenticate, read its API version and capabilities, verify
> `features.agent_runs == true`, list projects, create a project, and request
> explicit-confirmation activation of a project's workspace. It does **not**
> submit development tasks, poll task progress, approve actions, write files,
> run commands, or enable `allowWrites`, `allowCommands`, `autoApprove`, or
> `allowMcp`. There are no Saarthi UI controls or voice commands yet. Full
> JARVIS/Saarthi integration is not complete.

## Configuration

The integration is **disabled by default**. JARVIS does not contact Saarthi when
it is disabled.

Defaults are defined in `config/settings.py` and validated strictly in
`app/saarthi/config.py`. Phase 3.2 does not change any configuration rule.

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
| Activation without valid user approval | `SaarthiConfirmationRequiredError` / `confirmation_required` |
| HTTP 200 activation with `workspace.open == false` | `SaarthiWorkspaceActivationError` / `workspace_not_open` |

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

Operation error names are `list_projects`, `create_project`,
`prepare_activation`, and `activate_project` (confirmation errors and activation
POST errors both report `activate_project`).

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
Studio must be inspected before trying again. For activation, the message is:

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

The Phase 3.2 tests use mocked HTTP sessions for listing, creation, activation,
confirmation, error, duplicate-request, timeout, TLS, and worker scenarios.
They also include a real local loopback HTTPS test using OpenSSL to create a
throwaway certificate and a local Python `ThreadingHTTPServer`. That test
exercises verified TLS, bearer authentication, project listing, project
creation, confirmed activation, and a 401 rejection for a wrong token. It is
skipped only if `openssl` is unavailable. No live Saarthi Studio instance is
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
- Mocked tests and a local HTTPS mock-host integration test; no live Saarthi
  Studio Host API test has been run.

Not implemented in Phase 3.2:

- Development task submission, polling, cancellation, and progress reporting.
- Approval handling and permission gates (`allowWrites`, `allowCommands`,
  `autoApprove`, `allowMcp`).
- File writes or command execution through Saarthi.
- JARVIS Qt UI dialogs/controls and Saarthi voice commands.
- Automatic activation of any kind.

## Remaining work (not part of Phase 3.2)

- Phase 3.3+: development task submission, polling, cancellation, and progress
  reporting.
- Approval handling and permission gates.
- JARVIS UI integration and voice commands for Saarthi, including presentation
  of the existing backend confirmation prompt.
- End-to-end tests against a running Saarthi Studio Host API.
