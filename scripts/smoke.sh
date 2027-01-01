#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

if [ -z "${HERDR_PIP_INNER:-}" ]; then
    exec env HERDR_PIP_FAKE_HERDR=1 HERDR_PIP_SETTINGS="poll-interval=1" \
        "$REPO_ROOT/scripts/run-headless.sh" "$REPO_ROOT/scripts/smoke.sh"
fi

schemas="$REPO_ROOT/build/$UUID/schemas"
fixture="$REPO_ROOT/test/fixtures/agent-list.synthetic-blocked.json"
passed=0

ok() {
    echo "ok    $1"
    passed=$((passed + 1))
}

fail() {
    echo "FAIL  $1"
    [ -n "${2:-}" ] && echo "      last state: $2"
    grep -E 'JS ERROR|JS WARNING|Gjs-CRITICAL' "$HOME/shell.log" | head -20 || true
    exit 1
}

setting() {
    gsettings --schemadir "$schemas" set "$SCHEMA" "$1" "$2"
}

call() {
    gdbus call --session --dest "$DBUS_DEST" --object-path "$DBUS_PATH" --method "$DBUS_IFACE.$1" "${@:2}" >/dev/null
}

testkit() {
    gdbus call --session --dest "$DBUS_DEST" --object-path "$TESTKIT_PATH" --method "$TESTKIT_IFACE.$1" "${@:2}"
}

extension() {
    gdbus call --session --dest "$DBUS_DEST" --object-path /org/gnome/Shell \
        --method "org.gnome.Shell.Extensions.$1Extension" "$UUID" >/dev/null
}

state() {
    local raw
    raw="$(testkit DebugState 2>/dev/null)" || return 1
    raw="${raw#\(\'}"
    printf '%s' "${raw%\',\)}"
}

wait_for() {
    local deadline=$((SECONDS + ${3:-10})) json=''
    while [ "$SECONDS" -lt "$deadline" ]; do
        json="$(state || true)"
        if [ -n "$json" ] && jq -e "$2" >/dev/null 2>&1 <<<"$json"; then
            ok "$1"
            return
        fi
        sleep 0.2
    done
    fail "$1" "$json"
}

wait_file() {
    local deadline=$((SECONDS + 10))
    while [ "$SECONDS" -lt "$deadline" ]; do
        if grep -qx "$3" "$2" 2>/dev/null; then
            ok "$1"
            return
        fi
        sleep 0.2
    done
    fail "$1" "$(cat "$2" 2>/dev/null)"
}

badge_center() {
    state | jq -r '.badgeRect | "\(.[0] + .[2] / 2) \(.[1] + .[2] / 2)"'
}

wait_for "badge shows the fixture counts" \
    '.status.kind == "agents" and .badgeVisible and
     ([.status.parts[] | "\(.count) \(.status)"] | join(", ")) == "1 blocked, 1 done, 1 working"'
wait_for "top bar icon is shown" '.indicator'

call OpenMenu
wait_for "OpenMenu opens the menu" '.menuOpen'
call OpenMenu
wait_for "OpenMenu again closes it" '.menuOpen | not'

read -r x y <<<"$(badge_center)"
testkit Click "$x" "$y" >/dev/null
wait_for "a real click on the badge opens the menu" '.menuOpen'
testkit Click "$x" "$y" >/dev/null
sleep 0.5
wait_for "a second click closes it and leaves the badge in place" '(.menuOpen | not) and .badgePosition == [-1, -1]'

call Focus wA:p1
wait_file "Focus runs herdr agent focus" "$HOME/fake-focus.log" 'wA:p1'

read -r x y <<<"$(badge_center)"
testkit Click "$x" "$y" >/dev/null
wait_for "clicking the badge opens the menu again" '.menuOpen'
read -r ix iy <<<"$(state | jq -r '.menuItems[1] | "\(.[0]) \(.[1])"')"
testkit Click "$ix" "$iy" >/dev/null
wait_file "picking an agent in the menu focuses it" "$HOME/fake-focus.log" 'w7:pB'
wait_for "and closes the menu without leaving a grab behind" '(.menuOpen | not) and (.stageGrab | not)'
testkit Click 600 600 >/dev/null
sleep 0.5
wait_for "a click elsewhere afterwards does not reopen the menu" '.menuOpen | not'

