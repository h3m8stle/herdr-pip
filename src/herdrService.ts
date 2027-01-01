import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {NO_SERVICE, summarize} from './herdr.ts';
import type {AgentRow, Summary} from './herdr.ts';

const BUS_NAME = 'io.github.hungify.HerdrPipService';
const OBJECT_PATH = '/io/github/hungify/HerdrPipService';
const INTERFACE_XML = `
<node>
  <interface name="io.github.hungify.HerdrPipService">
    <method name="Watch">
      <arg type="s" direction="in" name="session"/>
      <arg type="u" direction="in" name="poll_seconds"/>
    </method>
    <method name="Stop"/>
    <method name="Focus">
      <arg type="s" direction="in" name="session"/>
      <arg type="s" direction="in" name="pane_id"/>
    </method>
    <method name="GetClientPids">
      <arg type="s" direction="in" name="session"/>
      <arg type="s" direction="in" name="pane_id"/>
      <arg type="aau" direction="out" name="ancestries"/>
    </method>
    <signal name="StatusChanged">
      <arg type="s" name="session"/>
      <arg type="b" name="live"/>
      <arg type="s" name="kind"/>
      <arg type="s" name="message"/>
      <arg type="a(ssssss)" name="agents"/>
    </signal>
  </interface>
</node>`;

const RETRY_MIN_S = 2;
const RETRY_MAX_S = 30;
const STABLE_US = 60_000_000;

type StatusChanged = [session: string, live: boolean, kind: string, message: string, agents: AgentRow[]];

interface ServiceMethods {
    WatchAsync(session: string, pollSeconds: number, cancellable: Gio.Cancellable): Promise<void>;
    StopAsync(flags: Gio.DBusCallFlags): Promise<void>;
    FocusAsync(session: string, paneId: string, cancellable: Gio.Cancellable): Promise<void>;
    GetClientPidsAsync(session: string, paneId: string, cancellable: Gio.Cancellable): Promise<[number[][]]>;
    connectSignal(
        name: 'StatusChanged',
        callback: (proxy: Gio.DBusProxy, sender: string, args: StatusChanged) => void,
    ): number;
    disconnectSignal(id: number): void;
}

type ServiceProxy = Gio.DBusProxy & ServiceMethods;
const ServiceProxy = Gio.DBusProxy.makeProxyWrapper(INTERFACE_XML) as unknown as new (
    bus: Gio.DBusConnection,
    name: string,
    path: string,
    onReady: (proxy: ServiceProxy | null, error: unknown) => void,
    cancellable: Gio.Cancellable,
    flags: Gio.DBusProxyFlags,
) => ServiceProxy;

/** Whether the D-Bus error means that herdr-pip-service is not installed. */
export function isNotInstalled(e: unknown): boolean {
    return e instanceof GLib.Error && e.matches(Gio.DBusError, Gio.DBusError.SERVICE_UNKNOWN);
}

export function errorText(e: unknown): string {
    if (e instanceof GLib.Error) {
        Gio.DBusError.strip_remote_error(e);
    }
    return e instanceof Error ? e.message : String(e);
}

/** herdr-pip-service, the separate app that talks to herdr. D-Bus starts it on the first call. */
export class HerdrService {
    private readonly _onSummary: (summary: Summary) => void;
    private readonly _cancellable = new Gio.Cancellable();
    private _proxy: ServiceProxy | null = null;
    private _signalId = 0;
    private _ownerId = 0;
    private _retryId = 0;
    private _retryS = RETRY_MIN_S;
    private _watchedAt = 0;
    private _watchesPending = 0;
    private _session = '';
    private _pollSeconds = 0;
    private _live = false;

    constructor(onSummary: (summary: Summary) => void) {
        this._onSummary = onSummary;
        const proxy = new ServiceProxy(
            Gio.DBus.session,
            BUS_NAME,
            OBJECT_PATH,
            (ready, error) => {
                if (this._cancellable.is_cancelled()) {
                    return;
                }
                if (!ready) {
                    this._onSummary(summarize('error', errorText(error), []));
                    return;
                }
                this._connect(proxy);
            },
            this._cancellable,
            Gio.DBusProxyFlags.DO_NOT_AUTO_START_AT_CONSTRUCTION | Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES,
        );
    }

    /** Whether the service follows herdr's event stream, instead of polling. */
    get live(): boolean {
        return this._live;
    }

    destroy(): void {
        this._cancellable.cancel();
        this._cancelRetry();
        if (this._proxy) {
            this._proxy.disconnectSignal(this._signalId);
            this._proxy.disconnect(this._ownerId);
            // A Watch still waiting for the service to start will reach it, so Stop has to queue behind it.
            const flags = this._watchesPending ? Gio.DBusCallFlags.NONE : Gio.DBusCallFlags.NO_AUTO_START;
            this._proxy.StopAsync(flags).catch(() => undefined);
            this._proxy = null;
        }
    }

    watch(session: string, pollSeconds: number): void {
        this._session = session;
        this._pollSeconds = pollSeconds;
        this._watch();
    }

    async focus(paneId: string): Promise<void> {
        if (!this._proxy) {
            throw new Error('not connected to herdr-pip-service yet');
        }
        await this._proxy.FocusAsync(this._session, paneId, this._cancellable);
    }

    async clientAncestries(paneId: string): Promise<number[][]> {
        const [ancestries] = (await this._proxy?.GetClientPidsAsync(this._session, paneId, this._cancellable)) ?? [[]];
        return ancestries;
    }

    private _connect(proxy: ServiceProxy): void {
        this._proxy = proxy;
        this._signalId = proxy.connectSignal(
            'StatusChanged',
            (_proxy, _sender, [session, live, kind, message, agents]) => {
                if (session === this._session) {
                    this._live = live;
                    this._onSummary(summarize(kind, message, agents));
                }
            },
        );
        this._ownerId = proxy.connect('notify::g-name-owner', () => {
            if (proxy.g_name_owner === null) {
                this._live = false;
                this._retry();
            }
        });
        this._watch();
    }

    private _watch(): void {
        this._cancelRetry();
        const proxy = this._proxy;
        if (!proxy) {
            return;
        }
        const isRunning = () => proxy.g_name_owner !== null;
        const wasRunning = isRunning();
        this._watchedAt = GLib.get_monotonic_time();
        this._watchesPending++;
        proxy
            .WatchAsync(this._session, this._pollSeconds, this._cancellable)
            .catch((e: unknown) => {
                if (this._cancellable.is_cancelled()) {
                    return;
                }
                // A service that exits during the call is only restarted, without an error.
                if (!wasRunning || isRunning()) {
                    this._onSummary(isNotInstalled(e) ? NO_SERVICE : summarize('error', errorText(e), []));
                }
                this._retry();
            })
            .finally(() => {
                this._watchesPending--;
            });
    }

    /** Watches again, waiting longer each time unless the last attempt held for a while. */
    private _retry(): void {
        this._cancelRetry();
        if (GLib.get_monotonic_time() - this._watchedAt > STABLE_US) {
            this._retryS = RETRY_MIN_S;
        }
        this._retryId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, this._retryS, () => {
            this._retryId = 0;
            this._retryS = Math.min(this._retryS * 2, RETRY_MAX_S);
            this._watch();
            return GLib.SOURCE_REMOVE;
        });
    }

    private _cancelRetry(): void {
        if (this._retryId) {
            GLib.source_remove(this._retryId);
            this._retryId = 0;
        }
    }
}
