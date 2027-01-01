# herdr-pip-service

The companion app of the [Herdr PiP](https://github.com/h3m8stle/herdr-pip) GNOME Shell extension. It does everything
that involves [Herdr](https://herdr.dev) and reports to the extension over the session D-Bus. The extension itself
starts no processes.

## Install

```sh
pipx install herdr-pip-service      # or: uv tool install herdr-pip-service
herdr-pip-service install
```

`install` writes one file, `~/.local/share/dbus-1/services/io.github.hungify.HerdrPipService.service`, so that D-Bus
starts the service when the extension asks for it. The service exits 30 seconds after the last use.

After an upgrade, run `herdr-pip-service install` again: it stops the running service, and the extension starts the new one.

To remove it: `herdr-pip-service uninstall`, then `pipx uninstall herdr-pip-service`.

## What it does

It follows both kinds of Herdr and reports the agents of whichever runs. Programs are looked up in `PATH`, then
`~/.local/bin`.

**Herdr desktop app.** It reads the agents and their changes from herdr-core's
[socket](https://github.com/herdrdev/herdr-core/blob/master/schema/README.md), and never starts herdr-core. An agent
counts as done until you have looked at it, [as in the app](https://github.com/herdrdev/herdr-app/blob/master/docs/labels.md).

| Command | When |
|---|---|
| `herdr-app do agent.focus --terminal ADDRESS` | When you pick an agent of the app |

**Herdr TUI.** `--session=NAME` is added when the extension has a session set.

| Command | When |
|---|---|
| `herdr agent list` | To read the agents: on every Herdr event, and on a timer |
| `herdr agent focus PANE` | When you pick an agent of the TUI |
| `herdr status server` | To find Herdr's socket, which the service then connects to for events |

It also reads `/proc/PID/cmdline` and `/proc/PID/stat` of your own processes to find Herdr, so that the extension can
raise its window.

## D-Bus interface

Name and interface `io.github.hungify.HerdrPipService`, path `/io/github/hungify/HerdrPipService`.

| Member | |
|---|---|
| `Watch(s session, u poll_seconds)` | Start reporting. Replaces the previous watch; ends when the caller leaves the bus |
| `Stop()` | Stop reporting |
| `Focus(s session, s pane_id)` | Focus an agent in Herdr |
| `GetClientPids(s session, s pane_id) → aau` | For each Herdr client that can show this agent: its PID, then for the TUI its parent, and so on up |
| signal `StatusChanged(s session, b live, s kind, s message, a(ssssss) agents)` | `kind` is `agents`, `offline`, `missing` or `error`. An agent is pane id (`app:` and the terminal's address for the desktop app), name, status, status label, title, project. `live` tells whether the event stream is connected |
