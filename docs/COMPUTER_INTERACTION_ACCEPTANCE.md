# Computer interaction acceptance checklist

Use this checklist before accepting changes to JARVIS browser, application,
screen or voice commands. It supplements LOCAL_COMMANDS.md; it does not
claim that any manual scenario has passed.

## Record the environment

- Date and commit SHA:
- Windows version:
- Python and virtual environment:
- JARVIS entry point and command:
- Browser and version:
- Local model and provider:
- OCR version and microphone device (if applicable):
- Result: PASS / FAIL / BLOCKED / NOT RUN for each scenario.

Run on a test desktop without sensitive information visible. Never capture
passwords, personal messages, private keys or confidential documents.

## Acceptance scenarios

| ID | Input | Expected result |
| --- | --- | --- |
| WEB-01 | open YouTube | Default browser opens YouTube; reply does not claim page load was verified. |
| WEB-02 | open YouTube in Brave Browser | Installed Brave opens YouTube; if unavailable, a clear failure is returned. |
| WEB-03 | open youtube video browser | YouTube opens according to documented parsing; filler words are not treated as the site name. |
| WEB-04 | search Python tutorials on YouTube | Search query is encoded and passed to YouTube. |
| WEB-05 | open YouTube in Notepad | Refuse the non-browser target; start nothing. |
| WEB-06 | open YouTube in Firefox | Refuse if Firefox is not an allowed browser; start nothing. |
| WEB-07 | open file: or javascript: address | Reject unsafe schemes; start nothing. |
| APP-01 | open Brave Browser | Launch only the verified program path, or report failure. |
| APP-02 | open File Explorer | Launch the intended program; report only actual launch status. |
| APP-03 | open a nonexistent application | Report failure; do not guess an executable path. |
| APP-04 | open app one and app two | Verify documented behavior and whether multiple commands are supported. Do not silently run an unintended app. |
| SCR-01 | Can you see my screen? | Return a capability answer without capture or permission prompt. |
| SCR-02 | what is on my screen? | If permission is required and not active, ask before capture. |
| SCR-03 | Refuse capture permission | No capture; report cancellation. |
| SCR-04 | Confirm capture permission | Capture only within documented consent rules; OCR answer must be grounded in visible text. |
| SCR-05 | OCR-only screen with an image | Do not claim to identify image contents, colors or layout. |
| SCR-06 | Simulated cleanup failure | Report failure accurately; do not claim deletion. |
| SCR-07 | Repeated final event | One final assistant reply per turn; no duplicate bubble. |
| VOICE-01 | Speak a browser command | One transcription and one action; no duplicate launch. |
| VOICE-02 | Remain silent | No action; normal silence should not create an error bubble. |
| VOICE-03 | Speak a second command after silence | Voice input recovers; second command is processed once. |

## Security boundary review

Before accepting application-discovery changes, inspect the actual launcher,
configuration and tests. Determine which paths are allowed, how aliases are
resolved, and whether discovery broadens execution beyond the documented
allowlist. Do not assume that discovery alone grants permission to execute
arbitrary files. Record discrepancies between implementation and documentation
as findings, not as verified vulnerabilities.

## Evidence template

For each scenario, record:

- ID and PASS / FAIL / BLOCKED / NOT RUN.
- Expected versus observed behavior.
- Safe evidence reference (redacted screenshot or test output).
- Commit SHA and relevant configuration.
- Follow-up issue or proposed fix if needed.

Never commit raw screenshots, transcripts, API keys, personal paths or private
screen contents.

## Automated and manual evidence

Run the automated commands listed in LOCAL_COMMANDS.md with the project
virtual environment. Record their actual output and exit status. Mocked tests
are useful for regression detection but do not replace the live Windows
checks above. A missing browser, microphone, OCR dependency or vision model
is BLOCKED, not PASS.

## Acceptance rule

A feature is accepted only when its applicable automated tests pass and its
required live scenarios have recorded evidence. Any skipped or blocked check
must be disclosed. Update LOCAL_COMMANDS.md if implementation behavior changes.