read -r x y <<<"$(badge_center)"
testkit Drag "$x" "$y" 900 500 >/dev/null
wait_for "dragging moves the badge and saves the position" \
    '.badgePosition[0] >= 0 and .badgePosition[0] < 0.6 and .menuOpen == false'
setting badge-position '(-1.0, -1.0)'
setting badge-monitor "''"
wait_for "resetting the position puts it back in the corner" '.badgePosition == [-1, -1]'

call OpenMenu
wait_for "menu open before dragging" '.menuOpen'
read -r x y <<<"$(badge_center)"
testkit Drag "$x" "$y" 900 500 >/dev/null
wait_for "dragging with the menu open closes it and moves the badge" \
    '.badgePosition[0] >= 0 and .badgePosition[0] < 0.6 and .menuOpen == false'
setting badge-position '(-1.0, -1.0)'
setting badge-monitor "''"
wait_for "position reset again" '.badgePosition == [-1, -1]'

wait_for "the event stream is live" '.live'
if grep -qF '"pane_id":"wB:p1"' "$HOME/fake-subscribe.log"; then
    ok "it subscribes to each agent's status"
else
    fail "it subscribes to each agent's status" "$(cat "$HOME/fake-subscribe.log")"
fi

jq '(.result.agents[] | select(.agent_status == "working")).agent_status = "done"' "$fixture" \
    >"$HOME/fake-agent-list.json"
touch "$HOME/fake-event"
wait_for "an agent that becomes done shows a toast" '(.toast // "") | test("is done")' 5
jq '(.result.agents[] | select(.pane_id == "wB:p1")).agent_status = "blocked"' "$fixture" \
    >"$HOME/fake-agent-list.json"
touch "$HOME/fake-event"
wait_for "an event refreshes at once, without waiting for the slowed-down poll" '(.toast // "") | test("needs you")' 5

wait_for "the toast goes away" '.toast == null' 12
gsettings set org.gnome.desktop.notifications show-banners false
jq '.result.agents[].agent_status = "done"' "$fixture" >"$HOME/fake-agent-list.json"
touch "$HOME/fake-event"
wait_for "during Do Not Disturb the badge still updates" '[.status.parts[] | "\(.count) \(.status)"] == ["3 done"]' 5
sleep 1
if [ "$(state | jq '.toast')" = null ]; then ok "but shows no toast"; else fail "but shows no toast" "$(state)"; fi
gsettings set org.gnome.desktop.notifications show-banners true

setting show-indicator false
wait_for "the top bar icon can be turned off" '.indicator | not'
setting show-indicator true
wait_for "and on again" '.indicator'

herdr_link="$(readlink "$HOME/.local/bin/herdr")"
rm "$HOME/.local/bin/herdr"
kill "$(cat "$HOME/fake-events.pid")"
wait_for "a closed event stream falls back to polling" '.live | not'
wait_for "without herdr the status is missing and the badge is grey" '.status.kind == "missing" and .badgeInactive'
ln -s "$herdr_link" "$HOME/.local/bin/herdr"
python3 -I "$REPO_ROOT/test/fake-herdr-events.py" "$HOME/fake-herdr.sock" &
wait_for "with herdr back the agents return in color" '.status.kind == "agents" and (.badgeInactive | not)'
wait_for "and the event stream reconnects" '.live'

service_pid() {
    gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
        --method org.freedesktop.DBus.GetConnectionUnixProcessID "$SERVICE_NAME" | tr -dc '0-9 ' | awk '{print $NF}'
}

reload_bus() {
    gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
        --method org.freedesktop.DBus.ReloadConfig >/dev/null
}

service_file="$HOME/.local/share/dbus-1/services/$SERVICE_NAME.service"
old_pid="$(service_pid)"
kill "$old_pid"
wait_for "a service that dies is started again" '.status.kind == "agents" and .live'
if [ "$(service_pid)" != "$old_pid" ]; then ok "as a new process"; else fail "as a new process"; fi

mv "$service_file" "$HOME/service-file"
reload_bus
kill "$(service_pid)"
wait_for "without the service the badge is grey and says so" '.status.kind == "no-service" and .badgeInactive'
mv "$HOME/service-file" "$service_file"
reload_bus
wait_for "installing it is enough to bring the agents back" '.status.kind == "agents"' 35

