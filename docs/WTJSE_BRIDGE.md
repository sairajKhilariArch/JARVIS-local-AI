# WTJSE local bridge (JARVIS side)

This document describes the opt-in local HTTP bridge in JARVIS for the WTJSE
browser extension. WTJSE, JARVIS and Saarthi Studio stay separate applications
and repositories.

The bridge is disabled by default. When enabled, it listens on `127.0.0.1`
only and requires a bearer token.

## Configuration

Set these environment variables before starting JARVIS:

```powershell
$env:WTJSE_BRIDGE_ENABLED = "true"
$env:WTJSE_BRIDGE_PORT = "8767"
$env:WTJSE_BRIDGE_TOKEN = Read-Host "WTJSE bridge token"
```

- `WTJSE_BRIDGE_ENABLED`: `true` or `false`. Default is `false`.
- `WTJSE_BRIDGE_PORT`: port on `127.0.0.1`. Default is `8767`. Port `8765`
  is used by the Maya engine service and Saarthi Studio's desktop UI, and port
  `8766` by the Saarthi Host API. Choose a free port and enter
  `http://127.0.0.1:<port>` in WTJSE Settings. If the port is busy, JARVIS
  reports a short status and starts without the bridge.
- `WTJSE_BRIDGE_TOKEN`: required when the bridge is enabled. Use printable
  ASCII characters without spaces. Keep this token in the environment only.
  JARVIS does not store it in settings, logs or error text.

If the bridge is enabled with an invalid configuration, JARVIS reports a short
status message and starts the desktop app without the bridge. A port conflict
also leaves JARVIS running without the bridge.

## Endpoints

All endpoints use protocol version `1`, JSON bodies and the header
`Authorization: Bearer <token>`. Query strings are rejected. Unknown fields are
rejected. Request bodies are limited to 256 KiB. Responses include
`Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/wt/v1/health` | Report protocol version, service name and active model name |
| `POST` | `/api/wt/v1/chat` | One plain-text chat reply with optional page context |
| `POST` | `/api/wt/v1/research` | One plain-text research reply from 1 to 3 page sources |
| `POST` | `/api/wt/v1/saarthi-handoff` | Prepare a Saarthi Studio draft in JARVIS |

Errors use `{"error":{"code":"...","message":"..."}}`. Safe error codes include
`authentication_failed`, `invalid_request`, `not_found`, `method_not_allowed`,
`unsupported_media_type`, `payload_too_large`, `model_unavailable` and
`internal_error`.

### Health

```http
GET /api/wt/v1/health
Authorization: Bearer <token>
```

Response:

```json
{"protocolVersion":1,"service":"jarvis","status":"ok","model":"granite-4.2-8b"}
```

`model` can be `null` when no active model name is available.

### Chat

Request body has exact keys `protocolVersion`, `conversationId`, `message`,
`context` and `client`.

- `conversationId`: 8 to 128 ASCII letters, digits, `_` or `-`.
- `message`: 1 to 4000 characters after text normalization.
- `context`: `null` or an object with exact keys `pageTitle`, `url`,
  `selectionText` and `pageText`. The URL must be `http` or `https`, without
  credentials or a fragment. Title is up to 300 characters, selection up to
  2000, page text up to 8000.
- `client`: `{"name":"WTJSE","version":"..."}`.

JARVIS sends the message and page context to its active local model in one
call. Page context is not kept in bridge conversation memory. Later messages
in the same conversation include only the earlier user messages and JARVIS
replies, up to 40 messages. The bridge keeps at most 30 conversations in
memory.

### Research

Request body has exact keys `protocolVersion`, `conversationId`, `topic`,
`sources` and `client`.

- `topic`: 1 to 2000 characters.
- `sources`: 1 to 3 context objects with the same shape as chat `context`.

JARVIS sends the topic and sources to its active local model in one call.
Source text is not kept in bridge conversation memory. The stored history
contains only the topic text and the reply.

### Saarthi handoff

Request body has exact keys `protocolVersion`, `handoffId`, `task` and `client`.

- `handoffId`: 8 to 128 ASCII letters, digits, `_` or `-`.
- `task`: 1 to 5000 characters after text normalization.

The bridge does not accept page context, project IDs, permission flags or any
other extra keys.

