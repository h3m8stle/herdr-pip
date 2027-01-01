# herdr-pip

A floating badge for [Herdr](https://herdr.dev) on **GNOME Shell 50 (Wayland)**. It shows agent status over any
window, fullscreen ones included. Click it, pick an agent, and you land in your own Herdr window on that agent. Works with the Herdr desktop app and Herdr TUI.

It has two parts: the GNOME Shell extension (everything you see) and [herdr-pip-service](service/README.md), a Python
app that follows Herdr and reports to the extension over the session D-Bus. The extension starts no processes.

Status: works on GNOME Shell 50 (Fedora 44) with Herdr TUI 0.9.5 and the Herdr app with herdr-core 0.1.23.

## Features

- **Badge**: an "H" circle that stays above fullscreen windows. A ring shows status changes (blue spin: working,
  green fill: done, red pulse: blocked) and a dot shows that an agent is blocked (red) or done (green). Drag it
  anywhere, also to another monitor. It turns grey when herdr is not running, not found or fails.
- **Agent menu**: click the badge or press `Super+Shift+H`. Picking an agent focuses it in Herdr and raises
  the Herdr app, or the terminal window where Herdr TUI runs. Nothing is launched. Agents are listed blocked first,
  then done, working and idle, the longest waiting first, with how long each has been in its status (counted from
  when the extension saw the change) and, when they span several projects, the project (last directory of the
  agent's working directory).
- **Toasts** next to the badge when an agent is done or blocked. Click one to jump to that agent.
- **Live updates** from Herdr's event stream. Polling takes over (every `poll-interval` seconds) whenever the stream
  is not connected.
- **Sound** from the system sound theme when an agent is blocked (optionally also when one is done). Toasts and
  sounds stay quiet while GNOME's Do Not Disturb is on; the badge keeps updating.
- Optional top bar icon. Settings: `gnome-extensions prefs herdr-pip@hungify`.
- D-Bus `OpenMenu` / `Focus` for when a fullscreen app blocks the shortcut: `scripts/call.sh OpenMenu`.

## Install

The service, from PyPI (or `pipx install ./service` from a checkout):

```sh
pipx install herdr-pip-service
herdr-pip-service install      # lets D-Bus start it when the extension asks
```

The extension:

```sh
pnpm install
pnpm run pack
gnome-extensions install --force dist/herdr-pip@hungify.shell-extension.zip
# log out and back in, then:
gnome-extensions enable herdr-pip@hungify
gnome-extensions info herdr-pip@hungify | grep State   # ACTIVE
```

To update, run `pnpm run pack` and `gnome-extensions install --force …` again, then log out and back in. The Shell
keeps the old code until the next login, so `disable`/`enable` is not enough.

Install the zip, not a symlink to `build/` (`scripts/dev-install.sh`). Every build rewrites `build/`, so a running Shell
ends up with old code and a new schema, and shows State: ERROR until you log out.

Uninstall: `gnome-extensions uninstall herdr-pip@hungify`, `herdr-pip-service uninstall` and
`pipx uninstall herdr-pip-service`.

If State is ERROR, see the error with `journalctl --user -b -o cat | grep -A4 herdr-pip@hungify`. If the extension
is not listed at all, check that `shell-version` in `src/metadata.json` matches `gnome-shell --version`.

## Development

TypeScript compiled by `tsc` into GJS modules in `build/`. The code layout is described in [src/README.md](src/README.md).
Node.js 24 or newer is required: the unit tests run `.ts` files directly. The service is in [service/](service/) and
needs [uv](https://docs.astral.sh/uv/).

```sh
pnpm install
sudo dnf install mutter-devkit   # only for `pnpm dev`
```

A running Shell cannot reload extension code, so develop against a throwaway test Shell:

| Command | What it does |
|---|---|
| `pnpm check` | Format, lint, typecheck, unit tests (extension and service), build. Same as CI |
| `pnpm smoke` | End-to-end checks in a headless Shell with a fake herdr (~10 s) |
| `pnpm dev` | Test Shell in a window, with your real `herdr` and a throwaway HOME |
| `pnpm dev:fake` | Same, with `test/fake-herdr.sh` (blocked / done / working agents) and `test/fake-herdr-events.py` (event socket: `touch ~/fake-event`) |
| `pnpm dev:headless` | No window. Drive it with `scripts/call.sh` and `scripts/testkit.sh` |
| `pnpm format` | Format with oxfmt |
| `pnpm run pack` | Build the extension zip into `dist/` |
| `pnpm pot` | Extract translatable strings into `po/herdr-pip.pot` |
| `scripts/check-herdr.sh` | After a herdr update: check its schema and output against what `service/src/herdr_pip_service/herdr.py` reads |

Typical loop:

1. Edit `src/` or `service/`.
2. Run `pnpm check`, then `pnpm smoke`.
3. Run `pnpm dev:fake`. At its prompt, start `ptyxis -s -x herdr &` and `ptyxis -s --fullscreen -T FULLSCREEN &`,
   then click the badge.
4. `exit`, and run it again after the next change.

Test Shell options: `HERDR_PIP_SETTINGS="poll-interval=1"` and `HERDR_PIP_MONITORS="1920x1080 2560x1440"`.

`scripts/fullscreen-probe.sh` logs the badge state in your real session once a second. It needs the test-only testkit
(`scripts/dev-install.sh --with-testkit`). While the testkit is enabled, any process in your session can take
screenshots and inject clicks through it, so remove it when done (`scripts/dev-install.sh` without the flag).

## Known gaps

- Herdr TUI: the service finds the herdr client through `/proc` process ancestry. It is not found when herdr runs inside tmux, screen or
  ssh, in a Flatpak terminal, or under gnome-terminal-server.
- Over a fullscreen window the badge sits one top-bar height below the screen edge. It does not cover a fullscreen
  window on another monitor.

## Roadmap

M0 hypothesis test, M1 usable on GNOME, then M2 packaging (RPM/COPR, extensions.gnome.org), M3 Windows, M4 macOS,
M5 other Linux compositors. Only M0 and M1 are in scope now.

## License

MIT, see [LICENSE](LICENSE).
