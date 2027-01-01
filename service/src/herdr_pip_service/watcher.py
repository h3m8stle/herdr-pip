"""Follows Herdr: the terminal app, the desktop app, or both.

Events only tell that something changed: each one triggers a new reading of the agents. A timer does the
same, slowly while the event stream is connected and every poll_seconds when it is not.
"""

import asyncio
import logging
from collections.abc import Callable, Coroutine
from functools import partial

from .common import HerdrError, HerdrNotFoundError, Source, Status

LIVE_POLL_S = 60
RETRY_MIN_S = 2
RETRY_MAX_S = 60
LINE_LIMIT = 16 * 1024 * 1024

log = logging.getLogger(__name__)

OnChange = Callable[[bool, Status], None]


class Watcher:
    def __init__(
        self, source: Source, poll_seconds: int, on_change: OnChange, on_crash: Callable[[], None]
    ) -> None:
        self._source = source
        self._poll_seconds = max(1, poll_seconds)
        self._on_change = on_change
        self._on_crash = on_crash
        self._warned = False
        self._refresh = asyncio.Event()
        self._status: Status | None = None
        self._live = False
        self._reported: tuple[bool, Status] | None = None
        self._panes: frozenset[str] | None = None
        self._stream_task: asyncio.Task[None] | None = None
        self._poll_task = self._start(self._poll())

    def stop(self) -> None:
        self._poll_task.cancel()
        if self._stream_task:
            self._stream_task.cancel()

    def _start(self, work: Coroutine[None, None, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        task.add_done_callback(self._ended)
        return task

    def _ended(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (error := task.exception()):
            log.error("watching failed", exc_info=error)
            self._on_crash()

    async def _poll(self) -> None:
        while True:
            self._refresh.clear()
            self._status = await self._source.list_agents()
            if self._status.kind != "agents":
                self._follow(None)
            elif self._source.stream_per_pane:
                self._follow(frozenset(a.pane_id for a in self._status.agents if a.pane_id))
            else:
                self._follow(frozenset())
            self._report()
            seconds = max(self._poll_seconds, LIVE_POLL_S) if self._live else self._poll_seconds
            try:
                async with asyncio.timeout(seconds):
                    await self._refresh.wait()
                await asyncio.sleep(self._source.settle_s)
            except TimeoutError:
                pass

    def _follow(self, panes: frozenset[str] | None) -> None:
        """Subscribe to these panes, or to nothing when herdr is not answering."""
        if panes == self._panes:
            return
        self._panes = panes
        if self._stream_task:
            self._stream_task.cancel()
            self._stream_task = None
        self._live = False
        if panes is not None:
            self._stream_task = self._start(self._stream(panes))

    async def _stream(self, panes: frozenset[str]) -> None:
        retry = RETRY_MIN_S
        while True:
            try:
                await self._read_events(panes)
            except (HerdrError, HerdrNotFoundError, OSError, ValueError) as e:
                if self._live:
                    retry, self._warned = RETRY_MIN_S, False
                if not self._warned:
                    log.warning("event stream unavailable, polling instead: %s", e)
                    self._warned = True
            self._set_live(False)
            await asyncio.sleep(retry)
            retry = min(retry * 2, RETRY_MAX_S)

    async def _read_events(self, panes: frozenset[str]) -> None:
        path = await self._source.find_socket()
        reader, writer = await asyncio.open_unix_connection(path, limit=LINE_LIMIT)
        try:
            writer.write(self._source.subscribe_request(panes))
            await writer.drain()
            while line := await reader.readline():
                kind = self._source.parse_stream_line(line.decode(errors="replace"))
                if kind == "started":
                    self._set_live(True)
                elif kind == "event":
                    self._refresh.set()
            raise HerdrError("herdr closed the event stream")
        finally:
            writer.close()

    def _set_live(self, live: bool) -> None:
        if live != self._live:
            self._live = live
            self._refresh.set()
            self._report()

    def _report(self) -> None:
        if self._status is None or self._reported == (self._live, self._status):
            return
        self._reported = (self._live, self._status)
        self._on_change(self._live, self._status)


class Watchers:
    """Follows several sources and reports them as one."""

    def __init__(
        self, sources: list[Source], poll_seconds: int, on_change: OnChange, on_crash: Callable[[], None]
    ) -> None:
        self._on_change = on_change
        self._latest: dict[int, tuple[bool, Status]] = {}
        self._reported: tuple[bool, Status] | None = None
        self._watchers = [
            Watcher(source, poll_seconds, partial(self._changed, i), on_crash)
            for i, source in enumerate(sources)
        ]

    def stop(self) -> None:
        for watcher in self._watchers:
            watcher.stop()

    def _changed(self, i: int, live: bool, status: Status) -> None:
        self._latest[i] = (live, status)
        if len(self._latest) < len(self._watchers):
            return  # agents that only show up in a second report would look new
        combined = combine([self._latest[i] for i in sorted(self._latest)])
        if combined != self._reported:
            self._reported = combined
            self._on_change(*combined)


def combine(reports: list[tuple[bool, Status]]) -> tuple[bool, Status]:
    """All agents of the sources that answer. If none does, the most telling reason."""
    running = [(live, status) for live, status in reports if status.kind == "agents"]
    if running:
        agents = tuple(agent for _, status in running for agent in status.agents)
        return all(live for live, _ in running), Status("agents", agents=agents)
    reasons = ("error", "offline", "missing")
    return False, min((status for _, status in reports), key=lambda status: reasons.index(status.kind))
