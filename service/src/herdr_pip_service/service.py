"""The D-Bus side: what the GNOME Shell extension can call and listen to."""

import asyncio
import logging
from typing import Annotated

from dbus_fast import BusType, DBusError, Message, MessageType, RequestNameReply
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import DBusSignature, DBusStr, DBusUInt32
from dbus_fast.service import ServiceInterface, dbus_method, dbus_signal

from . import herdr_app, processes
from .common import HerdrError, HerdrNotFoundError, Status, is_pane_id
from .herdr import Tui
from .herdr_app import App
from .watcher import Watchers

NAME = "io.github.hungify.HerdrPipService"
PATH = "/io/github/hungify/HerdrPipService"
IDLE_EXIT_S = 30

log = logging.getLogger(__name__)

StatusArgs = tuple[str, bool, str, str, list[list[str]]]


class HerdrPipService(ServiceInterface):
    def __init__(self, bus: MessageBus) -> None:
        super().__init__(NAME)
        self._bus = bus
        self._caller: str | None = None
        self._watching: str | None = None
        self._watcher: Watchers | None = None
        self._exit: asyncio.TimerHandle | None = None
        bus.add_message_handler(self._on_message)
        self._exit_when_idle()

    def _on_message(self, message: Message) -> None:
        """Runs before each method: notes who calls, and stops when the watching client leaves the bus."""
        if message.message_type is MessageType.METHOD_CALL:
            self._caller = message.sender
            if self._watcher is None:
                self._exit_when_idle()
        elif message.message_type is MessageType.SIGNAL and message.member == "NameOwnerChanged":
            name, _old_owner, new_owner = message.body
            if name == self._watching and not new_owner:
                self._stop()

    def _stop(self) -> None:
        if self._watcher:
            self._watcher.stop()
        self._watcher = None
        self._watching = None
        self._exit_when_idle()

    def _exit_when_idle(self) -> None:
        self._keep_running()
        self._exit = asyncio.get_running_loop().call_later(IDLE_EXIT_S, self._bus.disconnect)

    def _keep_running(self) -> None:
        if self._exit:
            self._exit.cancel()
            self._exit = None

    @dbus_method()
    def Watch(self, session: DBusStr, poll_seconds: DBusUInt32) -> None:
        self._stop()
        self._keep_running()
        self._watching = self._caller
        self._watcher = Watchers(
            [Tui(session), App()],
            poll_seconds,
            lambda live, status: self.StatusChanged(session, live, status),
            self._bus.disconnect,  # the extension starts the service again
        )

    @dbus_method()
    def Stop(self) -> None:
        self._stop()

    @dbus_method()
    async def Focus(self, session: DBusStr, pane_id: DBusStr) -> None:
        if not is_pane_id(pane_id):
            raise DBusError("org.freedesktop.DBus.Error.InvalidArgs", f"not a pane id: {pane_id}")
        try:
            await (App() if _is_app(pane_id) else Tui(session)).focus_agent(pane_id)
        except HerdrNotFoundError as e:
            raise DBusError(f"{NAME}.Error.HerdrNotFound", str(e)) from e
        except HerdrError as e:
            raise DBusError(f"{NAME}.Error.Failed", str(e)) from e

    @dbus_method()
    async def GetClientPids(
        self, session: DBusStr, pane_id: DBusStr
    ) -> Annotated[list[list[int]], DBusSignature("aau")]:
        if _is_app(pane_id):
            return await asyncio.to_thread(processes.app_pids)
        return await asyncio.to_thread(processes.client_ancestries, session)

    @dbus_signal()
    def StatusChanged(
        self, session: str, live: bool, status: Status
    ) -> Annotated[StatusArgs, DBusSignature("sbssa(ssssss)")]:
        return session, live, status.kind, status.message, [list(agent) for agent in status.agents]


def _is_app(pane_id: str) -> bool:
    return pane_id.startswith(herdr_app.PREFIX)


async def serve() -> None:
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    bus.export(PATH, HerdrPipService(bus))
    await bus.call(
        Message(
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member="AddMatch",
            signature="s",
            body=["type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged'"],
        )
    )
    if await bus.request_name(NAME) is not RequestNameReply.PRIMARY_OWNER:
        raise SystemExit(f"{NAME} is already running")
    log.info("ready")
    try:
        await bus.wait_for_disconnect()  # type: ignore[no-untyped-call]
    except (EOFError, OSError):
        log.info("the session bus is gone")
