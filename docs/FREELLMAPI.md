# FreeLLMAPI provider for JARVIS

JARVIS uses **LM Studio** by default. **FreeLLMAPI** is an optional, separate
provider that can be selected in **Settings > AI**. Selecting FreeLLMAPI does
not replace or change the LM Studio address, model, or settings, and switching
back restores the saved LM Studio model.

## Supported installations and default ports

| Installation | Default port |
|---|---:|
| Windows desktop (Microsoft Store app) | 31415 |
| macOS desktop | 31415 |
| Linux self-hosted | 3001 |
| Windows self-hosted | 3001 |

The desktop app can choose a different port when the default is occupied. The
OpenAI-compatible base URL normally ends in `/v1`, for example
`http://127.0.0.1:31415/v1`.

## Discovery and base URL

FreeLLMAPI does not assume port 31415 for every installation. JARVIS resolves
the endpoint in this order:

1. **Explicit base URL**: the **Manual base URL override** in Settings > AI, or
   the `FREELLMAPI_BASE_URL` environment variable.
2. **FreeLLMAPI desktop config file**:
   - Windows: `%APPDATA%\FreeLLMAPI\config.json`
   - Windows Store packages: `%LOCALAPPDATA%\Packages\*FreeLLMAPI*\LocalCache\Roaming\FreeLLMAPI\config.json`
   - macOS: `~/Library/Application Support/FreeLLMAPI/config.json`
   - Linux: `~/.config/FreeLLMAPI/config.json`

   JARVIS reads the optional numeric `port` field (with `lanAccess`, `theme`
   and `locale` as the other known fields). If the file has no port, the
   documented desktop default 31415 is used. Setting
   `FREELLMAPI_CONFIG_DIR` overrides the config folder for advanced setups.
3. **Runtime detection**: JARVIS sends a basic `GET /v1/models` request to the
   candidates above. When exactly one service responds, it is selected. When
   more than one responds, JARVIS lists them and waits for the user to choose.
4. **Documented defaults**: desktop 31415 and self-hosted 3001.

JARVIS never scans arbitrary ports. If no service responds, Settings shows
**Service unavailable** and instructions to start FreeLLMAPI.

To use a non-default port, paste the base URL into **Manual base URL override**
and click **Apply URL** (or press Enter). An origin such as
`http://127.0.0.1:31416` is normalized to `http://127.0.0.1:31416/v1`;
`/v1` is never appended twice.

## API key

1. Open FreeLLMAPI (tray or dashboard) and copy its unified API key.
2. In JARVIS, open **Settings > AI > FreeLLMAPI**.
3. Paste the key into the **API key** field and click **Save key**.

The key is sent as `Authorization: Bearer <key>`. It is stored in the operating
system credential store, not in preferences, configuration files, logs, or
error text:

- Windows: Credential Manager
- macOS: Keychain
- Linux: Secret Service through `secret-tool` (install `libsecret`)

The field uses password masking and is cleared after saving. The interface
shows only whether a key is configured and where it lives. To replace the key,
save a new one. To revoke a stored key, use **Remove key** or **Disconnect**.
The `FREELLMAPI_API_KEY` environment variable is also accepted for automation;
the status then says it comes from the environment. Do not commit real keys to
Git.

## Provider and model selection

- **Settings > AI > Selected provider** switches between LM Studio and
  FreeLLMAPI. The choice persists across restarts.
- **Selected model** lists the models that the active provider reports. For
  FreeLLMAPI, `auto` is always available and lets the gateway choose a model.
- The main window model selector uses `Local · <model>` for LM Studio and
  `FreeLLMAPI · <model>` for FreeLLMAPI.
- FreeLLMAPI requests use `POST /v1/chat/completions` (OpenAI Chat Completions,
  including streaming and tool calls). The endpoint helpers also support the
  same origin for `/v1/responses`, `/v1/embeddings`, and Anthropic
  `/v1/messages`; JARVIS itself uses chat completions.
- Both Chat and Code Studio use the same assistant client, so the selected
  provider applies to both. Conversation history, streaming, tool calls, error
  messages, and voice input/output continue to work. Image vision remains tied
  to LM Studio.

## Connection testing

**Refresh models** (or opening the AI page) performs only basic checks:

- server reachability;
- authentication;
- model listing.

It does not send an inference request and does not consume provider quota.
**Test connection** performs the full layered check:

1. Server reachable.
2. API key accepted.
3. Model list works.
4. A minimal inference request succeeds (`max_tokens: 1`, message "Reply with
   OK.").

JARVIS shows one of **Connected**, **Connecting…**, **Disconnected**,
**Authentication failed**, **Service unavailable**, or **Model unavailable**.
A provider is never marked connected only because a TCP port is open.

## Troubleshooting

- **Service unavailable**: start the FreeLLMAPI desktop app or self-hosted
  service. Check the displayed host, port, and base URL. For a custom port,
  set the manual base URL. Only the configured URL, the desktop config port,
  and the two documented defaults are checked.
- **Authentication failed**: paste the current unified API key and save it.
  Check that `FREELLMAPI_API_KEY` in the environment is not stale.
- **Model unavailable**: click **Refresh models** and choose a listed model or
  `auto`.
- **Disconnected**: no key is configured or **Disconnect** was used. Save a key
  and refresh.
- **Multiple services found**: choose the service in the FreeLLMAPI section and
  click **Use selected service**. The choice is saved as an explicit base URL.
- **Linux key saving fails**: install `libsecret` / `secret-tool`, or use the
  environment variable.

## Independent settings and persistence

Preferences store `llm_provider`, the LM Studio model (`model`), the FreeLLMAPI
model (`freellmapi_model`), and the optional explicit FreeLLMAPI base URL
(`freellmapi_base_url`). The API key is stored only in the credential store.
Restarting JARVIS restores the selected provider and both providers' settings
without resetting either one.
