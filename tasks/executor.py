"""
Action execution for natural-language requests.

Each allowed action becomes one fixed request to an existing controller, so
the same validation, confirmation and permission checks run as for a normal
command.  Nothing here builds a shell command or runs model text.
"""

from computer_control.app_launcher import AppLauncher, WebsiteOpener
from tasks.schema import TaskError


class TaskExecutor:
    """Runs one checked action through the existing modules."""

    def __init__(
        self,
        files=None,
        clipboard=None,
        windows=None,
        system=None,
        monitoring=None,
        launcher=None,
        websites=None,
    ):
        self.files = files
        self.clipboard = clipboard
        self.windows = windows
        self.system = system
        self.monitoring = monitoring
        self.launcher = launcher if launcher is not None else AppLauncher()
        self.websites = (
            websites if websites is not None else WebsiteOpener()
        )

    # ------------------------------------------------------------------

    def controller_for(self, action):
        """The controller that answers this action, for a later 'yes'."""

        if action in {"search_files", "list_folder", "open_file",
                      "create_folder"}:
            return self.files

        if action.startswith("clipboard"):
            return self.clipboard

        if action.endswith("_window") or action == "list_windows":
            return self.windows

        if action.startswith("volume") or action in {"mute", "unmute"}:
            return self.system

        if action.startswith("brightness"):
            return self.system

        if action in {
            "system_status", "cpu_status", "memory_status", "gpu_status",
            "battery_status", "temperatures",
        }:
            return self.monitoring

        return None

    def execute(self, action, parameters):
        """The module's own reply. Raises TaskError when it cannot run."""

        runner = getattr(self, f"_run_{action}", None)

        if runner is None:
            raise TaskError("I cannot do that yet.")

        return runner(parameters)

    # ------------------------------------------------------------------

    @staticmethod
    def _run(controller, text):
        if controller is None:
            raise TaskError("That feature is turned off in settings.")

        reply = controller.handle(text)

        if reply is None:
            raise TaskError("I could not understand those details.")

        return reply

    def _run_open_app(self, parameters):
        result = self.launcher.open_app(parameters["name"])

        if not result.success:
            raise TaskError(result.message)

        return result.message

    def _run_open_website(self, parameters):
        result = self.websites.open_website(parameters["address"])

        if not result.success:
            raise TaskError(result.message)

        return result.message

    def _run_search_files(self, parameters):
        name = parameters.get("name")
        extensions = parameters.get("extensions") or ()
        folder = parameters.get("folder")

        if name:
            text = f"find {name} files"
        elif extensions:
            text = f"find {extensions[0]} files"
        else:
            raise TaskError("Please tell me which files to look for.")

        if folder:
            text += f" in {folder}"

        return self._run(self.files, text)

    def _run_list_folder(self, parameters):
        folder = parameters.get("folder")

        text = f"list files in {folder}" if folder else "list files"

        return self._run(self.files, text)

    def _run_open_file(self, parameters):
        return self._run(self.files, f"open {parameters['name']}")

    def _run_create_folder(self, parameters):
        text = f"create a folder named {parameters['name']}"

        if parameters.get("folder"):
            text += f" in {parameters['folder']}"

        return self._run(self.files, text)

    def _run_read_clipboard(self, parameters):
        return self._run(self.clipboard, "read my clipboard")

    def _run_write_clipboard(self, parameters):
        return self._run(
            self.clipboard, f"copy {parameters['text']} to my clipboard"
        )

    def _run_clear_clipboard(self, parameters):
        return self._run(self.clipboard, "clear my clipboard")

    def _run_list_windows(self, parameters):
        return self._run(self.windows, "list my windows")

    def _run_focus_window(self, parameters):
        return self._run(self.windows, f"focus {parameters['query']}")

    def _run_minimize_window(self, parameters):
        return self._run(self.windows, f"minimize {parameters['query']}")

    def _run_maximize_window(self, parameters):
        return self._run(self.windows, f"maximize {parameters['query']}")

    def _run_close_window(self, parameters):
        return self._run(self.windows, f"close {parameters['query']}")

    def _run_volume_get(self, parameters):
        return self._run(self.system, "what is the volume")

    def _run_volume_set(self, parameters):
        return self._run(
            self.system, f"set the volume to {parameters['percent']} percent"
        )

    def _run_volume_change(self, parameters):
        return self._run(self.system, _change_text("volume", parameters))

    def _run_mute(self, parameters):
        return self._run(self.system, "mute")

    def _run_unmute(self, parameters):
        return self._run(self.system, "unmute")

    def _run_brightness_get(self, parameters):
        return self._run(self.system, "what is the brightness")

    def _run_brightness_set(self, parameters):
        return self._run(
            self.system,
            f"set the brightness to {parameters['percent']} percent",
        )

    def _run_brightness_change(self, parameters):
        return self._run(self.system, _change_text("brightness", parameters))

    def _run_system_status(self, parameters):
        return self._run(self.monitoring, "check my system")

    def _run_cpu_status(self, parameters):
        return self._run(self.monitoring, "cpu usage")

    def _run_memory_status(self, parameters):
        return self._run(self.monitoring, "how much RAM is being used")

    def _run_gpu_status(self, parameters):
        return self._run(self.monitoring, "gpu usage")

    def _run_battery_status(self, parameters):
        return self._run(self.monitoring, "battery level")

    def _run_temperatures(self, parameters):
        return self._run(self.monitoring, "check the temperatures")


def _change_text(kind, parameters):
    delta = parameters["delta"]
    direction = "up" if delta > 0 else "down"

    return f"turn the {kind} {direction} by {abs(delta)} percent"
