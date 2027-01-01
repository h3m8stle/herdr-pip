"""The watcher against a fake herdr executable and a fake event socket."""

import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from herdr_pip_service import common
from herdr_pip_service.common import HerdrError, Status
from herdr_pip_service.herdr import Tui
from herdr_pip_service.watcher import Watcher, combine

SCRIPT = """#!/bin/sh
cd "$(dirname "$0")"
echo "$*" >>calls
case "$*" in
*"agent list") cat agents ;;
*"status server") echo "socket: $PWD/sock" ;;
*"agent focus bad") echo '{"error":{"code":"agent_not_found","message":"no"}}' >&2; exit 1 ;;
esac
"""


def is_running(pid: int) -> bool:
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True).stdout
    return state[:1] not in (b"", b"Z")


class WatcherTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        directory = tempfile.TemporaryDirectory(dir="/tmp" if os.access("/tmp", os.W_OK) else None)
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.set_status("working")
        self.herdr = self.dir / "herdr"
        self.herdr.write_text(SCRIPT)
        self.herdr.chmod(0o755)
        patch = mock.patch.dict(os.environ, {"PATH": f"{self.dir}:/usr/bin:/bin", "HOME": str(self.dir)})
        patch.start()
        self.addCleanup(patch.stop)
        self.crashed = asyncio.Event()
        self.changes: asyncio.Queue[tuple[bool, Status]] = asyncio.Queue()

    def set_status(self, status: str) -> None:
        agent = {"pane_id": "p1", "agent": "claude", "agent_status": status}
        (self.dir / "agents").write_text(json.dumps({"result": {"agents": [agent]}}))

    def watch(self, session: str = "", poll_seconds: int = 300) -> None:
        watcher = Watcher(
            Tui(session),
            poll_seconds,
            lambda live, status: self.changes.put_nowait((live, status)),
            self.crashed.set,
        )
        self.addCleanup(watcher.stop)

    async def wait_for(self, live: bool, kind: str, *statuses: str) -> None:
        async with asyncio.timeout(5):
            while True:
                change, status = await self.changes.get()
                if (change, status.kind, [a.status for a in status.agents]) == (live, kind, list(statuses)):
                    return

    async def test_events_refresh_and_a_lost_stream_is_reported(self) -> None:
        writers: list[asyncio.StreamWriter] = []

        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await reader.readline()
            writer.write(b'{"result":{"type":"subscription_started"}}\n')
            writers.append(writer)

        server = await asyncio.start_unix_server(serve, self.dir / "sock")
        self.watch()
        await self.wait_for(True, "agents", "working")
        self.set_status("done")
        writers[0].write(b'{"event":"pane.agent_status_changed"}\n')
        await self.wait_for(True, "agents", "done")
        server.close()
        writers[0].close()
        await self.wait_for(False, "agents", "done")

    async def test_polls_without_a_stream(self) -> None:
        with self.assertLogs("herdr_pip_service.watcher", "WARNING"):
            self.watch(session="work", poll_seconds=1)
            await self.wait_for(False, "agents", "working")
            self.set_status("blocked")
            await self.wait_for(False, "agents", "blocked")
        self.assertIn("--session=work agent list", (self.dir / "calls").read_text().splitlines())

    async def test_a_crash_is_reported(self) -> None:
        with (
            mock.patch.object(Tui, "list_agents", side_effect=RuntimeError("bug")),
            self.assertLogs("herdr_pip_service.watcher", "ERROR"),
        ):
            self.watch()
            async with asyncio.timeout(5):
                await self.crashed.wait()

    async def test_a_timeout_ends_what_a_wrapper_started(self) -> None:
        self.herdr.write_text('#!/bin/sh\nsleep 30 &\necho $! >"$(dirname "$0")/pid"\nwait\n')
        with mock.patch.object(common, "TIMEOUT_S", 2):
            self.assertEqual((await Tui("").list_agents()).message, "herdr agent list timed out")
        pid = int((self.dir / "pid").read_text())
        for _ in range(100):
            if not await asyncio.to_thread(is_running, pid):
                return
            await asyncio.sleep(0.05)
        self.fail("still running")

    async def test_missing_herdr(self) -> None:
        self.herdr.unlink()
        self.watch()
        await self.wait_for(False, "missing")

    async def test_focus(self) -> None:
        await Tui("").focus_agent("p1")
        self.assertEqual((self.dir / "calls").read_text(), "agent focus p1\n")
        with self.assertRaisesRegex(HerdrError, "agent_not_found: no"):
            await Tui("").focus_agent("bad")


class Combine(unittest.TestCase):
    def test_agents_of_every_source_that_answers(self) -> None:
        a = common.Agent("p1", "claude", "done", "", "", "")
        b = common.Agent("app:t7", "pi", "working", "", "", "")
        tui, app = Status("agents", agents=(a,)), Status("agents", agents=(b,))
        self.assertEqual(combine([(True, tui), (True, app)]), (True, Status("agents", agents=(a, b))))
        self.assertEqual(combine([(True, tui), (False, app)]), (False, Status("agents", agents=(a, b))))
        self.assertEqual(combine([(False, Status("missing")), (True, app)]), (True, app))

    def test_the_most_telling_reason_when_none_answers(self) -> None:
        missing, offline, error = Status("missing"), Status("offline"), Status("error", "x")
        self.assertEqual(combine([(False, missing), (False, offline)]), (False, offline))
        self.assertEqual(combine([(False, offline), (False, error)]), (False, error))
        self.assertEqual(combine([(False, missing), (False, missing)]), (False, missing))
