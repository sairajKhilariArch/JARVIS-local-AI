# Crash and memory checks

JARVIS writes two local logs:

- `logs/jarvis.log` — Python errors, thread errors, memory level and UI
  heartbeat warnings.
- `logs/jarvis-native.log` — native crash tracebacks and all thread stacks
  when the UI loop stops.

Both files rotate at 2 MB and stay on this computer.

## What is watched

- A Python exception that would close the process is written with its
  traceback.
- An exception in a worker thread is written with its traceback.
- A native crash is written by Python's `faulthandler`.
- Memory is written at startup and every 60 seconds.
- The Qt window sends a heartbeat every second. If the heartbeat stops for
  15 seconds, all thread stacks are written to the native log.

## Memory

At the time of the check, this PC had 15.2 GB RAM and only 0.9 GB free.
LM Studio had two models loaded. JARVIS was using `granite-4.2-8b`, so the
extra model was unloaded. Free RAM became 4.5 GB.

Keep only one large model loaded while JARVIS is running. Use this command
in a terminal if a second model is loaded:

```powershell
curl http://localhost:1234/api/v1/models
```

Then unload the extra instance:

```powershell
curl -X POST http://localhost:1234/api/v1/models/unload `
  -H "Content-Type: application/json" `
  -d '{"instance_id":"the-extra-model-id"}'
```

## Queues

UI event queues are bounded. When one is full, the oldest event is dropped
so a busy window cannot grow memory without limit. Important state is sent
again by the next event or refreshed from the service.

## Next step

Run JARVIS until it fails again. Then share the last part of
`logs/jarvis.log` and `logs/jarvis-native.log`. The logs will show whether
the process ran out of memory, which thread was blocked, or which native
library failed.
