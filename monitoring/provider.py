"""
Read-only hardware readings for JARVIS.

Everything that touches Windows hardware or a command-line tool lives here,
so the rest of the project only sees small data objects.  No function in this
module changes a setting, a process or a power plan.
"""

import platform
import shutil
import subprocess
from dataclasses import dataclass

import psutil

from config.settings import Settings


NVIDIA_QUERY = (
    "name,utilization.gpu,memory.total,memory.used,memory.free,temperature.gpu"
)

NVIDIA_NOT_FOUND = (
    "I cannot find NVIDIA's nvidia-smi tool, so I cannot read the GPU "
    "numbers on this computer."
)

NO_CPU_TEMPERATURE = (
    "The CPU temperature sensor is not available. Windows does not expose it "
    "on this computer without extra administrator access."
)


class MonitoringError(Exception):
    """A system reading could not be taken."""


# ----------------------------------------------------------------------
# data objects
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class CPUInfo:
    percent: float
    name: str
    cores: int
    threads: int
    frequency_mhz: float | None = None
    temperature_c: float | None = None


@dataclass(frozen=True)
class MemoryInfo:
    total_gb: float
    used_gb: float
    available_gb: float
    percent: float


@dataclass(frozen=True)
class GPUInfo:
    name: str
    utilization: int | None = None
    memory_total_mb: float | None = None
    memory_used_mb: float | None = None
    memory_free_mb: float | None = None
    temperature_c: float | None = None
    source: str = "nvidia-smi"


@dataclass(frozen=True)
class BatteryInfo:
    percent: float
    plugged: bool
    seconds_left: int | None = None


@dataclass(frozen=True)
class SystemInfo:
    windows: str
    computer_name: str
    processor: str
    architecture: str
    python: str


# ----------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------


def _run(command, timeout):
    """Run one fixed command and return its text, or None if it fails."""

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None

    if completed.returncode != 0:
        return None

    return completed.stdout or ""


def _powershell(script):
    return _run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script,
        ],
        Settings.SYSTEM_MONITOR_TIMEOUT,
    )


def _number(text):
    """A number from nvidia-smi output, or None for '[N/A]'."""

    cleaned = str(text or "").strip()

    if not cleaned or "N/A" in cleaned or cleaned.lower() == "unknown":
        return None

    try:
        return float(cleaned)
    except ValueError:
        return None


def _round(value, digits=0):
    return round(float(value), digits)


# ----------------------------------------------------------------------
# nvidia-smi
# ----------------------------------------------------------------------


def run_nvidia_smi():
    """The raw nvidia-smi answer, or None when the tool is not usable."""

    if shutil.which("nvidia-smi") is None:
        return None

    return _run(
        [
            "nvidia-smi",
            f"--query-gpu={NVIDIA_QUERY}",
            "--format=csv,noheader,nounits",
        ],
        Settings.SYSTEM_MONITOR_TIMEOUT,
    )


def parse_nvidia_smi(text):
    """Turn one nvidia-smi line into a GPUInfo, or None when it is not usable."""

    line = str(text or "").strip().splitlines()

    if not line:
        return None

    fields = [part.strip() for part in line[0].split(",")]

    if len(fields) < 3 or not fields[0]:
        return None

    def field(index):
        return fields[index] if index < len(fields) else ""

    return GPUInfo(
        name=fields[0],
        utilization=_as_int(_number(field(1))),
        memory_total_mb=_number(field(2)),
        memory_used_mb=_number(field(3)),
        memory_free_mb=_number(field(4)),
        temperature_c=_number(field(5)),
        source="nvidia-smi",
    )


def _as_int(value):
    return None if value is None else int(round(value))


def windows_gpu_name():
    """The first graphics card name from Windows, or None."""

    output = _powershell(
        "Get-CimInstance Win32_VideoController "
        "| Select-Object -First 1 -ExpandProperty Name"
    )

    if not output:
        return None

    name = output.strip().splitlines()[0].strip() if output.strip() else ""

    return name or None


# ----------------------------------------------------------------------
# CPU and system information
# ----------------------------------------------------------------------


def cpu_name():
    """The processor name from the Windows registry, or Python's guess."""

    try:
        import winreg
    except ImportError:
        return platform.processor() or "Unknown processor"

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        ) as key:
            name = winreg.QueryValueEx(key, "ProcessorNameString")[0]
    except OSError:
        return platform.processor() or "Unknown processor"

    return str(name).strip() or "Unknown processor"


