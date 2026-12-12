"""The app version comes from Git. No version file to edit.

Base version is 2.0.0. After that, each commit raises the last number
by one. Example: 5 commits after 2.0.0 gives 2.0.5.

If Git is not present, the version is 2.0.0.
"""

import subprocess

BASE = (2, 0, 0)
BASE_TAG = "v2.0.0"
# First commit that carried this base version (97e6007).
BASE_COMMIT = "97e6007"


def _read_version():
    try:
        out = subprocess.run(
            ["git", "rev-list", "--count", f"{BASE_COMMIT}..HEAD"],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return "2.0.0"
    if out.returncode != 0:
        return "2.0.0"
    try:
        count = int((out.stdout or "").strip())
    except ValueError:
        return "2.0.0"
    return f"{BASE[0]}.{BASE[1]}.{BASE[2] + count}"


APP_VERSION = _read_version()
