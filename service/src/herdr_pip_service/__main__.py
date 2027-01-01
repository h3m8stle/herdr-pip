"""Command line: install or remove the D-Bus activation file, or run the service."""

import argparse
import asyncio
import logging
import os
import shlex
import sys
from pathlib import Path

from dbus_fast import BusType, Message
from dbus_fast.aio import MessageBus

from .service import NAME, serve


def service_file() -> Path:
    data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(data) / "dbus-1/services" / f"{NAME}.service"


def service_file_text(python: str) -> str:
    return f"[D-BUS Service]\nName={NAME}\nExec={shlex.quote(python)} -m herdr_pip_service run\n"


def install() -> None:
    path = service_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(service_file_text(sys.executable))
    asyncio.run(_reload_bus())
    print(f"wrote {path}\nThe Herdr PiP extension connects within 30 seconds.")


def uninstall() -> None:
    path = service_file()
    path.unlink(missing_ok=True)
    asyncio.run(_reload_bus())
    print(f"removed {path}")


async def _reload_bus() -> None:
    """Make the running bus notice the file. Without a bus, the next one reads it anyway."""
    try:
        bus = await MessageBus(bus_type=BusType.SESSION).connect()
    except Exception as e:
        print(f"no session bus to reload ({e}); log out and back in to apply", file=sys.stderr)
        return
    await bus.call(
        Message(
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member="ReloadConfig",
        )
    )
    bus.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(prog="herdr-pip-service", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("install", help="let D-Bus start the service for the extension")
    commands.add_parser("uninstall", help="undo install")
    commands.add_parser("run", help="run the service (D-Bus does this)")
    command = parser.parse_args().command
    if command == "install":
        install()
    elif command == "uninstall":
        uninstall()
    else:
        logging.basicConfig(level=logging.INFO, format="herdr-pip-service: %(message)s")
        asyncio.run(serve())


if __name__ == "__main__":
    main()
