const STATUSES = ['blocked', 'done', 'working', 'idle', 'unknown'] as const;
export type Status = (typeof STATUSES)[number];

export const ATTENTION: readonly Status[] = ['blocked', 'done'];

export interface Agent {
    agent: string;
    status: Status;
    statusLabel: string;
    title: string;
    paneId: string;
    project: string;
    since: number | null;
}

interface StatusCount {
    status: Status;
    count: number;
}

export interface Summary {
    kind: 'agents' | 'offline' | 'missing' | 'error' | 'waiting' | 'no-service';
    agents: Agent[];
    parts: StatusCount[];
    attention: boolean;
    message: string;
}

/** pane id, name, status, status label, title, project: an agent in the service's StatusChanged signal. */
export type AgentRow = [string, string, string, string, string, string];

function isStatus(value: string): value is Status {
    return STATUSES.some(s => s === value);
}

function toAgent([paneId, agent, status, statusLabel, title, project]: AgentRow): Agent {
    return {
        paneId,
        agent,
        status: isStatus(status) ? status : 'unknown',
        statusLabel,
        title,
        project,
        since: null,
    };
}

export function countByStatus(agents: readonly Agent[]): Record<Status, number> {
    const counts: Record<Status, number> = {blocked: 0, done: 0, working: 0, idle: 0, unknown: 0};
    for (const a of agents) {
        counts[a.status]++;
    }
    return counts;
}

function emptySummary(kind: Summary['kind'], message = ''): Summary {
    return {kind, agents: [], parts: [], attention: false, message};
}

export function summarize(kind: string, message: string, rows: readonly AgentRow[]): Summary {
    if (kind === 'offline' || kind === 'missing') {
        return emptySummary(kind);
    }
    if (kind !== 'agents') {
        return emptySummary('error', message);
    }
    const agents = rows.map(toAgent);
    const counts = countByStatus(agents);
    return {
        kind: 'agents',
        agents,
        parts: STATUSES.filter(s => counts[s] > 0).map(s => ({status: s, count: counts[s]})),
        attention: ATTENTION.some(s => counts[s] > 0),
        message: '',
    };
}

export const WAITING = emptySummary('waiting');
export const NO_SERVICE = emptySummary('no-service');

export type Gettext = (text: string) => string;

const untranslated: Gettext = text => text;

export function statusName(status: Status, _: Gettext = untranslated): string {
    switch (status) {
        case 'blocked':
            return _('blocked');
        case 'done':
            return _('done');
        case 'working':
            return _('working');
        case 'idle':
            return _('idle');
        case 'unknown':
            return _('unknown');
    }
}

export function summaryText(summary: Summary, _: Gettext = untranslated): string {
    switch (summary.kind) {
        case 'agents':
            return summary.parts.length
                ? summary.parts.map(p => `${p.count} ${statusName(p.status, _)}`).join(' · ')
                : _('No agents running');
        case 'offline':
            return _('Herdr is not running');
        case 'missing':
            return _('herdr command not found');
        case 'no-service':
            return _('herdr-pip-service is not installed. See Settings.');
        case 'waiting':
            return _('Checking Herdr…');
        case 'error':
            return summary.message;
    }
}

export function urgentStatus(summary: Summary): Status | null {
    return summary.parts.find(p => ATTENTION.includes(p.status))?.status ?? null;
}

export function newAttention(prev: readonly Agent[] | null, agents: readonly Agent[]): Agent[] {
    if (!prev) {
        return [];
    }
    const before = new Map(prev.map(a => [a.paneId, a.status]));
    return agents.filter(a => ATTENTION.includes(a.status) && before.get(a.paneId) !== a.status);
}

export function attentionText(agent: Pick<Agent, 'agent' | 'title' | 'status'>, _: Gettext = untranslated): string {
    const who = agent.title ? `${agent.agent} · ${agent.title}` : agent.agent;
    return (agent.status === 'blocked' ? _('%s needs you') : _('%s is done')).replace('%s', who);
}

export function badgeWanted(mode: string, summary: Summary): boolean {
    return mode === 'always' || (mode === 'attention' && summary.attention);
}

export function toastAgents(
    prev: readonly Agent[] | null,
    agents: readonly Agent[],
    enabled: {done: boolean; blocked: boolean},
): Agent[] {
    return newAttention(prev, agents).filter(a => (a.status === 'blocked' ? enabled.blocked : enabled.done));
}

/** The nearest process of each ancestry (a PID, its parent, and so on up) that owns a window. */
export function windowOwners(ancestries: readonly (readonly number[])[], windowPids: ReadonlySet<number>): Set<number> {
    return new Set(ancestries.flatMap(pids => pids.find(pid => windowPids.has(pid)) ?? []));
}

export function pickHerdrWindow<T>(windows: readonly T[], title: (window: T) => string | null): T | null {
    return windows.find(w => /herdr/i.test(title(w) ?? '')) ?? windows[0] ?? null;
}

export function alertSound(fresh: readonly Agent[], mode: string): 'blocked' | 'done' | null {
    if (mode === 'never') {
        return null;
    }
    if (fresh.some(a => a.status === 'blocked')) {
        return 'blocked';
    }
    return mode === 'attention' && fresh.some(a => a.status === 'done') ? 'done' : null;
}

export function stampSince(prev: readonly Agent[] | null, agents: readonly Agent[], now: number): Agent[] {
    if (!prev) {
        return agents.map(a => ({...a, since: null}));
    }
    const before = new Map(prev.map(a => [a.paneId, a]));
    return agents.map(a => {
        const old = before.get(a.paneId);
        return {...a, since: old?.status === a.status ? old.since : now};
    });
}

export function menuOrder(agents: readonly Agent[]): Agent[] {
    const rank = (a: Agent): number => STATUSES.indexOf(a.status);
    const since = (a: Agent): number => a.since ?? 0;
    return agents.toSorted((a, b) => rank(a) - rank(b) || since(a) - since(b));
}

export function showProjects(agents: readonly Agent[]): boolean {
    return new Set(agents.map(a => a.project).filter(p => p !== '')).size > 1;
}

export function durationText(ms: number): string {
    const minutes = Math.floor(ms / 60_000);
    if (minutes < 1) {
        return '<1m';
    }
    if (minutes < 60) {
        return `${minutes}m`;
    }
    const hours = Math.floor(minutes / 60);
    return hours < 24 ? `${hours}h` : `${Math.floor(hours / 24)}d`;
}
