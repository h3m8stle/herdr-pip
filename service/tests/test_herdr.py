import json
import unittest
from pathlib import Path

from herdr_pip_service import common, herdr
from herdr_pip_service.common import HerdrError, Output, Status

FIXTURES = Path(__file__).parents[2] / "test/fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


def agents(**fields: object) -> tuple[common.Agent, ...]:
    return herdr.parse_agents(json.dumps({"result": {"agents": [fields]}})) or ()


class ParseAgents(unittest.TestCase):
    def test_captured_list(self) -> None:
        parsed = herdr.parse_agents(fixture("agent-list.json"))
        assert parsed
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[1], ("wA:p1", "codex", "working", "", "Example task 2", "example"))

    def test_other_output_is_rejected(self) -> None:
        for text in ("not json", fixture("agent-get.json"), fixture("error-server-not-running.json")):
            self.assertIsNone(herdr.parse_agents(text))

    def test_odd_values(self) -> None:
        self.assertEqual(agents(agent_status="dancing"), (("", "?", "unknown", "", "", ""),))
        self.assertEqual(agents(agent_status=["done"])[0].status, "unknown")

    def test_display_overrides(self) -> None:
        parsed = herdr.parse_agents(fixture("agent-list.synthetic-metadata.json")) or ()
        self.assertEqual(
            [(a.name, a.title, a.status, a.status_label) for a in parsed],
            [
                ("Claude: auth", "Refactor auth middleware", "done", "review ready"),
                ("fixer", "", "blocked", ""),
                ("?", "zsh", "unknown", ""),
            ],
        )

    def test_project_is_the_last_directory(self) -> None:
        self.assertEqual(agents(cwd="/home/u/code/api/")[0].project, "api")
        self.assertEqual(agents(foreground_cwd="/srv/web")[0].project, "web")

    def test_text_is_valid_for_dbus(self) -> None:
        self.assertEqual(agents(title="a\0b\ud800")[0].title, "ab?")


class ParseStatus(unittest.TestCase):
    def test_agents(self) -> None:
        status = herdr.parse_status(Output(True, '{"result":{"agents":[]}}', ""))
        self.assertEqual(status, Status("agents"))

    def test_offline(self) -> None:
        text = fixture("error-server-not-running.json")
        self.assertEqual(herdr.parse_status(Output(False, "", text)).kind, "offline")
        self.assertEqual(herdr.parse_status(Output(False, text, "")).kind, "offline")

    def test_errors(self) -> None:
        status = herdr.parse_status(Output(False, "", fixture("error-agent-not-found.json")))
        self.assertEqual(status.kind, "error")
        self.assertRegex(status.message, "^agent_not_found: ")
        self.assertEqual(herdr.parse_status(Output(False, "", "segfault\n")).message, "segfault")
        self.assertEqual(herdr.parse_status(Output(False, "", "")).message, "unexpected output")
        self.assertEqual(len(herdr.parse_status(Output(False, "", "x" * 300)).message), 200)
        self.assertEqual(herdr.parse_status(Output(True, "not json", "")).kind, "error")


class EventStream(unittest.TestCase):
    def test_socket_path(self) -> None:
        self.assertEqual(
            herdr.parse_socket_path(fixture("status.txt")), "/home/user/.config/herdr/herdr.sock"
        )
        self.assertEqual(herdr.parse_socket_path("status: x\nsocket: /a b/herdr.sock"), "/a b/herdr.sock")
        self.assertIsNone(herdr.parse_socket_path("status: running\n"))
        self.assertIsNone(herdr.parse_socket_path("socket:   \n"))

    def test_subscribe_request(self) -> None:
        line = herdr.subscribe_request(frozenset({"w2:p1", "w1:p3"}))
        self.assertTrue(line.endswith(b"\n"))
        request = json.loads(line)
        self.assertEqual(request["method"], "events.subscribe")
        subscriptions = request["params"]["subscriptions"]
        self.assertEqual([s["pane_id"] for s in subscriptions if "pane_id" in s], ["w1:p3", "w2:p1"])
        self.assertIn({"type": "pane.agent_detected"}, subscriptions)

    def test_lines(self) -> None:
        self.assertEqual(
            herdr.parse_stream_line('{"id":"x","result":{"type":"subscription_started"}}'), "started"
        )
        self.assertEqual(herdr.parse_stream_line('{"event":"pane.closed","data":{}}'), "event")
        self.assertEqual(herdr.parse_stream_line("not json"), "other")
        self.assertEqual(herdr.parse_stream_line('{"id":"x","result":{"type":"pong"}}'), "other")
        with self.assertRaisesRegex(HerdrError, "invalid_request: bad"):
            herdr.parse_stream_line('{"error":{"code":"invalid_request","message":"bad"}}')


class PaneId(unittest.TestCase):
    def test_flags_and_blanks_are_rejected(self) -> None:
        self.assertTrue(common.is_pane_id("wA:p1"))
        for bad in ("", "--help", "w1 p1", "w1\n"):
            self.assertFalse(common.is_pane_id(bad), bad)
