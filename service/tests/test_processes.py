import os
import tempfile
import unittest
from pathlib import Path

from herdr_pip_service.processes import ancestry, app_pids, client_ancestries, is_client, parse_ppid


class IsClient(unittest.TestCase):
    def check(self, expected: bool, session: str, *commands: str) -> None:
        for command in commands:
            with self.subTest(command=command, session=session):
                self.assertIs(is_client(command.split(), session), expected)

    def test_default_session(self) -> None:
        self.check(
            True,
            "",
            "herdr",
            "/home/u/.local/bin/herdr",
            "herdr session attach default",
            "/bin/bash /tmp/home/.local/bin/herdr",
            "/usr/bin/env herdr",
            "herdr --session",
        )
        self.check(True, "default", "herdr")

    def test_named_session(self) -> None:
        self.check(True, "work", "herdr --session work", "herdr --session=work", "herdr session attach work")
        self.check(False, "work", "herdr", "herdr --session=work agent list")
        self.check(False, "", "herdr --session work")

    def test_other_commands(self) -> None:
        self.check(
            False,
            "",
            "",
            "zsh",
            "herdr-hud",
            "vim herdr",
            "less /home/u/.local/bin/herdr",
            "bash -c herdr",
            "herdr server",
            "herdr agent list",
            "herdr --session work agent list",
            "herdr session list",
            "herdr terminal title set x",
            "herdr plugin list",
            "herdr --remote box",
            "herdr --machine box agent list",
            *(f"herdr {flag}" for flag in ("--version", "-V", "-h", "--help", "--skill", "--default-config")),
        )


class Ancestry(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.proc = Path(directory.name)

    def add(self, pid: int, ppid: int, *argv: str) -> None:
        path = self.proc / str(pid)
        path.mkdir()
        (path / "stat").write_text(f"{pid} (x) S {ppid} 1 1")
        (path / "cmdline").write_text("".join(f"{arg}\0" for arg in argv))

    def test_parse_ppid(self) -> None:
        self.assertEqual(parse_ppid("6039 (herdr) S 5223 6039 5223 34816"), 5223)
        self.assertEqual(parse_ppid("42 (weird) name)) R 7 42 7"), 7)
        self.assertEqual(parse_ppid("garbage"), 0)

    def test_from_the_client_up(self) -> None:
        self.add(30, 20, "herdr")
        self.add(20, 10, "zsh")
        self.add(10, 1, "ptyxis")
        self.add(40, 20, "herdr", "agent", "list")
        self.add(50, 20, "/home/u/.local/bin/herdr-app")
        (self.proc / "self").mkdir()
        self.assertEqual(client_ancestries("", self.proc), [[30, 20, 10]])
        self.assertEqual(client_ancestries("work", self.proc), [])
        self.assertEqual(app_pids(self.proc), [[50]])

    def test_a_loop_ends(self) -> None:
        self.add(7, 8)
        self.add(8, 7)
        self.assertEqual(ancestry(7, self.proc), [7, 8])

    @unittest.skipUnless(os.path.isdir("/proc/self"), "needs /proc")
    def test_real_proc(self) -> None:
        self.assertEqual(
            ancestry(os.getpid())[:2], [os.getpid(), os.getppid()][: 2 if os.getppid() > 1 else 1]
        )
