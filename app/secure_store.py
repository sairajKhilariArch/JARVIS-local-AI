"""Secure storage for provider credentials.

The FreeLLMAPI unified API key is never stored in preferences, config files,
logs or error text. On Windows it lives in Credential Manager, on macOS in the
login Keychain, and on Linux in Secret Service through ``secret-tool``.

``JARVIS_CREDENTIAL_BACKEND=memory`` is a non-persistent test backend. It is
never selected automatically.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from ctypes import wintypes
from typing import Optional

FREELMAPI_SERVICE = "JARVIS:FreeLLMAPI"
FREELMAPI_ACCOUNT = "unified_api_key"

_MEMORY: dict[tuple[str, str], str] = {}


class CredentialStoreError(RuntimeError):
    """The operating system credential store could not complete the request."""


def memory_store() -> dict[tuple[str, str], str]:
    """Expose the test backend so unit tests can inspect or clear it."""
    return _MEMORY


def backend_name() -> str:
    override = os.environ.get("JARVIS_CREDENTIAL_BACKEND", "").strip().lower()
    if override:
        return override
    if os.name == "nt":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _target(service: str, account: str) -> str:
    return f"{service}:{account}"


# ---------------------------------------------------------------------------
# Windows Credential Manager (advapi32)
# ---------------------------------------------------------------------------

class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(wintypes.BYTE)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


def _advapi32():
    library = ctypes.WinDLL("advapi32", use_last_error=True)
    library.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
    library.CredWriteW.restype = wintypes.BOOL
    library.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    ]
    library.CredReadW.restype = wintypes.BOOL
    library.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    library.CredDeleteW.restype = wintypes.BOOL
    library.CredFree.argtypes = [ctypes.c_void_p]
    library.CredFree.restype = None
    return library


def _win_error(action: str) -> CredentialStoreError:
    code = ctypes.get_last_error()
    detail = ctypes.FormatError(code) if code else "unknown error"
    return CredentialStoreError(f"Windows Credential Manager {action} failed: {detail}")


def _windows_save(service: str, account: str, value: str) -> None:
    library = _advapi32()
    data = value.encode("utf-16-le")
    if len(data) > 5 * 512:
        raise CredentialStoreError("The credential is too large for Credential Manager.")
    buffer = (wintypes.BYTE * len(data)).from_buffer_copy(data)
    credential = _CREDENTIALW()
    credential.Flags = 0
    credential.Type = _CRED_TYPE_GENERIC
    credential.TargetName = _target(service, account)
    credential.Comment = "JARVIS provider credential"
    credential.CredentialBlobSize = len(data)
    credential.CredentialBlob = ctypes.cast(
        buffer, ctypes.POINTER(wintypes.BYTE)
    )
    credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
    credential.UserName = account
    if not library.CredWriteW(ctypes.byref(credential), 0):
        raise _win_error("write")


def _windows_load(service: str, account: str) -> Optional[str]:
    library = _advapi32()
    pointer = ctypes.POINTER(_CREDENTIALW)()
    target = _target(service, account)
    if not library.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        code = ctypes.get_last_error()
        if code == _ERROR_NOT_FOUND:
            return None
        raise _win_error("read")
    try:
        credential = pointer.contents
        size = int(credential.CredentialBlobSize)
        raw = ctypes.string_at(credential.CredentialBlob, size)
        try:
            return raw.decode("utf-16-le")
        except UnicodeDecodeError as error:
            raise CredentialStoreError(
                "The stored credential could not be decoded."
            ) from error
    finally:
        library.CredFree(pointer)


def _windows_delete(service: str, account: str) -> None:
    library = _advapi32()
    target = _target(service, account)
    if not library.CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
        code = ctypes.get_last_error()
        if code != _ERROR_NOT_FOUND:
            raise _win_error("delete")


# ---------------------------------------------------------------------------
# macOS Keychain / Linux Secret Service helpers
# ---------------------------------------------------------------------------

def _run(command: list[str], input_bytes: bytes | None = None):
    try:
        return subprocess.run(
            command,
            input=input_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise CredentialStoreError(
            "The system credential store could not be started."
        ) from error


def _macos_save(service: str, account: str, value: str) -> None:
    if shutil.which("security") is None:
        raise CredentialStoreError("The macOS security tool was not found.")
    result = _run(
        [
            "security", "add-generic-password",
            "-U",
            "-s", service,
            "-a", account,
            "-w", value,
        ]
    )
    if result.returncode != 0:
        raise CredentialStoreError(
            "The macOS Keychain refused to save the credential."
        )


def _macos_load(service: str, account: str) -> Optional[str]:
    if shutil.which("security") is None:
        raise CredentialStoreError("The macOS security tool was not found.")
    result = _run(
        ["security", "find-generic-password", "-s", service, "-a", account, "-w"]
    )
    if result.returncode == 44 or (
        result.returncode != 0 and b"could not be found" in result.stderr
    ):
        return None
    if result.returncode != 0:
        raise CredentialStoreError(
            "The macOS Keychain refused to read the credential."
        )
    return result.stdout.decode("utf-8", errors="strict").rstrip("\r\n")


def _macos_delete(service: str, account: str) -> None:
    if shutil.which("security") is None:
        raise CredentialStoreError("The macOS security tool was not found.")
    result = _run(
        ["security", "delete-generic-password", "-s", service, "-a", account]
    )
    if result.returncode not in (0, 44) and b"could not be found" not in result.stderr:
        raise CredentialStoreError(
            "The macOS Keychain refused to delete the credential."
        )


def _linux_save(service: str, account: str, value: str) -> None:
    if shutil.which("secret-tool") is None:
        raise CredentialStoreError(
            "No Linux secret store found. Install libsecret and its "
            "secret-tool helper, or set FREELLMAPI_API_KEY in the environment."
        )
    result = _run(
        [
            "secret-tool", "store",
            "--label", f"{service} ({account})",
            "service", service,
            "account", account,
        ],
        input_bytes=value.encode("utf-8"),
    )
    if result.returncode != 0:
        raise CredentialStoreError(
            "The Linux Secret Service refused to save the credential."
        )


def _linux_load(service: str, account: str) -> Optional[str]:
    if shutil.which("secret-tool") is None:
        raise CredentialStoreError(
            "No Linux secret store found. Install libsecret and its "
            "secret-tool helper, or set FREELLMAPI_API_KEY in the environment."
        )
    result = _run(
        ["secret-tool", "lookup", "service", service, "account", account]
    )
    if result.returncode != 0:
        if result.returncode == 1 and not result.stdout:
            return None
        raise CredentialStoreError(
            "The Linux Secret Service refused to read the credential."
        )
    value = result.stdout.decode("utf-8", errors="replace").rstrip("\r\n")
    return value or None


def _linux_delete(service: str, account: str) -> None:
    if shutil.which("secret-tool") is None:
        raise CredentialStoreError(
            "No Linux secret store found. Install libsecret and its "
            "secret-tool helper, or set FREELLMAPI_API_KEY in the environment."
        )
    result = _run(
        ["secret-tool", "clear", "service", service, "account", account]
    )
    if result.returncode not in (0, 1):
        raise CredentialStoreError(
            "The Linux Secret Service refused to delete the credential."
        )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def save_secret(service: str, account: str, value: str) -> None:
    if not isinstance(value, str) or not value:
        raise CredentialStoreError("An empty credential cannot be saved.")
    backend = backend_name()
    if backend == "memory":
        _MEMORY[(service, account)] = value
        return
    if backend == "windows":
        if os.name != "nt":
            raise CredentialStoreError("Windows credential backend is unavailable.")
        _windows_save(service, account, value)
        return
    if backend == "macos":
        if sys.platform != "darwin":
            raise CredentialStoreError("macOS Keychain backend is unavailable.")
        _macos_save(service, account, value)
        return
    if backend == "linux":
        if sys.platform == "darwin" or os.name == "nt":
            raise CredentialStoreError("Linux secret store backend is unavailable.")
        _linux_save(service, account, value)
        return
    raise CredentialStoreError(f"Unknown credential backend: {backend}")


def load_secret(service: str, account: str) -> Optional[str]:
    backend = backend_name()
    if backend == "memory":
        return _MEMORY.get((service, account))
    if backend == "windows":
        if os.name != "nt":
            raise CredentialStoreError("Windows credential backend is unavailable.")
        return _windows_load(service, account)
    if backend == "macos":
        if sys.platform != "darwin":
            raise CredentialStoreError("macOS Keychain backend is unavailable.")
        return _macos_load(service, account)
    if backend == "linux":
        if sys.platform == "darwin" or os.name == "nt":
            raise CredentialStoreError("Linux secret store backend is unavailable.")
        return _linux_load(service, account)
    raise CredentialStoreError(f"Unknown credential backend: {backend}")


def delete_secret(service: str, account: str) -> None:
    backend = backend_name()
    if backend == "memory":
        _MEMORY.pop((service, account), None)
        return
    if backend == "windows":
        if os.name != "nt":
            raise CredentialStoreError("Windows credential backend is unavailable.")
        _windows_delete(service, account)
        return
    if backend == "macos":
        if sys.platform != "darwin":
            raise CredentialStoreError("macOS Keychain backend is unavailable.")
        _macos_delete(service, account)
        return
    if backend == "linux":
        if sys.platform == "darwin" or os.name == "nt":
            raise CredentialStoreError("Linux secret store backend is unavailable.")
        _linux_delete(service, account)
        return
    raise CredentialStoreError(f"Unknown credential backend: {backend}")


def is_configured(service: str, account: str) -> bool:
    try:
        return bool(load_secret(service, account))
    except CredentialStoreError:
        return False
