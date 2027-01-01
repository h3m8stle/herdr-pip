"""Every herdr command this service runs, and the parsing of what herdr prints."""

import asyncio
import contextlib
import json
import os
import re
import shutil
import signal
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

TIMEOUT_S = 10
STATUSES = ("blocked", "done", "working", "idle", "unknown")
PANE_EVENTS = ("pane.created", "pane.closed", "pane.exited", "pane.agent_detected")


class HerdrNotFoundError(Exception):
    """herdr is neither in PATH nor in ~/.local/bin."""


class HerdrError(Exception):
    """herdr could not be run, or reported an error."""


class Agent(NamedTuple):
    """One agent, in the field order of the StatusChanged signal."""

    pane_id: str
    name: str
    status: str
    status_label: str
    title: str
    project: str


@dataclass(frozen=True)
class Status:
    kind: str  # agents, offline, missing or error
    message: str = ""
    agents: tuple[Agent, ...] = ()


@dataclass(frozen=True)
class Output:
    ok: bool
    stdout: str
    stderr: str


async def list_agents(session: str) -> Status:
    """herdr [--session=NAME] agent list"""
    try:
        return parse_status(await _run(session, "agent", "list"))
    except HerdrNotFoundError:
        return Status("missing")
    except HerdrError as e:
        return Status("error", str(e))


async def focus_agent(session: str, pane_id: str) -> None:
    """herdr [--session=NAME] agent focus PANE"""
    output = await _run(session, "agent", "focus", pane_id)
    if not output.ok:
        raise HerdrError(parse_status(output).message or "herdr is not running")


async def find_socket(session: str) -> str:
    """herdr [--session=NAME] status server"""
    path = parse_socket_path((await _run(session, "status", "server")).stdout)
    if path is None:
        raise HerdrError("herdr status server printed no socket path")
    return path


def find_herdr() -> str:
    path = shutil.which("herdr") or shutil.which(Path.home() / ".local/bin/herdr")
    if path is None:
        raise HerdrNotFoundError("herdr was not found in PATH or ~/.local/bin")
    return os.fspath(path)


async def _run(session: str, *args: str) -> Output:
    command = [find_herdr(), *([f"--session={session}"] if session else []), *args]
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except (OSError, ValueError) as e:
        raise HerdrError(str(e)) from e
    try:
        async with asyncio.timeout(TIMEOUT_S):
            stdout, stderr = await process.communicate()
    except TimeoutError as e:
        raise HerdrError(f"herdr {' '.join(args)} timed out") from e
    finally:
        if process.returncode is None:
            # herdr may be a wrapper script: end what it started too, which holds the pipes open
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
    return Output(process.returncode == 0, stdout.decode(errors="replace"), stderr.decode(errors="replace"))


def is_pane_id(pane_id: str) -> bool:
    """Reject empty values and anything herdr would read as a flag."""
    return re.fullmatch(r"[^-\s]\S*", pane_id) is not None


def parse_status(output: Output) -> Status:
    agents = parse_agents(output.stdout) if output.ok else None
    if agents is not None:
        return Status("agents", agents=agents)
    error = parse_error(output.stderr) or parse_error(output.stdout)
    if error is None:
        return Status("error", _text(output.stderr.strip() or "unexpected output")[:200])
    code, message = error
    return Status("offline") if code == "server_not_running" else Status("error", f"{code}: {message}")


def parse_agents(text: str) -> tuple[Agent, ...] | None:
    agents = _dict(_dict(_json(text)).get("result")).get("agents")
    return tuple(_agent(_dict(a)) for a in agents) if isinstance(agents, list) else None


def _agent(raw: dict[str, Any]) -> Agent:
    status = raw.get("agent_status")
    if status not in STATUSES:
        status = "unknown"
    return Agent(
        pane_id=_first(raw.get("pane_id")),
        name=_first(raw.get("display_agent"), raw.get("name"), raw.get("agent")) or "?",
        status=status,
        status_label=_first(_dict(raw.get("state_labels")).get(status)),
        title=_first(raw.get("title"), raw.get("terminal_title_stripped"), raw.get("terminal_title")),
        project=_first(raw.get("cwd"), raw.get("foreground_cwd")).rstrip("/").rpartition("/")[2],
    )


def parse_error(text: str) -> tuple[str, str] | None:
    """The (code, message) of a herdr error object."""
    error = _dict(_dict(_json(text)).get("error"))
    code = error.get("code")
    return (_text(code), _first(error.get("message"))) if isinstance(code, str) else None


def parse_socket_path(text: str) -> str | None:
    match = re.search(r"^[ \t]*socket:[ \t]*(\S.*)$", text, re.MULTILINE)
    return match[1].strip() if match else None


def subscribe_request(pane_ids: frozenset[str]) -> bytes:
    subscriptions = [{"type": event} for event in PANE_EVENTS]
    subscriptions += [{"type": "pane.agent_status_changed", "pane_id": pane} for pane in sorted(pane_ids)]
    request = {
        "id": "herdr-pip",
        "method": "events.subscribe",
        "params": {"subscriptions": subscriptions},
    }
    return json.dumps(request, separators=(",", ":")).encode() + b"\n"


def parse_stream_line(line: str) -> str:
    """Classify a line of the event stream: started, event or other. Raises HerdrError for an error."""
    error = parse_error(line)
    if error:
        raise HerdrError(": ".join(error))
    value = _dict(_json(line))
    if isinstance(value.get("event"), str):
        return "event"
    return "started" if _dict(value.get("result")).get("type") == "subscription_started" else "other"


def _json(text: str) -> object:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first(*values: object) -> str:
    """The first value that is a non-blank string."""
    return next((_text(v) for v in values if isinstance(v, str) and v.strip()), "")


def _text(value: str) -> str:
    """D-Bus strings hold neither NUL nor lone surrogates, which JSON can escape."""
    return value.replace("\0", "").encode(errors="replace").decode()