cat >"$HOME/fake-terminals.json" <<'JSON'
[{"address": "t7", "state": "live", "cwd": "/srv/web", "title": "App task", "turn": 1,
  "labels": {"herdr.seen": "1"}, "status": {"state": "working", "app": "pi"}}]
JSON
# shellcheck disable=SC2016
printf '#!/bin/sh\necho "$*" >>"$HOME/fake-app.log"\n' >"$HOME/.local/bin/herdr-app"
chmod +x "$HOME/.local/bin/herdr-app"
python3 -I "$REPO_ROOT/test/fake-herdr-core.py" "$HC_SOCKET" &
core=$!
wait_for "agents of the Herdr app join those of the terminal app" \
    '[.status.parts[] | "\(.count) \(.status)"] == ["3 done", "1 working"] and .live' 15
call Focus app:t7
wait_file "focusing one runs herdr-app" "$HOME/fake-app.log" 'do agent.focus --terminal t7'
jq '.[0].turn = 2 | .[0].status.state = "idle"' "$HOME/fake-terminals.json" >"$HOME/terminals.new"
mv "$HOME/terminals.new" "$HOME/fake-terminals.json"
touch "$HOME/fake-core-event"
wait_for "one that finishes unseen is done and shows a toast" '(.toast // "") == "pi · App task is done"' 5
herdr_link="$(readlink "$HOME/.local/bin/herdr")"
rm "$HOME/.local/bin/herdr"
touch "$HOME/fake-event"
wait_for "the Herdr app works without the terminal app" \
    '[.status.parts[] | "\(.count) \(.status)"] == ["1 done"] and .live and (.badgeInactive | not)'
ln -s "$herdr_link" "$HOME/.local/bin/herdr"
kill "$core"
rm "$HOME/.local/bin/herdr-app"
wait_for "and the terminal app without the Herdr app" '[.status.parts[] | "\(.count) \(.status)"] == ["3 done"]' 15

for _ in 1 2 3 4 5; do
    extension Disable
    extension Enable
done
wait_for "five disable/enable cycles leave a working badge" '.status.kind == "agents" and .badgeVisible'

old_pid="$(service_pid)"
"$REPO_ROOT/service/.venv/bin/herdr-pip-service" install >/dev/null
wait_for "herdr-pip-service install restarts a running service" '.status.kind == "agents" and .live' 15
if [ "$(service_pid)" != "$old_pid" ]; then ok "as a new process"; else fail "as a new process"; fi

exported() {
    gdbus introspect --session --dest "$DBUS_DEST" --object-path "$DBUS_PATH" 2>/dev/null | grep -qF "interface $DBUS_IFACE "
}

extension Disable
deadline=$((SECONDS + 10))
while state >/dev/null || exported; do
    [ "$SECONDS" -lt "$deadline" ] || fail "disable removes the badge state and the D-Bus interface" "$(state)"
    sleep 0.2
done
ok "disable removes the badge state and the D-Bus interface"

service_is_quiet() {
    sleep 1
    : >"$HOME/fake-list.log"
    touch "$HOME/fake-event"
    sleep 2
    if [ -s "$HOME/fake-list.log" ]; then fail "$1"; else ok "$1"; fi
}

service_is_quiet "and the service stops asking herdr"
kill "$(service_pid)"
cp "$service_file" "$HOME/service-file"
sed -i "s|^Exec=\(.*\)|Exec=/bin/sh -c 'sleep 1; exec \1'|" "$service_file"
reload_bus
extension Enable
sleep 0.4
extension Disable
sleep 2
service_is_quiet "also when it was disabled while the service was starting"
mv "$HOME/service-file" "$service_file"
reload_bus
extension Enable
wait_for "enable brings it back" '.status.kind == "agents" and .badgeVisible'

if grep -qE 'JS ERROR|JS WARNING|Gjs-CRITICAL|Unhandled promise rejection' "$HOME/shell.log"; then
    fail "no errors or warnings in the Shell log"
fi
ok "no errors or warnings in the Shell log"

echo "smoke: $passed checks passed"
