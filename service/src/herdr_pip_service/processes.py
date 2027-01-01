"""Finding Herdr's windows among the user's processes, through /proc."""

import os
import re
from pathlib import Path

INTERPRETERS = {"env", "sh", "bash", "dash", "zsh", "ksh", "fish"}

# Subcommands and flags with which herdr is not an interactive client.
NOT_CLIENT = set(
    "server agent pane workspace worktree tab api status notification integration config channel machine "
    "update completion completions terminal plugin --version -V --help -h --default-config --skill".split()
)


def client_ancestries(session: str, proc: Path = Path("/proc")) -> list[list[int]]:
    """For each herdr client of the session: its PID, then its parent's, and so on up."""
    return [ancestry(pid, proc) for pid in _user_pids(proc) if is_client(_argv(pid, proc), session)]


def app_pids(proc: Path = Path("/proc")) -> list[list[int]]:
    """Each herdr-app process, in the same form. It owns its window itself, so its parents do not matter."""
    return [[pid] for pid in _user_pids(proc) if is_app(_argv(pid, proc))]


def is_app(argv: list[str]) -> bool:
    return bool(argv) and argv[0].rpartition("/")[2] == "herdr-app"


def ancestry(pid: int, proc: Path = Path("/proc")) -> list[int]:
    chain: list[int] = []
    while pid > 1 and pid not in chain:
        chain.append(pid)
        pid = parse_ppid(_read(proc / str(pid) / "stat"))
    return chain


def is_client(argv: list[str], session: str = "") -> bool:
    names = [arg.rpartition("/")[2] for arg in argv[:2]]
    if names[:1] == ["herdr"]:
        args = argv[1:]
    elif len(names) == 2 and names[0] in INTERPRETERS and names[1] == "herdr":
        args = argv[2:]
    else:
        return False

    if "--remote" in args or "--machine" in args:
        return False
    attached = ""
    rest = iter(args)
    for arg in rest:
        if arg == "--session":
            attached = next(rest, "")
        elif arg.startswith("--session="):
            attached = arg.removeprefix("--session=")
        elif arg == "session":
            if next(rest, "") != "attach":
                return False
            attached = next(rest, "")
            break
        elif arg in NOT_CLIENT:
            return False
    return (attached or "default") == (session or "default")


def parse_ppid(stat: str) -> int:
    """The parent PID in /proc/PID/stat, 0 if there is none. The process name may itself contain ") "."""
    match = re.match(r".*\) \S (\d+) ", stat, re.DOTALL)
    return int(match[1]) if match else 0


def _user_pids(proc: Path) -> list[int]:
    uid = os.getuid()
    pids = []
    for entry in os.scandir(proc):
        try:
            if entry.name.isdecimal() and entry.stat().st_uid == uid:
                pids.append(int(entry.name))
        except OSError:  # the process is gone
            continue
    return sorted(pids)


def _argv(pid: int, proc: Path) -> list[str]:
    return [arg for arg in _read(proc / str(pid) / "cmdline").split("\0") if arg]


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""
