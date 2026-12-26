# Local computer commands: websites, browsers and screen reading

This page describes the website, browser and screen commands that JARVIS
handles locally. No cloud service is used.

## Website and browser commands

| You say | What JARVIS does |
| --- | --- |
| `open YouTube` | Opens `https://www.youtube.com/` in the default browser. |
| `open youtube video browser` | Same as above. The words "video" and "browser" are not part of the site name. |
| `open GitHub in Chrome` | Starts the allowlisted Google Chrome program with the address as one separate argument. |
| `open YouTube in Brave Browser` | Starts the allowlisted Brave Browser program with the address as one separate argument. |
| `search Python tutorials on YouTube` | Opens a YouTube search page with the query URL-encoded. |
| `search Python documentation on Google` | Opens a Google search page with the query URL-encoded. |
| `open youtube.com` | Opens the safe http or https address in the default browser. |
| `open Brave` or `open Notepad` | Still an application launch, not a website. |

Supported website names are `youtube`, `google` and `github`. An explicit
address must be `http` or `https`. Other names, schemes such as `file:` or
`javascript:`, local file names and sentences with spaces are refused.
`computer_control/web_commands.py` parses the command and
`computer_control/app_launcher.py` (`BrowserLauncher`, `WebsiteOpener`)
performs the launch.

A named browser must be in the application allowlist and in `BROWSER_KEYS`
(`brave`, `chrome`, `edge`). An unknown browser, a non-browser program (for
example `open YouTube in Notepad`) and a missing program each give a clear
failure message and start nothing. The reply says that JARVIS opened the
address; it does not claim that the page finished loading, because there is
no browser automation.

## Application discovery and Brave support

The allowlist lives in `config/applications.py`. Brave Browser is registered
with the aliases `brave` and `brave browser`, the usual per-user and
machine-wide install folders, and the executable name `brave.exe`.

`resolve_executable` checks, in order:

1. The configured executable and known paths.
2. `PATH` (`shutil.which`).
3. Windows App Paths (`HKCU` and `HKLM`, including 32-bit and 64-bit views)
   for `.exe` names.

Every candidate must be an existing file with an allowed program suffix.
Registry access is read-only and optional: a missing key, denied access or a
non-Windows system simply skips that step. An App Paths result is cached for
the session; the cached file is checked again every time and a stale path is
dropped and discovered again. `Settings.APPLICATION_PATHS` and
`Settings.APPLICATIONS_EXTRA` still override or extend the allowlist.

## Screen reading, OCR and vision

`computer_control/screen_toolset.py` registers the screen tools. The master
switch is `Settings.SCREEN_CAPTURE_ENABLED`. Before the first capture of a
session the tool asks for confirmation (`SCREEN_CONFIRM_FIRST_CAPTURE`); the
confirmation message is one capture, deleted at once, nothing sent to the
internet. No capture runs before that confirmation. After it, the session
remembers the consent until JARVIS restarts or the setting turns it off.

These states are separate:

- **Capture**: taking one picture in the system temp folder.
- **OCR**: Tesseract reads visible text from that picture. The text is
  returned in tool data and is never written to the audit log.
- **Vision model**: optional. If a local vision model is loaded in LM Studio,
  `describe_screen` can use it. A text-only model is not a vision model.

For OCR, `extract_screen_text` reports `characters`, `lines`, `words`,
`vision: false` and `cleanup` (`deleted` or `failed`). The picture is deleted
on success and on OCR failure. `ScreenCapture.discard` returns True only when
the file is gone. When a file cannot be deleted, the reply says so and never
claims the picture was deleted.

After a successful screen tool call, `tools/pipeline.py` builds the reply
from the tool result instead of asking the language model to describe what
happened. `ControlController._explain_screen` keeps a truthful model answer
but replaces a reply that denies a real capture (for example "I did not
capture your screen") with the OCR text.

## Known limitations

- Page load is not verified. JARVIS opens the address in the browser and
  says so; it cannot confirm that the page finished loading.
- Website names are limited to YouTube, Google and GitHub.
- Brave discovery was tested with faked registry data and temporary program
  files, not with a real Brave install. App Paths lookup only runs on Windows.
- The per-session screen consent follows the existing design: one
  confirmation allows later captures in the same session until JARVIS
  restarts.
- Extracted screen text goes to the local model for question answering when
  a question was asked; the audit log never stores it.
- The intermittent voice message "I did not hear any speech. Please try
  again." and the screen/HUD response flow need live checking; see the
  manual checks below.

## Automated checks

Run these with the project virtual environment and without inherited
`SAARTHI_*` variables:

```powershell
.venv/Scripts/python.exe -m unittest tests.test_web_commands tests.test_screen_consistency -v
.venv/Scripts/python.exe -m unittest tests.test_app_launch tests.test_screen_tools tests.test_computer_control tests.test_tool_system tests.test_tasks -v
```

The tests fake every program start, browser tab, screen capture, OCR call and
registry read.

## Manual checks (not run automatically)

Type or speak these into JARVIS and watch the real result:

1. `open Brave` - Brave opens (requires Brave installed).
2. `open YouTube` - the default browser shows YouTube.
3. `open YouTube in Brave` - Brave opens YouTube.
4. `open GitHub in Chrome` - Chrome opens GitHub.
5. `search Python tutorials on YouTube` - YouTube search results appear.
6. `open YouTube in Firefox` (or another unlisted browser) - a clear refusal,
   no program starts.
7. `Can you see my screen?` - asks for confirmation before any capture.
8. Say `no` - nothing is captured and no picture appears in the temp folder.
9. Ask again and say `confirm` - one capture, then an OCR-based answer that
   mentions the real visible text.
10. Check `%TEMP%` for `jarvis-screen-*.png` after the answer - no file stays.
11. Speak a command twice in a row, and remain silent once, to check voice
    recovery.
