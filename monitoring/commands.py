"""
Natural-language system monitoring commands.

Parsing and replies only. Every reading comes from monitoring.provider, and
replies are built from those values, so a number is never invented.
"""

import re

from monitoring.provider import MonitoringError, SystemMonitor


WAKE_PREFIX = re.compile(r"^\s*(?:hey\s+)?jarvis\s*[,:]?\s*", re.IGNORECASE)

P = r"(?:the\s+|my\s+|this\s+)?"
QUESTION = (
    r"(?:check|show\s+me|tell\s+me|what(?:'s| is)|how\s+is|how(?:'s| is))"
)

CPU_TEMP = (
    re.compile(
        rf"^(?:check|what(?:'s| is)|tell\s+me)\s+{P}"
        r"(?:cpu|processor)\s+(?:temperature|heat)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^how\s+hot\s+is\s+{P}(?:cpu|processor)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^{P}(?:cpu|processor)\s+(?:temperature|heat)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

GPU_TEMP = (
    re.compile(
        rf"^(?:check|what(?:'s| is)|tell\s+me)\s+{P}"
        r"gpu\s+(?:temperature|heat)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^how\s+hot\s+is\s+{P}gpu\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(rf"^{P}gpu\s+(?:temperature|heat)\s*[.!?]*$",
               re.IGNORECASE),
)

VRAM = (
    re.compile(
        rf"^how\s+much\s+(?:vram|video\s+memory|gpu\s+memory)\s+"
        r"(?:is\s+)?(?:available|free|left|used|in\s+use|do\s+i\s+have)"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?:check|what(?:'s| is))\s+{P}vram(?:\s+(?:usage|status))?"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(rf"^{P}vram\s+(?:usage|status)\s*[.!?]*$",
               re.IGNORECASE),
)

TEMPERATURES = (
    re.compile(
        rf"^(?:check|what(?:'s| is)|tell\s+me|show\s+me)\s+{P}"
        r"(?:temperatures?|system\s+temperature|temperatures?\s+of\s+"
        r"(?:the\s+|my\s+)?(?:system|computer|laptop))\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^how\s+hot\s+is\s+{P}(?:system|computer|laptop)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^{P}(?:temperatures|system\s+temperature)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

CPU = (
    re.compile(
        rf"^{QUESTION}\s+{P}"
        r"(?:cpu|processor)(?:\s+(?:usage|load|use|status|performance))?"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^how\s+much\s+cpu\s+(?:is\s+)?(?:being\s+)?used\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(r"^(?:cpu|processor)\s+(?:usage|load|status)\s*[.!?]*$",
               re.IGNORECASE),
)

CPU_NAME = (
    re.compile(
        r"^(?:what|which)\s+(?:cpu|processor)\s+do\s+i\s+have\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

MEMORY = (
    re.compile(
        rf"^{QUESTION}\s+{P}"
        r"(?:ram|memory)(?:\s+(?:usage|use|status))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^how\s+much\s+(?:ram|memory)\s+(?:is\s+)?(?:being\s+)?"
        r"(?:used|using|free|available|left)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^how\s+much\s+(?:ram|memory)\s+do\s+i\s+have\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(r"^(?:ram|memory)\s+(?:usage|status)\s*[.!?]*$",
               re.IGNORECASE),
)

GPU = (
    re.compile(
        rf"^{QUESTION}\s+{P}"
        r"gpu(?:\s+(?:usage|load|status|performance|doing|performing))?"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^how\s+is\s+(?:the\s+|my\s+)?gpu\s+(?:performing|doing)"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(r"^gpu\s+(?:usage|status|performance|load)\s*[.!?]*$",
               re.IGNORECASE),
)

BATTERY = (
    re.compile(
        rf"^{QUESTION}\s+{P}"
        r"battery(?:\s+(?:level|status|percentage|charge|charge\s+level))?"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(r"^battery\s+(?:level|status|percentage)\s*[.!?]*$",
               re.IGNORECASE),
    re.compile(
        r"^how\s+much\s+battery\s+(?:is\s+)?(?:left|remaining|"
        r"do\s+i\s+have)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(r"^am\s+i\s+charging\s*[.!?]*$", re.IGNORECASE),
)

SPECS = (
    re.compile(
        rf"^(?:tell\s+me|give\s+me|show\s+me|what\s+are)\s+{P}"
        r"(?:system\s+)?(?:specifications?|specs)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?:tell\s+me|give\s+me|show\s+me)\s+{P}system\s+"
        r"(?:information|info|details)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^{P}(?:system\s+)?(?:specifications?|specs|system\s+"
        r"(?:information|info))\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

OPERATING_SYSTEM = (
    re.compile(
        r"^(?:what|which)\s+windows\s+version(?:\s+am\s+i\s+"
        r"(?:running|using|on))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^what\s+(?:version\s+of\s+windows|windows|os)\s+"
        r"(?:am\s+i\s+(?:running|using|on)|do\s+i\s+have)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

COMPUTER_NAME = (
    re.compile(
        r"^what(?:'s| is)\s+(?:the\s+name\s+of\s+)?(?:my\s+|this\s+)?"
        r"(?:computer|pc|device)(?:\s+name)?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^what\s+is\s+the\s+name\s+of\s+(?:this|my)\s+(?:computer|pc)"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

SUMMARY = (
    re.compile(
        r"^(?:check|how\s+is|how(?:'s| is))\s+"
        r"(?:the\s+|my\s+)?(?:system|computer|laptop|pc)"
        r"(?:\s+(?:status|health|doing|running))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:give\s+me\s+)?(?:a\s+)?(?:system\s+|full\s+)?"
        r"(?:status|health)\s+report\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:my\s+|the\s+)?system\s+(?:status|report|health)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)


CHECKS = (
    (CPU_TEMP, "cpu_temperature"),
    (GPU_TEMP, "gpu_temperature"),
    (VRAM, "vram"),
    (TEMPERATURES, "temperatures"),
    (CPU_NAME, "cpu_name"),
    (CPU, "cpu"),
    (GPU, "gpu"),
    (MEMORY, "memory"),
    (BATTERY, "battery"),
    (OPERATING_SYSTEM, "operating_system"),
    (COMPUTER_NAME, "computer_name"),
    (SPECS, "specifications"),
    (SUMMARY, "summary"),
)


def parse_monitor_command(text):
    """A monitoring command, or None for anything else."""

    message = WAKE_PREFIX.sub("", str(text or "").strip()).strip()

    if not message:
        return None

    for patterns, action in CHECKS:
        for pattern in patterns:
            if pattern.match(message):
                return {"action": action}

    return None


# ----------------------------------------------------------------------
# text helpers
# ----------------------------------------------------------------------


def _percent(value):
    return f"{float(value):.0f} percent"


def _temperature(value):
    return f"{float(value):.0f} degrees Celsius"


def _duration(seconds):
    minutes = int(seconds // 60)

    if minutes < 60:
        return f"{minutes} minutes"

    hours, minutes = divmod(minutes, 60)

    if minutes == 0:
        return f"{hours} hours"

    return f"{hours} hours and {minutes} minutes"


class MonitorController:
    """Answers system questions with real readings only."""

    def __init__(self, monitor=None):
        self.monitor = monitor if monitor is not None else SystemMonitor()

    def handle(self, text):
        """Reply to a monitoring command, or None."""

        command = parse_monitor_command(text)

        if command is None:
            return None

        action = command["action"]
        handler = getattr(self, f"_{action}_reply")

        return handler()

    # ------------------------------------------------------------------

    def _read(self, method, message):
        """Call a monitor method and turn a failure into a plain answer."""

        try:
            return method(), None
        except MonitoringError as error:
            return None, str(error)
        except Exception:
            return None, message

    def _summary_reply(self):

        parts = []

        cpu, cpu_error = self._read(self.monitor.cpu, None)
        memory, memory_error = self._read(self.monitor.memory, None)
        gpu, gpu_error = self._read(self.monitor.gpu, None)
        battery, battery_error = self._read(self.monitor.battery, None)

        if cpu is not None:
            parts.append(f"CPU is at {_percent(cpu.percent)}.")

        if memory is not None:
            parts.append(
                f"RAM is {_percent(memory.percent)} used: "
                f"{memory.used_gb} of {memory.total_gb} gigabytes."
            )

        if gpu is not None:
            if gpu.utilization is not None:
                parts.append(f"GPU is at {_percent(gpu.utilization)}.")
            else:
                parts.append(f"The GPU is {gpu.name}.")

        if battery is not None:
            parts.append(f"Battery is {self._battery_state(battery)}.")
        elif battery_error:
            parts.append("Battery information is not available.")

        if gpu is None and gpu_error:
            parts.append("GPU information is not available.")

        if cpu is None and cpu_error:
            parts.append("CPU information is not available.")

        if not parts:
            return "I could not read the system status."

        return "Here is the system status. " + " ".join(parts)

    def _cpu_reply(self):

        cpu, error = self._read(
            self.monitor.cpu, "I could not read the CPU."
        )

        if cpu is None:
            return error

        reply = (
            f"The CPU is at {_percent(cpu.percent)}. "
            f"{cpu.name}, {cpu.cores} cores and {cpu.threads} threads."
        )

        if cpu.temperature_c is not None:
            reply += f" The temperature is {_temperature(cpu.temperature_c)}."

        return reply

    def _cpu_name_reply(self):

        cpu, error = self._read(
            self.monitor.cpu, "I could not read the CPU."
        )

        if cpu is None:
            return error

        return (
            f"The processor is {cpu.name}, with {cpu.cores} cores and "
            f"{cpu.threads} threads."
        )

    def _cpu_temperature_reply(self):

        value, error = self._read(
            self.monitor.temperature_reader,
            "I could not read the CPU temperature.",
        )

        if value is None:
            return (
                "I cannot read the CPU temperature on this computer. "
                "Windows does not expose that sensor here without extra "
                "administrator access."
            )

        return f"The CPU temperature is {_temperature(value)}."

    def _memory_reply(self):

        memory, error = self._read(
            self.monitor.memory, "I could not read the memory."
        )

        if memory is None:
            return error

        return (
            f"RAM: {memory.used_gb} gigabytes used of {memory.total_gb}. "
            f"{memory.available_gb} gigabytes are available. "
            f"Usage is {_percent(memory.percent)}."
        )

    def _gpu_reply(self):

        gpu, error = self._read(
            self.monitor.gpu, "I could not read the GPU."
        )

        if gpu is None:
            return error

        parts = [f"The GPU is {gpu.name}."]

        if gpu.utilization is not None:
            parts.append(f"Usage is {_percent(gpu.utilization)}.")

        if gpu.memory_total_mb and gpu.memory_used_mb is not None:
            parts.append(
                f"VRAM: {gpu.memory_used_mb:.0f} of "
                f"{gpu.memory_total_mb:.0f} megabytes in use."
            )

        if gpu.temperature_c is not None:
            parts.append(f"Temperature is {_temperature(gpu.temperature_c)}.")

        if gpu.utilization is None:
            parts.append(
                "Usage and temperature need NVIDIA's nvidia-smi tool."
            )

        return " ".join(parts)

    def _vram_reply(self):

        gpu, error = self._read(
            self.monitor.gpu, "I could not read the GPU memory."
        )

        if gpu is None:
            return error

        if gpu.memory_total_mb is None:
            return "I cannot read the VRAM on this computer."

        free = gpu.memory_free_mb

        if free is None and gpu.memory_used_mb is not None:
            free = gpu.memory_total_mb - gpu.memory_used_mb

        reply = f"VRAM: {gpu.memory_total_mb:.0f} megabytes in total."

        if gpu.memory_used_mb is not None:
            reply += f" {gpu.memory_used_mb:.0f} megabytes are in use."

        if free is not None:
            reply += f" {free:.0f} megabytes are free."

        return reply

    def _gpu_temperature_reply(self):

        gpu, error = self._read(
            self.monitor.gpu, "I could not read the GPU temperature."
        )

        if gpu is None:
            return error

        if gpu.temperature_c is None:
            return (
                "I cannot read the GPU temperature on this computer."
            )

        return f"The GPU temperature is {_temperature(gpu.temperature_c)}."

    def _temperatures_reply(self):

        cpu, gpu = self.monitor.temperatures()

        if cpu is None and gpu is None:
            return (
                "I cannot read the CPU or GPU temperature on this computer. "
                "Windows does not expose those sensors here without extra "
                "administrator access."
            )

        parts = []

        if cpu is not None:
            parts.append(f"CPU temperature is {_temperature(cpu)}.")
        else:
            parts.append("The CPU temperature is not available.")

        if gpu is not None:
            parts.append(f"GPU temperature is {_temperature(gpu)}.")
        else:
            parts.append("The GPU temperature is not available.")

        return " ".join(parts)

    def _battery_reply(self):

        battery, error = self._read(
            self.monitor.battery, "I could not read the battery."
        )

        if battery is None:
            return error

        return f"The battery is {self._battery_state(battery)}."

    @staticmethod
    def _battery_state(battery):

        if battery.plugged:
            state = f"at {_percent(battery.percent)} and charging"
        else:
            state = f"at {_percent(battery.percent)} and not charging"

        if battery.seconds_left:
            state += (
                f". About {_duration(battery.seconds_left)} remain"
            )

        return state

    def _specifications_reply(self):

        system, error = self._read(
            self.monitor.system, "I could not read the system information."
        )

        if system is None:
            return error

        memory, _ = self._read(self.monitor.memory, None)
        gpu, _ = self._read_once(self.monitor.gpu)

        reply = (
            f"This computer runs {system.windows}, is named "
            f"{system.computer_name}, and uses the {system.architecture} "
            f"architecture. Processor: {system.processor}."
        )

        if memory is not None:
            reply += f" Installed RAM: {memory.total_gb} gigabytes."

        if gpu is not None:
            reply += f" Graphics: {gpu.name}."

        return reply

    def _operating_system_reply(self):

        system, error = self._read(
            self.monitor.system, "I could not read the Windows version."
        )

        if system is None:
            return error

        return f"This computer runs {system.windows}."

    def _computer_name_reply(self):

        system, error = self._read(
            self.monitor.system, "I could not read the computer name."
        )

        if system is None:
            return error

        return f"This computer is named {system.computer_name}."

    @staticmethod
    def _read_once(method):
        try:
            return method(), None
        except Exception as error:
            return None, str(error)
