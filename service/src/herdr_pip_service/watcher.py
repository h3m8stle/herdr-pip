"""Follows one herdr session.

Herdr's events only say that something changed: each one triggers a new `herdr agent list`. A timer does the
same, slowly while the event stream is connected and every poll_seconds when it is not.
"""

import asyncio
import logging
from collections.abc import Callable, Coroutine

from . import herdr

LIVE_POLL_S = 60
RETRY_MIN_S = 2
RETRY_MAX_S = 60
LINE_LIMIT = 1024 * 1024

log = logging.getLogger(__name__)

OnChange = Callable[[bool, herdr.Status], None]


class Watcher:
    def __init__(
        self, session: str, poll_seconds: int, on_change: OnChange, on_crash: Callable[[], None]
    ) -> None:
        self._session = session
        self._poll_seconds = max(1, poll_seconds)
        self._on_change = on_change
        self._on_crash = on_crash
        self._warned = False
        self._refresh = asyncio.Event()
        self._status: herdr.Status | None = None
        self._live = False
        self._reported: tuple[bool, herdr.Status] | None = None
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
            self._status = await herdr.list_agents(self._session)
            self._follow(
                frozenset(a.pane_id for a in self._status.agents if a.pane_id)
                if self._status.kind == "agents"
                else None
            )
            self._report()
            seconds = max(self._poll_seconds, LIVE_POLL_S) if self._live else self._poll_seconds
            try:
                async with asyncio.timeout(seconds):
                    await self._refresh.wait()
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
            except (herdr.HerdrError, herdr.HerdrNotFoundError, OSError, ValueError) as e:
                if self._live:
                    retry, self._warned = RETRY_MIN_S, False
                if not self._warned:
                    log.warning("event stream unavailable, polling instead: %s", e)
                    self._warned = True
            self._set_live(False)
            await asyncio.sleep(retry)
            retry = min(retry * 2, RETRY_MAX_S)

    async def _read_events(self, panes: frozenset[str]) -> None:
        path = await herdr.find_socket(self._session)
        reader, writer = await asyncio.open_unix_connection(path, limit=LINE_LIMIT)
        try:
            writer.write(herdr.subscribe_request(panes))
            await writer.drain()
            while line := await reader.readline():
                kind = herdr.parse_stream_line(line.decode(errors="replace"))
                if kind == "started":
                    self._set_live(True)
                elif kind == "event":
                    self._refresh.set()
            raise herdr.HerdrError("herdr closed the event stream")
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
