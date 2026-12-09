"""
Windows system volume and screen-brightness access.

This is the only place that talks to audio or display hardware, so another
platform can be added later by writing one backend subclass.

Volume uses pycaw (a small wrapper around the Windows audio API).
Brightness uses the WMI class built into Windows through PowerShell, because
Windows only exposes display brightness there; that call is a fixed command
with a validated number, never text produced by the language model.
"""

import platform
import subprocess

from config.settings import Settings


NOT_SUPPORTED_BRIGHTNESS = (
    "I cannot control this screen's brightness. Windows only allows it on "
    "built-in laptop displays; external monitors are not supported."
)

NO_AUDIO_DEVICE = "I could not find an audio output device."


class SystemControlError(Exception):
    """Volume or brightness could not be read or changed."""


# ----------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------


def _clamp(value):
    return max(0, min(100, int(value)))


def _brightness_set_script(level):
    """A fixed PowerShell command that sets the brightness to `level`."""

    return (
        "$methods = Get-CimInstance -Namespace root/WMI "
        "-ClassName WmiMonitorBrightnessMethods; "
        "if (-not $methods) { 'UNSUPPORTED' } else { "
        "$methods | Invoke-CimMethod -MethodName WmiSetBrightness "
        "-Arguments @{ Timeout = [uint32]0; Brightness = [uint32]"
        + str(int(level))
        + " } | Out-Null; 'OK' }"
    )


BRIGHTNESS_GET_SCRIPT = (
    "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness "
    "| Select-Object -First 1 -ExpandProperty CurrentBrightness"
)


def _run_powershell(script):
    """Run one fixed PowerShell command and return its output."""

    if platform.system() != "Windows":
        raise SystemControlError(
            "Brightness control is only available on Windows for now."
        )

    try:
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                script,
            ],
            capture_output=True,
            text=True,
            timeout=Settings.BRIGHTNESS_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as error:
        raise SystemControlError(
            "I could not run Windows PowerShell."
        ) from error
    except subprocess.TimeoutExpired as error:
        raise SystemControlError(
            "Windows took too long to answer about the screen brightness."
        ) from error

    if completed.returncode != 0:
        raise SystemControlError(
            "I could not read the screen brightness."
        )

    return (completed.stdout or "").strip()


# ----------------------------------------------------------------------
# volume
# ----------------------------------------------------------------------


class VolumeBackend:
    """The interface every volume backend must provide."""

    def level(self):
        """The master volume as an integer percentage (0-100)."""

        raise NotImplementedError

    def set_level(self, level):
        raise NotImplementedError

    def muted(self):
        raise NotImplementedError

    def set_muted(self, muted):
        raise NotImplementedError


class UnsupportedVolumeBackend(VolumeBackend):
    """Fallback for platforms that are not implemented yet."""

    MESSAGE = "Volume control is only available on Windows for now."

    def level(self):
        raise SystemControlError(self.MESSAGE)

    def set_level(self, level):
        raise SystemControlError(self.MESSAGE)

    def muted(self):
        raise SystemControlError(self.MESSAGE)

    def set_muted(self, muted):
        raise SystemControlError(self.MESSAGE)


class WindowsVolumeBackend(VolumeBackend):
    """The Windows master volume, through pycaw."""

    def __init__(self, endpoint=None):

        # The endpoint is created on first use so importing never fails.
        self._endpoint = endpoint

    @property
    def endpoint(self):

        if self._endpoint is not None:
            return self._endpoint

        try:
            from pycaw.pycaw import AudioUtilities
        except ImportError as error:
            raise SystemControlError(
                "Volume control needs the 'pycaw' package. "
                "Install it with: pip install pycaw"
            ) from error

        try:
            device = AudioUtilities.GetSpeakers()
        except Exception as error:
            raise SystemControlError(NO_AUDIO_DEVICE) from error

        if device is None:
            raise SystemControlError(NO_AUDIO_DEVICE)

        try:
            # pycaw 2026 and newer expose EndpointVolume; older versions
            # create the interface with Activate().
            endpoint = getattr(device, "EndpointVolume", None)

            if endpoint is None:
                from comtypes import CLSCTX_ALL
                from pycaw.pycaw import IAudioEndpointVolume

                interface = device.Activate(
                    IAudioEndpointVolume._iid_, CLSCTX_ALL, None
                )
                endpoint = interface.QueryInterface(IAudioEndpointVolume)

        except Exception as error:
            raise SystemControlError(
                "I could not reach the audio device."
            ) from error

        self._endpoint = endpoint

        return endpoint

    def level(self):

        try:
            scalar = float(self.endpoint.GetMasterVolumeLevelScalar())
        except SystemControlError:
            raise
        except Exception as error:
            raise SystemControlError("I could not read the volume.") from error

        return _clamp(round(scalar * 100))

    def set_level(self, level):

        try:
            self.endpoint.SetMasterVolumeLevelScalar(int(level) / 100.0, None)
        except SystemControlError:
            raise
        except Exception as error:
            raise SystemControlError("I could not change the volume.") from error

    def muted(self):

        try:
            return bool(self.endpoint.GetMute())
        except SystemControlError:
            raise
        except Exception as error:
            raise SystemControlError(
                "I could not read the mute state."
            ) from error

    def set_muted(self, muted):

        try:
            self.endpoint.SetMute(1 if muted else 0, None)
        except SystemControlError:
            raise
        except Exception as error:
            raise SystemControlError(
                "I could not change the mute state."
            ) from error


# ----------------------------------------------------------------------
# brightness
# ----------------------------------------------------------------------


class BrightnessBackend:
    """The interface every brightness backend must provide."""

    def level(self):
        """The screen brightness as an integer percentage (0-100)."""

        raise NotImplementedError

    def set_level(self, level):
        raise NotImplementedError


class UnsupportedBrightnessBackend(BrightnessBackend):
    """Fallback for platforms that are not implemented yet."""

    MESSAGE = "Brightness control is only available on Windows for now."

    def level(self):
        raise SystemControlError(self.MESSAGE)

    def set_level(self, level):
        raise SystemControlError(self.MESSAGE)


class WindowsBrightnessBackend(BrightnessBackend):
    """The built-in laptop display brightness, through WMI."""

    def level(self):

        output = _run_powershell(BRIGHTNESS_GET_SCRIPT)
        first = output.splitlines()[0].strip() if output else ""

        if not first.isdigit():
            # No WmiMonitorBrightness instance: an external-only display.
            raise SystemControlError(NOT_SUPPORTED_BRIGHTNESS)

        return _clamp(int(first))

    def set_level(self, level):

        target = int(level)
        output = _run_powershell(_brightness_set_script(target))

        if "UNSUPPORTED" in output:
            raise SystemControlError(NOT_SUPPORTED_BRIGHTNESS)

        if "OK" not in output:
            raise SystemControlError(
                "I could not change the screen brightness."
            )

        # Never claim success unless Windows reports the new level.
        current = self.level()

        if abs(current - target) > 2:
            raise SystemControlError(
                "Windows did not apply that brightness; "
                f"the screen is still at {current} percent."
            )


# ----------------------------------------------------------------------
# factories
# ----------------------------------------------------------------------


def create_volume_backend():

    if platform.system() == "Windows":
        return WindowsVolumeBackend()

    return UnsupportedVolumeBackend()


def create_brightness_backend():

    if platform.system() == "Windows":
        return WindowsBrightnessBackend()

    return UnsupportedBrightnessBackend()
