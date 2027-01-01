import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import {Extension, gettext as _} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {alertSound, badgeWanted, newAttention, stampSince, toastAgents} from './herdr.ts';
import {ringEvents} from './ring.ts';
import type {Agent, Summary} from './herdr.ts';
import {APPEARANCE_KEYS} from './appearance.ts';
import type {Appearance} from './appearance.ts';
import {OverlayBadge} from './badge.ts';
import {HerdrService, errorText, isNotInstalled} from './herdrService.ts';
import {findHerdrWindow} from './herdrWindow.ts';
import {StatusIndicator} from './indicator.ts';
import type {OnFocus} from './menu.ts';
import type {Position} from './placement.ts';

const KEY_HOTKEY = 'menu-hotkey';
const SOUNDS = {blocked: 'dialog-warning', done: 'complete'} as const;
const DBUS_PATH = '/io/github/hungify/HerdrPip';
const DBUS_XML = `
<node>
  <interface name="io.github.hungify.HerdrPip">
    <method name="OpenMenu"/>
    <method name="Focus"><arg type="s" direction="in" name="pane_id"/></method>
  </interface>
</node>`;

class HerdrPip {
    private readonly _ext: Extension;
    private _settingsRef: Gio.Settings | null;
    private readonly _settingsIds: number[];
    private _dbus: Gio.DBusExportedObject | null;
    private readonly _service: HerdrService;
    private _notifications: Gio.Settings | null = new Gio.Settings({schema_id: 'org.gnome.desktop.notifications'});
    private readonly _badge: OverlayBadge;
    private _destroyed = false;
    private _indicator: StatusIndicator | null = null;
    private _summary: Summary | null = null;

    private get _settings(): Gio.Settings {
        if (!this._settingsRef) {
            throw new Error('herdr-pip: settings used after destroy');
        }
        return this._settingsRef;
    }

    constructor(ext: Extension) {
        this._ext = ext;
        this._settingsRef = ext.getSettings();

        this._badge = new OverlayBadge({
            onFocus: this._onFocus,
            position: this._badgePosition(),
            monitor: this._settings.get_string('badge-monitor'),
            onMoved: ([x, y], monitor) => {
                this._settings.set_value('badge-position', new GLib.Variant('(dd)', [x, y]));
                this._settings.set_string('badge-monitor', monitor);
            },
            appearance: this._appearance(),
        });

        Main.wm.addKeybinding(
            KEY_HOTKEY,
            this._settings,
            Meta.KeyBindingFlags.NONE,
            Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW,
            () => {
                this._badge.toggleMenu(true);
            },
        );

        this._dbus = Gio.DBusExportedObject.wrapJSObject(DBUS_XML, this);
        this._dbus.export(Gio.DBus.session, DBUS_PATH);

        this._service = new HerdrService(summary => {
            this._onSummary(summary);
        });
        this._watch();
        this._syncIndicator();

        this._settingsIds = [
            this._settings.connect('changed::poll-interval', () => {
                this._watch();
            }),
            this._settings.connect('changed::session', () => {
                this._summary = null;
                this._badge.clearRing();
                this._watch();
            }),
            this._settings.connect('changed::show-indicator', () => {
                this._syncIndicator();
            }),
            this._settings.connect('changed::overlay-badge', () => {
                this._syncStatus();
            }),
            ...['badge-position', 'badge-monitor'].map(key =>
                this._settings.connect(`changed::${key}`, () => {
                    this._badge.setPosition(this._badgePosition(), this._settings.get_string('badge-monitor'));
                }),
            ),
            ...APPEARANCE_KEYS.map(key =>
                this._settings.connect(`changed::${key}`, () => {
                    this._badge.setAppearance(this._appearance());
                }),
            ),
        ];
    }

    destroy(): void {
        Main.wm.removeKeybinding(KEY_HOTKEY);
        for (const id of this._settingsIds) {
            this._settings.disconnect(id);
        }
        this._destroyed = true;
        this._service.destroy();
        this._notifications = null;
        this._badge.destroy();
        this._indicator?.destroy();
        this._indicator = null;
        this._dbus?.unexport();
        this._dbus = null;
        this._settingsRef = null;
    }

