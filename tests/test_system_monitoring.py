"""
System monitoring tests.

All hardware is faked, so no test depends on this computer's sensors,
battery or graphics card.
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS
from monitoring.commands import (
    MonitorController,
    parse_monitor_command,
)
from monitoring.provider import (
    BatteryInfo,
    CPUInfo,
    GPUInfo,
    MemoryInfo,
    MonitoringError,
    SystemInfo,
    SystemMonitor,
    parse_nvidia_smi,
)


NVIDIA_LINE = (
    "NVIDIA GeForce RTX 5070 Ti Laptop GPU, 12, 12227, 272, 11955, 52\n"
)

CPU = CPUInfo(
    percent=12.0,
    name="AMD Ryzen 9 8940HX with Radeon Graphics",
    cores=16,
    threads=32,
    frequency_mhz=2400,
    temperature_c=None,
)

MEMORY = MemoryInfo(
    total_gb=15.9,
    used_gb=7.2,
    available_gb=8.7,
    percent=45.0,
)

GPU = GPUInfo(
    name="NVIDIA GeForce RTX 5070 Ti Laptop GPU",
    utilization=12,
    memory_total_mb=12227,
    memory_used_mb=272,
    memory_free_mb=11955,
    temperature_c=52,
    source="nvidia-smi",
)

BATTERY = BatteryInfo(percent=80, plugged=True, seconds_left=None)

SYSTEM = SystemInfo(
    windows="Windows 11 (build 26300)",
    computer_name="DESKTOP-HFLNJNE",
    processor="AMD Ryzen 9 8940HX with Radeon Graphics",
    architecture="AMD64",
    python="3.14.10",
)


class FakeMonitor:
    """A monitor that returns fixed readings, for reply tests."""

    def __init__(
        self,
        cpu=CPU,
        memory=MEMORY,
        gpu=GPU,
        battery=BATTERY,
        system=SYSTEM,
        temperature=None,
    ):
        self._cpu = cpu
        self._memory = memory
        self._gpu = gpu
        self._battery = battery
        self._system = system
        self._temperature = temperature

    def cpu(self):
        if isinstance(self._cpu, Exception):
            raise self._cpu
        return self._cpu

    def memory(self):
        if isinstance(self._memory, Exception):
            raise self._memory
        return self._memory

    def gpu(self):
        if isinstance(self._gpu, Exception):
            raise self._gpu
        return self._gpu

    def battery(self):
        if isinstance(self._battery, Exception):
            raise self._battery
        return self._battery

    def system(self):
        if isinstance(self._system, Exception):
            raise self._system
        return self._system

    def temperature_reader(self):
        return self._temperature

    def temperatures(self):
        gpu = self._gpu.temperature_c if isinstance(self._gpu, GPUInfo) else None
        return self._temperature, gpu


class NvidiaParsingTests(unittest.TestCase):

    def test_one_gpu_line(self):
        gpu = parse_nvidia_smi(NVIDIA_LINE)

        self.assertEqual(gpu.name, "NVIDIA GeForce RTX 5070 Ti Laptop GPU")
        self.assertEqual(gpu.utilization, 12)
        self.assertEqual(gpu.memory_total_mb, 12227)
        self.assertEqual(gpu.memory_used_mb, 272)
        self.assertEqual(gpu.memory_free_mb, 11955)
        self.assertEqual(gpu.temperature_c, 52)

    def test_not_available_values(self):
        gpu = parse_nvidia_smi(
            "NVIDIA GeForce RTX 5070 Ti Laptop GPU, [N/A], 12227, 272, "
            "11955, [N/A]\n"
        )

        self.assertIsNone(gpu.utilization)
        self.assertIsNone(gpu.temperature_c)
        self.assertEqual(gpu.memory_total_mb, 12227)

    def test_empty_output(self):
        self.assertIsNone(parse_nvidia_smi(""))
        self.assertIsNone(parse_nvidia_smi("\n"))
        self.assertIsNone(parse_nvidia_smi("garbage"))

    def test_missing_temperature_column(self):
        gpu = parse_nvidia_smi(
            "NVIDIA GeForce RTX 5070 Ti Laptop GPU, 5, 12227, 272, 11955"
        )

        self.assertEqual(gpu.utilization, 5)
        self.assertIsNone(gpu.temperature_c)


class MonitorTests(unittest.TestCase):

    def test_cpu_reading(self):
        monitor = SystemMonitor(
            nvidia_runner=lambda: NVIDIA_LINE,
            temperature_reader=lambda: None,
        )

        cpu = monitor.cpu()

        self.assertGreaterEqual(cpu.percent, 0)
        self.assertGreater(cpu.threads, 0)
        self.assertTrue(cpu.name)

    def test_memory_reading(self):
        memory = SystemMonitor(temperature_reader=lambda: None).memory()

        self.assertGreater(memory.total_gb, 0)
        self.assertGreaterEqual(memory.percent, 0)
        self.assertLessEqual(memory.percent, 100)
        self.assertAlmostEqual(
            memory.used_gb + memory.available_gb,
            memory.total_gb,
            delta=0.5,
        )

    def test_gpu_uses_nvidia_smi(self):
        monitor = SystemMonitor(
            nvidia_runner=lambda: NVIDIA_LINE,
            temperature_reader=lambda: None,
        )

        gpu = monitor.gpu()

        self.assertEqual(gpu.source, "nvidia-smi")
        self.assertEqual(gpu.utilization, 12)

    @patch("monitoring.provider.windows_gpu_name", return_value="Some GPU")
    def test_missing_nvidia_tools_falls_back_to_the_name(self, _name):
        monitor = SystemMonitor(
            nvidia_runner=lambda: None,
            temperature_reader=lambda: None,
        )

        gpu = monitor.gpu()

        self.assertEqual(gpu.name, "Some GPU")
        self.assertIsNone(gpu.utilization)
        self.assertEqual(gpu.source, "windows")

    @patch("monitoring.provider.windows_gpu_name", return_value=None)
    def test_no_gpu_information_at_all(self, _name):
        monitor = SystemMonitor(
            nvidia_runner=lambda: None,
            temperature_reader=lambda: None,
        )

        with self.assertRaises(MonitoringError) as raised:
            monitor.gpu()

        self.assertIn("nvidia-smi", str(raised.exception))

    @patch("monitoring.provider.windows_gpu_name", return_value=None)
    def test_broken_nvidia_output_uses_the_fallback(self, _name):
        monitor = SystemMonitor(
            nvidia_runner=lambda: "broken output",
            temperature_reader=lambda: None,
        )

        with self.assertRaises(MonitoringError):
            monitor.gpu()

    def test_missing_battery(self):
        monitor = SystemMonitor(temperature_reader=lambda: None)

        with patch("monitoring.provider.psutil.sensors_battery",
                   return_value=None):
            with self.assertRaises(MonitoringError) as raised:
                monitor.battery()

        self.assertIn("no battery", str(raised.exception))

    def test_battery_without_remaining_time(self):
        monitor = SystemMonitor(temperature_reader=lambda: None)
        battery = MagicMock(percent=98, power_plugged=True, secsleft=-2)

        with patch("monitoring.provider.psutil.sensors_battery",
                   return_value=battery):
            result = monitor.battery()

        self.assertIsNone(result.seconds_left)
        self.assertTrue(result.plugged)

    def test_unsupported_cpu_temperature(self):
        monitor = SystemMonitor(temperature_reader=lambda: None)

        self.assertIsNone(monitor.cpu().temperature_c)

    def test_temperature_reader_failure_is_not_fatal(self):
        def broken():
            raise RuntimeError("no sensor")

        monitor = SystemMonitor(temperature_reader=lambda: None)

        monitor.temperature_reader = broken

        self.assertIsNone(monitor.cpu().temperature_c)

    def test_temperatures_pair(self):
        monitor = SystemMonitor(
            nvidia_runner=lambda: NVIDIA_LINE,
            temperature_reader=lambda: 61.5,
        )

        cpu, gpu = monitor.temperatures()

        self.assertEqual(cpu, 61.5)
        self.assertEqual(gpu, 52)

    def test_system_information(self):
        system = SystemMonitor(temperature_reader=lambda: None).system()

        self.assertIn("Windows", system.windows)
        self.assertTrue(system.computer_name)
        self.assertTrue(system.architecture)


class CommandParsingTests(unittest.TestCase):

    def test_examples_from_the_roadmap(self):
        expected = {
            "check my system": "summary",
            "Jarvis, check my system.": "summary",
            "how much RAM is being used?": "memory",
            "check CPU usage.": "cpu",
            "how is my GPU performing?": "gpu",
            "how much VRAM is available?": "vram",
            "check my battery.": "battery",
            "tell me my system specifications.": "specifications",
        }

        for text, action in expected.items():
            command = parse_monitor_command(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], action, text)

    def test_more_commands(self):
        expected = {
            "system status": "summary",
            "how is my computer doing": "summary",
            "cpu usage": "cpu",
            "what is my cpu": "cpu",
            "what cpu do i have": "cpu_name",
            "cpu temperature": "cpu_temperature",
            "how hot is my cpu": "cpu_temperature",
            "gpu temperature": "gpu_temperature",
            "how hot is my gpu": "gpu_temperature",
            "vram usage": "vram",
            "how much ram do i have": "memory",
            "memory usage": "memory",
            "battery level": "battery",
            "am i charging": "battery",
            "check the temperatures": "temperatures",
            "how hot is my system": "temperatures",
            "specs": "specifications",
            "system information": "specifications",
            "what windows version am i on": "operating_system",
            "what is my computer name": "computer_name",
        }

        for text, action in expected.items():
            command = parse_monitor_command(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], action, text)

    def test_other_sentences_are_not_monitoring(self):
        for text in (
            "What is Python?",
            "What's the weather in Pune?",
            "Will it rain tomorrow?",
            "Set the volume to 40.",
            "Brightness down.",
            "tech news",
            "Search the web for memory",
            "Find my PDF files.",
            "Close chrome.",
        ):
            self.assertIsNone(parse_monitor_command(text), text)


class ReplyTests(unittest.TestCase):

    def make(self, **kwargs):
        return MonitorController(monitor=FakeMonitor(**kwargs))

    def test_summary_reply(self):
        reply = self.make().handle("check my system")

        self.assertIn("CPU is at 12 percent", reply)
        self.assertIn("RAM is 45 percent used", reply)
        self.assertIn("7.2 of 15.9 gigabytes", reply)
        self.assertIn("GPU is at 12 percent", reply)
        self.assertIn("Battery is at 80 percent and charging", reply)

    def test_memory_reply(self):
        reply = self.make().handle("how much RAM is being used?")

        self.assertIn("7.2 gigabytes used of 15.9", reply)
        self.assertIn("8.7 gigabytes are available", reply)
        self.assertIn("45 percent", reply)

    def test_cpu_reply(self):
        reply = self.make().handle("check CPU usage")

        self.assertIn("The CPU is at 12 percent", reply)
        self.assertIn("AMD Ryzen 9 8940HX", reply)
        self.assertIn("16 cores and 32 threads", reply)

    def test_cpu_temperature_unavailable(self):
        reply = self.make().handle("cpu temperature")

        self.assertIn("cannot read the CPU temperature", reply)

    def test_cpu_temperature_when_available(self):
        reply = self.make(temperature=61.5).handle("cpu temperature")

        self.assertIn("62 degrees Celsius", reply)

    def test_gpu_reply(self):
        reply = self.make().handle("how is my GPU performing?")

        self.assertIn("NVIDIA GeForce RTX 5070 Ti Laptop GPU", reply)
        self.assertIn("12 percent", reply)
        self.assertIn("272 of 12227 megabytes", reply)
        self.assertIn("52 degrees Celsius", reply)

    def test_vram_reply(self):
        reply = self.make().handle("how much VRAM is available?")

        self.assertIn("12227 megabytes in total", reply)
        self.assertIn("272 megabytes are in use", reply)
        self.assertIn("11955 megabytes are free", reply)

    def test_gpu_without_nvidia_smi(self):
        gpu = GPUInfo(name="Intel Graphics", source="windows")

        reply = self.make(gpu=gpu).handle("gpu usage")

        self.assertIn("Intel Graphics", reply)
        self.assertIn("nvidia-smi", reply)

    def test_no_gpu_at_all(self):
        reply = self.make(gpu=MonitoringError("No NVIDIA tool.")).handle(
            "gpu usage"
        )

        self.assertEqual(reply, "No NVIDIA tool.")

    def test_battery_reply(self):
        reply = self.make().handle("check my battery")

        self.assertIn("80 percent", reply)
        self.assertIn("charging", reply)

    def test_battery_time_left(self):
        battery = BatteryInfo(percent=40, plugged=False, seconds_left=4800)

        reply = self.make(battery=battery).handle("battery level")

        self.assertIn("not charging", reply)
        self.assertIn("1 hours and 20 minutes", reply)

    def test_missing_battery_reply(self):
        reply = self.make(
            battery=MonitoringError("This computer has no battery.")
        ).handle("check my battery")

        self.assertIn("no battery", reply)

    def test_temperatures_reply(self):
        reply = self.make(temperature=61.0).handle("check the temperatures")

        self.assertIn("CPU temperature is 61 degrees Celsius", reply)
        self.assertIn("GPU temperature is 52 degrees Celsius", reply)

    def test_no_temperature_sensors(self):
        reply = self.make(
            temperature=None, gpu=GPUInfo(name="Some GPU")
        ).handle("check the temperatures")

        self.assertIn("cannot read the CPU or GPU temperature", reply)

    def test_specifications_reply(self):
        reply = self.make().handle("tell me my system specifications")

        self.assertIn("Windows 11 (build 26300)", reply)
        self.assertIn("DESKTOP-HFLNJNE", reply)
        self.assertIn("AMD Ryzen 9 8940HX", reply)
        self.assertIn("15.9 gigabytes", reply)
        self.assertIn("NVIDIA GeForce RTX 5070 Ti Laptop GPU", reply)

    def test_windows_version_reply(self):
        reply = self.make().handle("what windows version am i on")

        self.assertIn("Windows 11", reply)

    def test_computer_name_reply(self):
        reply = self.make().handle("what is my computer name")

        self.assertIn("DESKTOP-HFLNJNE", reply)

    def test_other_text_gets_no_reply(self):
        self.assertIsNone(self.make().handle("What is Python?"))
        self.assertIsNone(self.make().handle(""))


class AssistantTests(unittest.TestCase):

    def make_jarvis(self, monitor=None):
        controller = MonitorController(monitor=monitor or FakeMonitor())
        jarvis = JARVIS(monitoring=controller)
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "The answer."

        return jarvis

    def test_monitoring_is_answered_locally(self):
        jarvis = self.make_jarvis()

        reply = jarvis.ask("how much RAM is being used?")

        self.assertIn("RAM:", reply)
        jarvis.llm.generate.assert_not_called()
        self.assertEqual(len(jarvis.conversation), 3)

    def test_other_questions_reach_the_llm(self):
        jarvis = self.make_jarvis()

        self.assertEqual(jarvis.ask("What is Python?"), "The answer.")
        jarvis.llm.generate.assert_called_once()

    def test_settings_block(self):
        from config.settings import Settings

        self.assertIsInstance(Settings.SYSTEM_MONITOR_ENABLED, bool)
        self.assertGreater(Settings.SYSTEM_MONITOR_TIMEOUT, 0)
        self.assertGreaterEqual(Settings.SYSTEM_MONITOR_CPU_SAMPLE, 0)


if __name__ == "__main__":
    unittest.main()
