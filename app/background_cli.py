"""Run one file command on the background agent from a terminal.

Examples:

    python -m app.background_cli "echo hello > \"$HOME\\Documents\\hi.txt\""
    python -m app.background_cli "echo more >> notes.txt" --folder Documents
    python -m app.background_cli "sed -i 's/old/new/g' notes.txt"

The command is parsed and executed by BackgroundAgent, so the terminal
returns as soon as the job is queued. Use --wait to block for the result
instead of printing the queued confirmation.

Exit codes: 0 success, 1 the agent reported an error or timed out,
2 the text was not a file command JARVIS understands.
"""

import argparse
import sys

from computer_control.background_agent import BackgroundAgent
from computer_control.file_commands import FileController
from computer_control.files import FileManager


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="jarvis-bg",
        description="Run a file command on JARVIS's background agent.",
    )
    parser.add_argument("command", help="shell-style file command, e.g. 'echo hi > file.txt'")
    parser.add_argument(
        "--wait",
        type=float,
        default=None,
        help="block up to N seconds and print the result (default: queue only)",
    )
    args = parser.parse_args(argv)

    manager = FileManager()
    controller = FileController(manager=manager)
    job = controller.make_job(args.command)

    if job is None:
        print("That is not a file command I can run in the background.")
        return 2

    agent = BackgroundAgent(manager=manager)
    agent.start()

    try:
        task = agent.submit(**job)

        if args.wait is None:
            print(f"Queued in the background (task {task[:8]}).")
            return 0

        result = agent.wait(task, timeout=args.wait)
    finally:
        agent.stop()

    if result is None:
        print("The background agent did not finish in time.")
        return 1

    print(result["message"])
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())