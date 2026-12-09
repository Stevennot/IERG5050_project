"""Exchange workflow steps with a local LangGraph worker over standard IO."""

from collections.abc import Callable
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
from threading import Thread
from typing import TextIO


PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKER_TIMEOUT_SECONDS = 30


class WorkflowError(Exception):
    """The LangGraph worker did not finish the workflow."""


def graph_python() -> Path:
    relative_path = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    default = PROJECT_ROOT / ".venv-langgraph" / relative_path
    interpreter = Path(os.environ.get("STATEGUARD_LANGGRAPH_PYTHON", str(default))).expanduser().resolve()
    if not interpreter.is_file():
        raise ValueError(f"LangGraph Python is missing at {interpreter}. See README.md for setup.")
    return interpreter


def _read_lines(stream: TextIO, inbox: Queue[str | None]) -> None:
    try:
        for line in stream:
            inbox.put(line)
    finally:
        inbox.put(None)


def _send(stream: TextIO, payload: dict) -> None:
    stream.write(json.dumps(payload) + "\n")
    stream.flush()


def run_langgraph(
    interpreter: Path,
    callbacks: dict[str, Callable[[], dict]],
    *,
    repair_enabled: bool,
    completed_steps: list[str],
) -> str:
    environment = os.environ.copy()
    environment.pop("STATEGUARD_API_KEY", None)
    environment["LANGSMITH_TRACING"] = "false"
    environment["LANGCHAIN_TRACING_V2"] = "false"
    try:
        worker = subprocess.Popen(
            [str(interpreter), "-X", "utf8", "-m", "stateguard.langgraph_flow"],
            cwd=PROJECT_ROOT,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
    except OSError as error:
        raise WorkflowError(f"Could not start the LangGraph worker ({type(error).__name__}).") from error

    with worker:
        assert worker.stdin is not None and worker.stdout is not None
        inbox: Queue[str | None] = Queue()
        Thread(target=_read_lines, args=(worker.stdout, inbox), daemon=True).start()
        try:
            _send(worker.stdin, {"repair_enabled": repair_enabled})
            while True:
                line = inbox.get(timeout=WORKER_TIMEOUT_SECONDS)
                if line is None:
                    raise WorkflowError("The LangGraph worker exited before completing the workflow.")
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise WorkflowError("The LangGraph worker sent an invalid response.")
                if message.get("finished") is True:
                    worker_version = message.get("langgraph_version")
                    if not isinstance(worker_version, str):
                        raise WorkflowError("The LangGraph worker did not report its version.")
                    if worker.wait(timeout=WORKER_TIMEOUT_SECONDS) != 0:
                        raise WorkflowError("The LangGraph worker failed while exiting.")
                    return worker_version
                step = message.get("step")
                if not isinstance(step, str) or step not in callbacks or step in completed_steps:
                    raise WorkflowError("The LangGraph worker requested an invalid or repeated step.")
                result = callbacks[step]()
                completed_steps.append(step)
                _send(worker.stdin, result)
        except (Empty, subprocess.TimeoutExpired) as error:
            raise WorkflowError("The LangGraph worker timed out.") from error
        except (OSError, json.JSONDecodeError) as error:
            raise WorkflowError("The LangGraph worker connection failed.") from error
        finally:
            if worker.poll() is None:
                worker.kill()