    OpenMenu(): void {
        this._badge.toggleMenu(true);
    }

    Focus(paneId: string): void {
        this._focusAgent(paneId);
    }

    private _onSummary(polled: Summary): void {
        const prev = this._summary?.kind === 'agents' ? this._summary.agents : null;
        const summary =
            polled.kind === 'agents' ? {...polled, agents: stampSince(prev, polled.agents, Date.now())} : polled;
        const changed = JSON.stringify(summary) !== JSON.stringify(this._summary);
        this._summary = summary;
        if (summary.kind === 'agents' && !this._quiet()) {
            this._alert(prev, summary.agents);
        }
        if (changed) {
            this._syncStatus();
        }
        if (summary.kind === 'agents') {
            this._badge.queueRing(ringEvents(prev, summary.agents));
        }
    }

    private _alert(prev: readonly Agent[] | null, agents: readonly Agent[]): void {
        if (this._settings.get_boolean('toast')) {
            const enabled = {
                done: this._settings.get_boolean('toast-done'),
                blocked: this._settings.get_boolean('toast-blocked'),
            };
            this._badge.toast(toastAgents(prev, agents, enabled), this._settings.get_uint('toast-seconds'));
        }
        const sound = alertSound(newAttention(prev, agents), this._settings.get_string('sound'));
        if (sound) {
            global.display.get_sound_player().play_from_theme(SOUNDS[sound], 'Herdr PiP', null);
        }
    }

    private _quiet(): boolean {
        return this._settings.get_boolean('quiet-in-dnd') && this._notifications?.get_boolean('show-banners') === false;
    }

    private readonly _onFocus: OnFocus = agent => {
        this._focusAgent(agent.paneId);
    };

    private _focusAgent(paneId: string): void {
        this._raiseHerdr(paneId).catch((e: unknown) => {
            if (!this._destroyed) {
                Main.notify(
                    'Herdr PiP',
                    isNotInstalled(e) ? _('herdr-pip-service is not installed. See Settings.') : errorText(e),
                );
            }
        });
    }

    private async _raiseHerdr(paneId: string): Promise<void> {
        await this._service.focus(paneId);
        const ancestries = await this._service.clientAncestries();
        if (this._destroyed) {
            return;
        }
        const win = findHerdrWindow(ancestries);
        if (!win) {
            Main.notify('Herdr PiP', _('Herdr is not open in a terminal window. Run herdr in a terminal first.'));
            return;
        }
        Main.activateWindow(win, global.display.get_current_time_roundtrip());
    }

    private _appearance(): Appearance {
        return {
            size: this._settings.get_uint('badge-size'),
            color: this._settings.get_string('badge-color'),
            opacity: this._settings.get_uint('badge-opacity'),
            dot: this._settings.get_boolean('badge-dot'),
            ring: this._settings.get_boolean('badge-ring'),
        };
    }

    private _badgePosition(): Position {
        const [x, y] = this._settings.get_value('badge-position').deepUnpack<[number, number]>();
        return [x, y];
    }

    private _watch(): void {
        this._service.watch(this._settings.get_string('session'), this._settings.get_uint('poll-interval'));
    }

    private _syncIndicator(): void {
        const wanted = this._settings.get_boolean('show-indicator');
        if (wanted && !this._indicator) {
            this._indicator = new StatusIndicator({
                icon: new Gio.FileIcon({
                    file: this._ext.dir.resolve_relative_path('icons/herdr-pip-symbolic.svg'),
                }),
                onFocus: this._onFocus,
                onPreferences: () => {
                    this._ext.openPreferences();
                },
            });
            Main.panel.addToStatusArea(this._ext.uuid, this._indicator.button);
        } else if (!wanted && this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
        this._syncStatus();
    }

    private _syncStatus(): void {
        const summary = this._summary;
        if (!summary) {
            return;
        }
        this._indicator?.update(summary);
        this._badge.update(summary, badgeWanted(this._settings.get_string('overlay-badge'), summary));
    }
}

export default class HerdrPipExtension extends Extension {
    private _pip: HerdrPip | null = null;

    override enable(): void {
        this._pip = new HerdrPip(this);
    }

    override disable(): void {
        this._pip?.destroy();
        this._pip = null;
    }
}
