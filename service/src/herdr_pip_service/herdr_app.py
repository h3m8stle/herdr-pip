"""The Herdr desktop app: herdr-core's documented JSON-RPC socket for the agents, `herdr-app do` to show one.

The `hc` command is not used to list them, because it starts herdr-core when it is not running.
API: https://github.com/herdrdev/herdr-core/blob/master/schema/README.md
Seen turns: https://github.com/herdrdev/herdr-app/blob/master/docs/labels.md
"""

import asyncio
import json
import os
import re
import tomllib
from pathlib import Path
from typing import Any

from .common import (
    TIMEOUT_S,
    Agent,
    HerdrError,
    HerdrNotFoundError,
    Status,
    as_dict,
    find_program,
    first_text,
    parse_json,
    run,
)

PREFIX = "app:"
LINE_LIMIT = 16 * 1024 * 1024
EVENTS = {"created", "lost", "restarted", "finished", "removed", "status", "turn", "labels"}


class App:
    stream_per_pane = False
    # When a turn ends while you look at it, the app marks it as seen. Read at once, it would pass for done.
    settle_s = 0.3

    async def list_agents(self) -> Status:
        try:
            reader, writer = await asyncio.open_unix_connection(socket_path(), limit=LINE_LIMIT)
        except (OSError, ValueError):
            return Status("offline" if is_installed() else "missing")
        try:
            writer.write(request("terminal.list"))
            async with asyncio.timeout(TIMEOUT_S):
                return parse_terminals((await reader.readline()).decode(errors="replace"))
        except TimeoutError:
            return Status("error", "herdr-core did not answer")
        except (OSError, ValueError) as e:
            return Status("error", str(e))
        finally:
            writer.close()

    async def focus_agent(self, pane_id: str) -> None:
        """herdr-app do agent.focus --terminal ADDRESS"""
        address = pane_id.removeprefix(PREFIX)
        output = await run(find_program("herdr-app"), "do", "agent.focus", "--terminal", address)
        if not output.ok:
            error = first_text(as_dict(parse_json(output.stdout)).get("error"), output.stderr.strip())
            raise HerdrError(error or "herdr-app could not show the agent")

    async def find_socket(self) -> str:
        return socket_path()

    def subscribe_request(self, pane_ids: frozenset[str]) -> bytes:
        return request("events.subscribe")

    def parse_stream_line(self, line: str) -> str:
        message = as_dict(parse_json(line))
        error = error_text(message)
        if error:
            raise HerdrError(error)
        if "result" in message:
            return "started"
        event = as_dict(message.get("params")).get("type") if message.get("method") == "event" else None
        return "event" if message.get("method") == "missed" or event in EVENTS else "other"


def is_installed() -> bool:
    for name in ("herdr-app", "herdr-core"):
        try:
            find_program(name)
        except HerdrNotFoundError:
            continue
        return True
    return False


def socket_path() -> str:
    """Where herdr-core listens, by its own rules (docs/security.md, State and endpoints)."""
    chosen = os.environ.get("HC_SOCKET") or _configured_socket()
    if chosen:
        return chosen
    session = os.environ.get("HC_SESSION", "").strip() or "default"
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    if runtime.is_dir():
        return str(runtime / "herdr-core" / f"{session}.sock")
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return str(state / "herdr-core" / session / f"{session}.sock")


def _configured_socket() -> str | None:
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    try:
        socket = tomllib.loads((config / "herdr-core/config.toml").read_text()).get("socket")
    except (OSError, ValueError):
        return None
    return socket if isinstance(socket, str) and socket else None


def request(method: str) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}).encode() + b"\n"


def error_text(message: dict[str, Any]) -> str:
    error = as_dict(message.get("error"))
    return first_text(error.get("message"), "herdr-core reported an error") if error else ""


def parse_terminals(line: str) -> Status:
    message = as_dict(parse_json(line))
    terminals = as_dict(message.get("result")).get("terminals")
    if not isinstance(terminals, list):
        return Status("error", error_text(message) or "unexpected answer from herdr-core")
    agents = (_agent(as_dict(t)) for t in terminals)
    return Status("agents", agents=tuple(a for a in agents if a))


def _agent(terminal: dict[str, Any]) -> Agent | None:
    """An agent is a live terminal whose program reports a status."""
    report = as_dict(terminal.get("status"))
    state = first_text(report.get("state"))
    address = first_text(terminal.get("address"))
    if not state or not address or terminal.get("state") != "live":
        return None
    foreground = as_dict(terminal.get("foreground"))
    title = first_text(report.get("title"), terminal.get("title"))
    return Agent(
        pane_id=PREFIX + address,
        name=first_text(report.get("app"), foreground.get("name")) or "?",
        status=shown_status(state, terminal.get("turn"), as_dict(terminal.get("labels")).get("herdr.seen")),
        status_label="error" if state == "error" else "",
        title=re.sub(r"^[\W_]\s+", "", title),  # a spinner or an agent's symbol
        project=first_text(foreground.get("cwd"), terminal.get("cwd")).rstrip("/").rpartition("/")[2],
    )


def shown_status(state: str, turn: object, seen: object) -> str:
    """As the app shows it: finished is "done" until a person has looked at that turn."""
    if state == "working":
        return "working"
    if state in ("blocked", "error"):
        return "blocked"
    if isinstance(turn, int) and isinstance(seen, str) and seen.isdecimal():
        return "done" if turn > int(seen) else "idle"
    return "done" if state == "done" else "idle"