def cpu_temperature():
    """
    The CPU temperature in Celsius when Windows exposes it.

    psutil has no temperature sensor support on Windows, so the ACPI thermal
    zone is read through a fixed PowerShell query.  This needs administrator
    access on many laptops, so None is a normal answer, not an error.
    """

    output = _powershell(
        "Get-CimInstance -Namespace root/WMI "
        "-ClassName MSAcpi_ThermalZoneTemperature "
        "| Select-Object -First 1 -ExpandProperty CurrentTemperature"
    )

    if not output:
        return None

    first = output.strip().splitlines()[0].strip() if output.strip() else ""

    if not first.isdigit():
        return None

    celsius = int(first) / 10.0 - 273.15

    # Reject impossible values instead of reporting a wrong temperature.
    if celsius < 0 or celsius > 125:
        return None

    return _round(celsius, 1)


def windows_description():
    """A short Windows version name, for example Windows 11 26300."""

    release = platform.release()
    version = platform.version().split("-")[0]

    # platform.version() looks like "10.0.26300"; the build is the last part.
    parts = [part for part in version.split(".") if part.isdigit()]
    build = parts[-1] if parts else version

    return f"Windows {release} (build {build})"


# ----------------------------------------------------------------------
# monitor
# ----------------------------------------------------------------------


class SystemMonitor:
    """Collects the readings JARVIS can report. Every call is read-only."""

    def __init__(self, nvidia_runner=None, temperature_reader=None):
        self.nvidia_runner = (
            nvidia_runner if nvidia_runner is not None else run_nvidia_smi
        )
        self.temperature_reader = (
            temperature_reader
            if temperature_reader is not None
            else cpu_temperature
        )

    # ------------------------------------------------------------------

    def cpu(self):
        sample = Settings.SYSTEM_MONITOR_CPU_SAMPLE

        try:
            percent = float(psutil.cpu_percent(interval=sample))
        except Exception as error:
            raise MonitoringError(
                "I could not read the CPU usage."
            ) from error

        frequency = None

        try:
            current = psutil.cpu_freq()

            if current is not None and current.current:
                frequency = _round(current.current)
        except Exception:
            frequency = None

        return CPUInfo(
            percent=_round(percent, 0),
            name=cpu_name(),
            cores=psutil.cpu_count(logical=False) or 0,
            threads=psutil.cpu_count(logical=True) or 0,
            frequency_mhz=frequency,
            temperature_c=self._temperature(),
        )

    def _temperature(self):
        """The CPU temperature, or None when the sensor cannot be read."""

        try:
            return self.temperature_reader()
        except Exception:
            return None

    def memory(self):
        try:
            memory = psutil.virtual_memory()
        except Exception as error:
            raise MonitoringError("I could not read the memory.") from error

        return MemoryInfo(
            total_gb=_round(memory.total / 1024 ** 3, 1),
            used_gb=_round(memory.used / 1024 ** 3, 1),
            available_gb=_round(memory.available / 1024 ** 3, 1),
            percent=_round(memory.percent, 0),
        )

    def gpu(self):
        """NVIDIA readings when nvidia-smi works, otherwise the card name."""

        output = self.nvidia_runner()

        if output:
            parsed = parse_nvidia_smi(output)

            if parsed is not None:
                return parsed

        name = windows_gpu_name()

        if name is None:
            raise MonitoringError(NVIDIA_NOT_FOUND)

        return GPUInfo(name=name, source="windows")

    def battery(self):
        try:
            battery = psutil.sensors_battery()
        except Exception as error:
            raise MonitoringError(
                "I could not read the battery."
            ) from error

        if battery is None:
            raise MonitoringError(
                "This computer has no battery that Windows can report."
            )

        seconds = None
        raw = battery.secsleft

        if isinstance(raw, int) and raw > 0:
            seconds = raw

        return BatteryInfo(
            percent=_round(battery.percent, 0),
            plugged=bool(battery.power_plugged),
            seconds_left=seconds,
        )

    def temperatures(self):
        """(cpu_temperature, gpu_temperature): either value may be None."""

        cpu = self._temperature()

        gpu = None

        try:
            gpu = self.gpu().temperature_c
        except MonitoringError:
            gpu = None

        return cpu, gpu

    def system(self):
        return SystemInfo(
            windows=windows_description(),
            computer_name=platform.node() or "unknown",
            processor=cpu_name(),
            architecture=platform.machine() or "unknown",
            python=platform.python_version(),
        )