JARVIS prepares a draft only. It chooses the Saarthi project from an explicit
project name in the task, or from the current selection/active project. It
sets all four fixed permissions to `false` (`allowWrites`, `allowCommands`,
`autoApprove`, `allowMcp`). It does not activate a workspace and does not
submit a task.

The reply reports the project, workspace folder, task and permissions. It also
says that no Saarthi task was submitted and that the user must review the draft
and confirm submission explicitly in JARVIS.

When the draft is accepted, JARVIS shows it on the Saarthi page. The page
stays on the normal confirmation path; the user must confirm submission in
JARVIS.

Handoff returns `accepted: false` with a clear reply when Saarthi is disabled,
unavailable or not connected, no projects are loaded, the task names more than
one project, or no project is selected. A repeated accepted `handoffId` returns
the earlier prepared reply without showing a second draft.

The handoff uses the Saarthi state last shown in the JARVIS page. When Saarthi
is enabled and no project is loaded yet, JARVIS automatically asks its Saarthi
worker to load projects and waits briefly for the result. The user does not need
to open the Saarthi page first. If the load fails or returns no projects, the
handoff returns `accepted: false`; open the Saarthi page to check the connection,
then try again. The handoff never opens a workspace or submits a task.

## Model behavior and limits

Chat and research call the existing JARVIS model client and use a plain-text
system prompt. They do not run desktop tools, change files, run commands or
call Saarthi. Page context and research sources are treated as untrusted
reference text. Replies are bounded to 16000 characters.

A model failure or empty reply returns `503` with code `model_unavailable`.
Exception text, request bodies, page text, tokens and task text are not written
to bridge logs.

## Verification

Run the bridge tests with:

```powershell
.venv/Scripts/python.exe -m unittest tests.test_wt_bridge -v
```

The tests cover configuration, strict validation, handoff preparation including
automatic project loading, the Saarthi page draft path and a live loopback HTTP
server. They also run chain tests with the real `SaarthiConnectionWorker` and
`SaarthiClient` against a local HTTPS mock Saarthi Host API with a throwaway
certificate and CA. The window starts without opening the Saarthi page, sends a
handoff, and checks automatic project loading, an accepted draft and that no
POST request reaches the mock host. The confirmation chain test then uses the
normal review action and checks that:

- the explicit confirmation dialog shows the project, task and fixed `false`
  permissions;
- cancelling the dialog sends no task POST;
- confirming sends exactly one `POST /api/host/v1/runs` with the task text and
  all four permissions `false`, and the run appears with status `queued`.

These tests use a fake model. They do not contact a real model provider,
Saarthi Studio or a browser extension.

### Live verification record (2026-12-26)

Live checks ran on this Windows machine with the built Saarthi Studio 4.22.0
and LM Studio:

- LM Studio at `http://127.0.0.1:1234/v1` served `granite-4.2-8b`. The bridge
  health reported that model. Strict contract verification (WTJSE
  `bun run verify:jarvis`) passed auth, health, chat, research, a prepared
  Saarthi draft (`accepted: true`) and token handling.
- Saarthi Studio ran with the Host API enabled on `https://127.0.0.1:8766` and
  its self-signed certificate trusted through `SAARTHI_CA_CERT_PATH`. JARVIS
  connected through the real worker and client, listed projects and prepared a
  draft for the active project. No Saarthi task was submitted.
- The browser verification (WTJSE `bun run verify:browser`) passed both passes
  in headless Microsoft Edge 159 against the real JARVIS bridge, real LM Studio
  and real Saarthi Studio.
- Popup and side panel screenshots were captured and reviewed for the default
  and connected states, a real chat reply and a handoff result. This was a
  screenshot review, not a manual review in a visible browser window with real
  permission dialogs.

Notes:

- The live run used port `8877` because Saarthi Studio's desktop UI already
  listened on `8765`; the default port is now `8767`.
- The JARVIS full test suite ran 2051 tests with 8 failures and 1 error. Three
  failures came from user-level `SAARTHI_*` environment variables that let
  tests start real Saarthi workers; they pass when those variables are unset.
  The other six failures also fail at the previous commit without the bridge
  changes: two old Tk UI tests expect a removed `studio` theme, and four
  pixel-layout tests fail on this machine's font metrics.
- Not verified live: explicit confirmation of a WTJSE draft against a real
  Saarthi Studio instance (only the local HTTPS mock chain covers it), real
  Saarthi task execution, approvals and cancellation.
