import test from 'node:test';
import assert from 'node:assert/strict';
import {
    NO_SERVICE,
    WAITING,
    alertSound,
    attentionText,
    badgeWanted,
    durationText,
    menuOrder,
    newAttention,
    pickHerdrWindow,
    showProjects,
    stampSince,
    summarize,
    summaryText,
    toastAgents,
    urgentStatus,
    windowOwners,
} from '../src/herdr.ts';
import type {Agent, AgentRow, Status} from '../src/herdr.ts';

const row = (paneId: string, status: string): AgentRow => [paneId, 'claude', status, '', 'T', 'api'];
const agentsSummary = (...statuses: string[]) =>
    summarize(
        'agents',
        '',
        statuses.map((status, i) => row(`p${i}`, status)),
    );

test('summarize: agents, attention and order', () => {
    const s = agentsSummary('working', 'done', 'blocked', 'dancing');
    assert.equal(s.kind, 'agents');
    assert.ok(s.attention);
    assert.deepEqual(s.parts, [
        {status: 'blocked', count: 1},
        {status: 'done', count: 1},
        {status: 'working', count: 1},
        {status: 'unknown', count: 1},
    ]);
    assert.equal(summaryText(s), '1 blocked · 1 done · 1 working · 1 unknown');
    assert.deepEqual(summarize('agents', '', [['wA:p1', 'codex', 'idle', 'resting', 'Fix', 'api']]).agents, [
        {
            paneId: 'wA:p1',
            agent: 'codex',
            status: 'idle',
            statusLabel: 'resting',
            title: 'Fix',
            project: 'api',
            since: null,
        },
    ]);
});

test('summaryText for every kind', () => {
    assert.equal(summaryText(agentsSummary()), 'No agents running');
    assert.equal(summaryText(summarize('offline', '', [])), 'Herdr is not running');
    assert.equal(summaryText(summarize('missing', '', [])), 'herdr command not found');
    assert.equal(summaryText(summarize('error', 'segfault', [])), 'segfault');
    assert.equal(summarize('kind from a newer service', '', []).kind, 'error');
    assert.equal(summaryText(WAITING), 'Checking Herdr…');
    assert.match(summaryText(NO_SERVICE), /herdr-pip-service is not installed/);
});

test('urgentStatus: blocked before done, nothing without attention', () => {
    assert.equal(urgentStatus(agentsSummary('done', 'blocked')), 'blocked');
    assert.equal(urgentStatus(agentsSummary('done')), 'done');
    assert.equal(urgentStatus(agentsSummary('working')), null);
    assert.ok(!agentsSummary('working').attention);
});

test('badgeWanted follows the overlay-badge mode', () => {
    const attention = agentsSummary('blocked');
    const calm = agentsSummary('working');
    assert.ok(badgeWanted('always', calm));
    assert.ok(badgeWanted('attention', attention));
    assert.ok(!badgeWanted('attention', calm));
    assert.ok(!badgeWanted('never', attention));
});

test('windowOwners: the nearest ancestor that owns a window, for each client', () => {
    // herdr 30 > shell 20 > terminal 10 (window) > editor 5 (window)
    const chain = [30, 20, 10, 5];
    assert.deepEqual(windowOwners([chain], new Set([10, 5])), new Set([10]));
    assert.deepEqual(windowOwners([chain, [40, 5]], new Set([10, 5])), new Set([10, 5]));
    assert.deepEqual(windowOwners([chain], new Set([99])), new Set());
});

const agent = (paneId: string, status: Status): Agent => ({
    agent: 'claude',
    title: 'T',
    paneId,
    status,
    statusLabel: status,
    project: '',
    since: null,
});

test('newAttention: only transitions into blocked or done', () => {
    assert.deepEqual(newAttention(null, [agent('p1', 'done')]), [], 'first poll stays quiet');
    assert.deepEqual(newAttention([agent('p1', 'working')], [agent('p1', 'done')]), [agent('p1', 'done')]);
    assert.deepEqual(newAttention([agent('p1', 'done')], [agent('p1', 'done')]), [], 'no repeat');
    assert.deepEqual(newAttention([agent('p1', 'done')], [agent('p1', 'blocked')]), [agent('p1', 'blocked')]);
    assert.deepEqual(newAttention([agent('p1', 'blocked')], [agent('p1', 'working')]), []);
    assert.deepEqual(newAttention([], [agent('p2', 'blocked')]), [agent('p2', 'blocked')], 'new agent already blocked');
    assert.deepEqual(newAttention([agent('p1', 'done')], [agent('p1', 'idle')]), [], 'seen: done -> idle');
});

