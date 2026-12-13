"""The app version comes from Git. No version file to edit.

Base version is 3.0.0. After that, each commit raises the last number
by one. Example: 5 commits after 3.0.0 gives 3.0.5.

If Git is not present, the version is 3.0.0.
"""

import subprocess

BASE = (3, 0, 0)
BASE_TAG = "v3.0.0"
# First commit that carried this base version.
BASE_COMMIT = "f9cf049090f833ce94a1947eb494de5c0c75755a"


def _read_version():
    try:
        out = subprocess.run(
            ["git", "rev-list", "--count", f"{BASE_COMMIT}..HEAD"],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return "3.0.0"
    if out.returncode != 0:
        return "3.0.0"
    try:
        count = int((out.stdout or "").strip())
    except ValueError:
        return "3.0.0"
    return f"{BASE[0]}.{BASE[1]}.{BASE[2] + count}"


APP_VERSION = _read_version()
