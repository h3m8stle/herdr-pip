"""What both kinds of Herdr share: agents, running a command, reading JSON."""

import asyncio
import contextlib
import json
import os
import re
import shutil
import signal
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Protocol

TIMEOUT_S = 10


class HerdrNotFoundError(Exception):
    """The program is neither in PATH nor in ~/.local/bin."""


class HerdrError(Exception):
    """Herdr could not be reached, or reported an error."""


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


class Source(Protocol):
    """One kind of Herdr, as the watcher follows it."""

    stream_per_pane: bool  # whether subscribe_request depends on the panes
    settle_s: float  # how long to wait after an event before reading the agents

    async def list_agents(self) -> Status: ...
    async def find_socket(self) -> str: ...
    def subscribe_request(self, pane_ids: frozenset[str]) -> bytes: ...
    def parse_stream_line(self, line: str) -> str:
        """Classify a line of the event stream: started, event or other. Raises HerdrError for an error."""
        ...


def find_program(name: str) -> str:
    path = shutil.which(name) or shutil.which(Path.home() / ".local/bin" / name)
    if path is None:
        raise HerdrNotFoundError(f"{name} was not found in PATH or ~/.local/bin")
    return os.fspath(path)


async def run(*command: str) -> Output:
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
        raise HerdrError(f"{Path(command[0]).name} {' '.join(command[1:])} timed out") from e
    finally:
        if process.returncode is None:
            # herdr may be a wrapper script: end what it started too, which holds the pipes open
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
    return Output(process.returncode == 0, stdout.decode(errors="replace"), stderr.decode(errors="replace"))


def is_pane_id(pane_id: str) -> bool:
    """Reject empty values and anything herdr would read as a flag."""
    return re.fullmatch(r"[^-\s]\S*", pane_id) is not None


def parse_json(text: str) -> object:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def first_text(*values: object) -> str:
    """The first value that is a non-blank string."""
    return next((clean_text(v) for v in values if isinstance(v, str) and v.strip()), "")


def clean_text(value: str) -> str:
    """D-Bus strings hold neither NUL nor lone surrogates, which JSON can escape."""
    return value.replace("\0", "").encode(errors="replace").decode()