test('attentionText', () => {
    assert.equal(attentionText({agent: 'claude', title: 'Fix bug', status: 'blocked'}), 'claude · Fix bug needs you');
    assert.equal(attentionText({agent: 'codex', title: '', status: 'done'}), 'codex is done');
    const german: Record<string, string> = {'%s is done': '%s ist fertig', 'done': 'fertig'};
    const _ = (text: string): string => german[text] ?? text;
    assert.equal(attentionText({agent: 'codex', title: '', status: 'done'}, _), 'codex ist fertig');
    assert.equal(summaryText(agentsSummary('done'), _), '1 fertig');
});

test('toastAgents respects the done and blocked switches', () => {
    const prev = [agent('p1', 'working'), agent('p2', 'working')];
    const now = [agent('p1', 'done'), agent('p2', 'blocked')];
    assert.deepEqual(toastAgents(prev, now, {done: true, blocked: true}), now);
    assert.deepEqual(toastAgents(prev, now, {done: false, blocked: true}), [agent('p2', 'blocked')]);
    assert.deepEqual(toastAgents(prev, now, {done: true, blocked: false}), [agent('p1', 'done')]);
    assert.deepEqual(toastAgents(null, now, {done: true, blocked: true}), [], 'first poll stays quiet');
});

const windowTitle = (w: {title: string | null}) => w.title;

test('pickHerdrWindow prefers a window titled herdr, else the first, untitled ones included', () => {
    const zsh = {title: 'zsh'};
    const herdr = {title: 'Herdr — work'};
    const untitled = {title: null};
    assert.equal(pickHerdrWindow([zsh, herdr], windowTitle), herdr);
    assert.equal(pickHerdrWindow([untitled, zsh], windowTitle), untitled);
    assert.equal(pickHerdrWindow([], windowTitle), null);
});

test('alertSound: blocked wins, done only in attention mode', () => {
    const blocked = agent('p1', 'blocked');
    const done = agent('p2', 'done');
    assert.equal(alertSound([done, blocked], 'blocked'), 'blocked');
    assert.equal(alertSound([done], 'blocked'), null);
    assert.equal(alertSound([done], 'attention'), 'done');
    assert.equal(alertSound([done, blocked], 'attention'), 'blocked');
    assert.equal(alertSound([blocked], 'never'), null);
    assert.equal(alertSound([], 'attention'), null);
});

const stamped = (a: Agent, since: number | null): Agent => ({...a, since});
const at = (paneId: string, status: Status, since: number | null): Agent => stamped(agent(paneId, status), since);
const in_ = (project: string): Agent => ({...agent('p', 'idle'), project});

test('stampSince: keeps the time while the status holds, stamps changes and new panes', () => {
    assert.deepEqual(stampSince(null, [agent('p1', 'done')], 50), [stamped(agent('p1', 'done'), null)], 'first poll');
    const prev = [stamped(agent('p1', 'done'), 10), stamped(agent('p2', 'working'), null)];
    assert.deepEqual(stampSince(prev, [agent('p1', 'done'), agent('p2', 'blocked'), agent('p3', 'idle')], 50), [
        stamped(agent('p1', 'done'), 10),
        stamped(agent('p2', 'blocked'), 50),
        stamped(agent('p3', 'idle'), 50),
    ]);
});

test('menuOrder: by status, then longest waiting, then herdr order', () => {
    const order = menuOrder([
        at('w', 'working', 1),
        at('d', 'done', 5),
        at('b2', 'blocked', 30),
        at('i', 'idle', null),
        at('b1', 'blocked', 20),
        at('b0', 'blocked', null),
        at('b3', 'blocked', 30),
    ]);
    assert.deepEqual(
        order.map(a => a.paneId),
        ['b0', 'b1', 'b2', 'b3', 'd', 'w', 'i'],
    );
});

test('showProjects: only when agents span several projects', () => {
    assert.equal(showProjects([in_('api'), in_('api')]), false);
    assert.equal(showProjects([in_('api'), in_('')]), false);
    assert.equal(showProjects([in_('api'), in_('web')]), true);
});

test('durationText', () => {
    assert.equal(durationText(30_000), '<1m');
    assert.equal(durationText(4 * 60_000 + 59_000), '4m');
    assert.equal(durationText(59 * 60_000), '59m');
    assert.equal(durationText(2 * 3_600_000 + 1), '2h');
    assert.equal(durationText(3 * 86_400_000), '3d');
});
