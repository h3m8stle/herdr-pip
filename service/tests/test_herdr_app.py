import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from herdr_pip_service.common import HerdrError, Status
from herdr_pip_service.herdr_app import App, parse_terminals, shown_status, socket_path


def terminal(**fields: object) -> dict[str, object]:
    return {
        "address": "t7",
        "state": "live",
        "cwd": "/home/u",
        "labels": {},
        "status": {"state": "working"},
        **fields,
    }


def parse(*terminals: dict[str, object]) -> Status:
    return parse_terminals(json.dumps({"id": 1, "result": {"terminals": terminals}}))


class Terminals(unittest.TestCase):
    def test_an_agent(self) -> None:
        status = parse(
            terminal(
                address="vps/t7",
                status={"state": "done", "app": "claude"},
                title="✳ Fix the bug",
                turn=3,
                labels={"herdr.seen": "2"},
                foreground={"pid": 1, "name": "node", "argv": [], "cwd": "/home/u/code/api/"},
            )
        )
        self.assertEqual(status.kind, "agents")
        self.assertEqual(status.agents, (("app:vps/t7", "claude", "done", "", "Fix the bug", "api"),))

    def test_only_live_programs_that_report_are_agents(self) -> None:
        self.assertEqual(
            parse(terminal(status=None), terminal(state="finished"), terminal(address=None)).agents, ()
        )

    def test_an_error_needs_you(self) -> None:
        agent = parse(terminal(status={"state": "error"}, foreground={"name": "pi"})).agents[0]
        self.assertEqual((agent.name, agent.status, agent.status_label), ("pi", "blocked", "error"))

    def test_bad_answers(self) -> None:
        self.assertEqual(parse_terminals(""), Status("error", "unexpected answer from herdr-core"))
        self.assertEqual(parse_terminals('{"error":{"message":"no"}}'), Status("error", "no"))

    def test_done_until_seen(self) -> None:
        for state, turn, seen, expected in (
            ("idle", 3, "2", "done"),
            ("done", 3, "3", "idle"),
            ("idle", 0, "0", "idle"),
            ("working", 3, "2", "working"),
            ("blocked", 3, "3", "blocked"),
            ("done", 3, None, "done"),
            ("idle", 3, None, "idle"),
            ("done", 3, "junk", "done"),
        ):
            with self.subTest(state=state, turn=turn, seen=seen):
                self.assertEqual(shown_status(state, turn, seen), expected)


class Stream(unittest.TestCase):
    def test_lines(self) -> None:
        def kind(**message: object) -> str:
            return App().parse_stream_line(json.dumps(message))

        self.assertEqual(kind(id=1, result={"seq": 1, "terminals": []}), "started")
        self.assertEqual(kind(method="event", params={"type": "status"}), "event")
        self.assertEqual(kind(method="event", params={"type": "title"}), "other")
        self.assertEqual(kind(method="missed", params={}), "event")
        self.assertEqual(kind(method="heartbeat", params={}), "other")
        with self.assertRaisesRegex(HerdrError, "no"):
            kind(id=1, error={"message": "no"})


class SocketPath(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)

    def path(self, **env: str) -> str:
        with mock.patch.dict(os.environ, {"HOME": str(self.dir), **env}, clear=True):
            return socket_path()

    def test_rules(self) -> None:
        run = str(self.dir)
        self.assertEqual(self.path(XDG_RUNTIME_DIR=run), f"{run}/herdr-core/default.sock")
        self.assertEqual(self.path(XDG_RUNTIME_DIR=run, HC_SESSION=" x "), f"{run}/herdr-core/x.sock")
        self.assertEqual(
            self.path(XDG_RUNTIME_DIR="/missing"), f"{run}/.local/state/herdr-core/default/default.sock"
        )
        config = self.dir / ".config/herdr-core/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text('socket = "/c.sock"\n')
        self.assertEqual(self.path(XDG_RUNTIME_DIR=run), "/c.sock")
        self.assertEqual(self.path(HC_SOCKET="/e.sock"), "/e.sock")
