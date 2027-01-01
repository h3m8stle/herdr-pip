"""Herdr TUI: every `herdr` command this service runs, and the parsing of what it prints."""

import json
import re
from typing import Any

from .common import (
    Agent,
    HerdrError,
    HerdrNotFoundError,
    Output,
    Status,
    as_dict,
    clean_text,
    find_program,
    first_text,
    parse_json,
    run,
)

STATUSES = ("blocked", "done", "working", "idle", "unknown")
PANE_EVENTS = ("pane.created", "pane.closed", "pane.exited", "pane.agent_detected")


class Tui:
    """One session of the herdr terminal app."""

    stream_per_pane = True
    settle_s = 0.0

    def __init__(self, session: str) -> None:
        self._session = session

    async def list_agents(self) -> Status:
        """herdr [--session=NAME] agent list"""
        try:
            return parse_status(await self._herdr("agent", "list"))
        except HerdrNotFoundError:
            return Status("missing")
        except HerdrError as e:
            return Status("error", str(e))

    async def focus_agent(self, pane_id: str) -> None:
        """herdr [--session=NAME] agent focus PANE"""
        output = await self._herdr("agent", "focus", pane_id)
        if not output.ok:
            raise HerdrError(parse_status(output).message or "herdr is not running")

    async def find_socket(self) -> str:
        """herdr [--session=NAME] status server"""
        path = parse_socket_path((await self._herdr("status", "server")).stdout)
        if path is None:
            raise HerdrError("herdr status server printed no socket path")
        return path

    async def _herdr(self, *args: str) -> Output:
        session = [f"--session={self._session}"] if self._session else []
        return await run(find_program("herdr"), *session, *args)

    def subscribe_request(self, pane_ids: frozenset[str]) -> bytes:
        return subscribe_request(pane_ids)

    def parse_stream_line(self, line: str) -> str:
        return parse_stream_line(line)


def parse_status(output: Output) -> Status:
    agents = parse_agents(output.stdout) if output.ok else None
    if agents is not None:
        return Status("agents", agents=agents)
    error = parse_error(output.stderr) or parse_error(output.stdout)
    if error is None:
        return Status("error", clean_text(output.stderr.strip() or "unexpected output")[:200])
    code, message = error
    return Status("offline") if code == "server_not_running" else Status("error", f"{code}: {message}")


def parse_agents(text: str) -> tuple[Agent, ...] | None:
    agents = as_dict(as_dict(parse_json(text)).get("result")).get("agents")
    return tuple(_agent(as_dict(a)) for a in agents) if isinstance(agents, list) else None


def _agent(raw: dict[str, Any]) -> Agent:
    status = raw.get("agent_status")
    if status not in STATUSES:
        status = "unknown"
    return Agent(
        pane_id=first_text(raw.get("pane_id")),
        name=first_text(raw.get("display_agent"), raw.get("name"), raw.get("agent")) or "?",
        status=status,
        status_label=first_text(as_dict(raw.get("state_labels")).get(status)),
        title=first_text(raw.get("title"), raw.get("terminal_title_stripped"), raw.get("terminal_title")),
        project=first_text(raw.get("cwd"), raw.get("foreground_cwd")).rstrip("/").rpartition("/")[2],
    )


def parse_error(text: str) -> tuple[str, str] | None:
    """The (code, message) of a herdr error object."""
    error = as_dict(as_dict(parse_json(text)).get("error"))
    code = error.get("code")
    return (clean_text(code), first_text(error.get("message"))) if isinstance(code, str) else None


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
    value = as_dict(parse_json(line))
    if isinstance(value.get("event"), str):
        return "event"
    return "started" if as_dict(value.get("result")).get("type") == "subscription_started" else "other"
