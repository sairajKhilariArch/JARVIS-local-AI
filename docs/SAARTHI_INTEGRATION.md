# Saarthi Studio Connection Foundation (Phase 3.1)

This document describes the JARVIS side of the Phase 3.1 connection foundation to
Saarthi Studio. JARVIS and Saarthi Studio remain separate repositories and
separate applications. JARVIS talks to Saarthi Studio only through Saarthi's
existing authenticated HTTPS Host API.

> **Status: connection foundation only.** JARVIS can check whether a configured
> local Saarthi Studio Host API is reachable, authenticate, read its API version,
> read its capabilities, and verify `features.agent_runs == true`. It does not yet
> create projects, activate workspaces, submit development tasks, poll task
> progress, approve actions, or enable `allowWrites`, `allowCommands`,
> `autoApprove`, or `allowMcp`. There are no new UI controls or voice commands
> for Saarthi yet.

## Configuration

The integration is **disabled by default**. JARVIS does not contact Saarthi when
it is disabled.

Defaults are defined in `config/settings.py` and validated strictly in
`app/saarthi/config.py`:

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
- The bearer token is sent only in the `Authorization` header to the two
  verified endpoints.
- Tokens are excluded from config `repr`/`str`, status events, exception
  messages, and server-provided error messages. Bearer-like strings and raw
  response bodies are not exposed in errors.
- Configuration and client errors use distinct categories:
  `connection_refused`, `timeout`, `tls`, `authentication`, `forbidden`,
  `rate_limit`, `server`, `http`, `invalid_response`, and `configuration`.

## Supported endpoints

Only the Phase 2 verified Host API endpoints are implemented in Phase 3.1:

- `GET /api/host/v1/health`
- `GET /api/host/v1/capabilities`

Both use the configured bearer token and TLS verification with the configured
connection/read timeouts. No project, workspace, conversation, chat, or task
endpoints are called.

The client parses the documented response shapes:

- Health: `ok`, `product`, `api_version`, `host_id`.
- Capabilities: `api_version`, `model_policy`, `features`, `limits`.
- Standard host error: `{"error": {"code", "message", "request_id"}}`.
- Compact guard error (for example HTTP 429 and 503): `{"error": {"code", "message"}}`
  with optional `Retry-After` seconds.
- Non-JSON or empty error body (for example gateway/plain-text failures).

An HTTP 200 response alone is not treated as readiness. Development-task
integration is reported as available only when:

1. Health succeeds with `ok == true` and a valid `api_version` and `host_id`.
2. Capabilities succeed and report the same supported API version (`"1"`).
3. Capabilities include `features.agent_runs == true`.

If `agent_runs` is missing or false, the connection can be reachable and
authenticated but `development_tasks_available` and `ready` remain false.

## Background worker and events

`SaarthiConnectionWorker` (`app/saarthi/worker.py`) uses the existing JARVIS
daemon-thread + `queue.Queue` architecture:

- All network calls run on a daemon background thread, never the Qt UI thread.
- No Qt modules or widgets are imported or accessed by the worker.
- Results are posted as plain dictionaries with `"type": "saarthi_status"` and
  a safe `status` dictionary.
- A single in-flight check is allowed. `request_check()` does not start a
  duplicate health check while one is running, and `start()` does not create a
  second thread.
- `stop()` sets stop/wake events, joins within the timeout, and closes the
  HTTP session. Results are not published after shutdown begins.
- Polling is clamped to 1–10 seconds and is disabled when the integration is
  disabled.
- If Saarthi is offline, unreachable, slow, or erroring, JARVIS continues to
  start and answer messages normally.

`DesktopService` starts the worker only when the integration is enabled and
configured correctly, and stops it from `DesktopService.close()`. The existing
Qt event loop ignores unknown event types, so no existing UI behavior is
changed in this phase.

## Automated tests

Run the Phase 3.1 tests:

```powershell
.venv\Scripts\python.exe -m unittest tests.test_saarthi -v
```

The tests use mocked HTTP sessions for configuration, error parsing, redaction,
and worker behavior. One real local loopback HTTPS test uses OpenSSL to create
throwaway certificates and a local Python `ThreadingHTTPServer` to verify a real
verified-TLS request, successful health/capabilities, wrong-CA failure, and
401 handling. It is skipped only if `openssl` is unavailable. No live Saarthi
Studio instance is contacted by the tests.

Run the full existing suite:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Remaining work (not part of Phase 3.1)

- Project management and workspace activation.
- Development task submission, polling, cancellation and progress reporting.
- Approval handling and permission gates (`allowWrites`, `allowCommands`,
  `autoApprove`, `allowMcp`).
- JARVIS UI integration and voice commands for Saarthi.
- End-to-end tests against a running Saarthi Studio Host API.
