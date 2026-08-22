// TouchGuard operator console.
//
// Vanilla ES2020, no framework, no build step: the whole thing is one file the browser can read as
// it is, which is also what makes it auditable — an internal tool that reads behavioral history
// should not arrive as a bundle nobody can diff.
//
// One rule holds throughout: every node is built with `textContent`, never `innerHTML`. The strings
// here are user ids and device models supplied by a client; treating them as markup would be an
// injection hole in a page that renders behavioral history.
//
// There is no credential. The read endpoints this page calls are open to anyone who can reach the
// address, so the URL is the whole entry condition — see `app/routers/ui.py` for what that means and
// what it costs.

'use strict';

// The default `automationThreshold` in the SDK: buckets at or above it are drawn in the alarm
// colour. Presentation only — this page never decides anything.
const AUTOMATION_THRESHOLD = 0.75;

const el = (id) => document.getElementById(id);

const dom = {
  error: el('error'),
  since: el('since'),
  refresh: el('refresh'),
  stats: el('stats'),
  histogram: el('histogram'),
  classification: el('classification'),
  limit: el('limit'),
  users: el('users'),
  more: el('more'),
  identity: el('identity'),
  instLimit: el('inst-limit'),
  installations: el('installations'),
  moreInstallations: el('more-installations'),
  detailPanel: el('detail-panel'),
  detailTitle: el('detail-title'),
  detail: el('detail'),
  back: el('back'),
  closeDetail: el('close-detail'),
};

let nextCursor = null;
let nextInstallationCursor = null;

// ------------------------------------------------------------------------------------------------
// Transport
// ------------------------------------------------------------------------------------------------

async function api(path, params) {
  const url = new URL(path, window.location.origin);
  for (const [k, v] of Object.entries(params || {})) {
    if (v !== null && v !== undefined && v !== '') url.searchParams.set(k, v);
  }

  const response = await fetch(url, { cache: 'no-store' });
  if (response.ok) return response.json();

  let detail = '';
  try {
    detail = (await response.json()).error || '';
  } catch (_) { /* a proxy error page, not our JSON shape */ }

  if (response.status === 403) {
    throw new Error('Refused: the server requires HTTPS (TG_REQUIRE_HTTPS).');
  }
  throw new Error(`${response.status} ${response.statusText}${detail ? ' — ' + detail : ''}`);
}

/**
 * The one write this page can perform: `DELETE /v1/users/{id}`, cascading erasure.
 *
 * Deliberately not a `method` option on `api()` above. Erasure is irreversible and it is the only
 * non-GET request here, so it gets its own function with its own name — a reader of this file can
 * find every write by finding this one, and nothing else in the page can become a write by passing
 * an extra argument.
 */
async function eraseUser(externalUserId) {
  const url = new URL('/v1/users/' + encodeURIComponent(externalUserId), window.location.origin);
  const response = await fetch(url, { method: 'DELETE', cache: 'no-store' });

  if (response.ok) return response.json();
  let detail = '';
  try {
    detail = (await response.json()).error || '';
  } catch (_) { /* not our JSON shape */ }
  if (response.status === 404) throw new Error('No such user — already erased?');
  throw new Error(`Erase failed: ${response.status} ${response.statusText}`
    + (detail ? ' — ' + detail : ''));
}

function sinceParam() {
  const days = Number(dom.since.value);
  if (!days) return '';
  return new Date(Date.now() - days * 86400000).toISOString();
}

// ------------------------------------------------------------------------------------------------
// DOM helpers
// ------------------------------------------------------------------------------------------------

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}

function clear(target) {
  while (target.firstChild) target.removeChild(target.firstChild);
}

function showError(message) {
  dom.error.className = 'error';
  dom.error.textContent = message;
  dom.error.hidden = false;
}

/** Same box, neutral styling: "you have not connected yet" is not a failure. */
function showHint(message) {
  dom.error.className = 'error info';
  dom.error.textContent = message;
  dom.error.hidden = false;
}

function clearError() {
  dom.error.hidden = true;
  dom.error.textContent = '';
}

function pill(classification) {
  return node('span', 'pill ' + classification, classification);
}

function score(value) {
  return value === null || value === undefined ? '—' : Number(value).toFixed(3);
}

function stamp(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

const MINUTE = 60000;
const HOUR = 3600000;
const DAY = 86400000;

/**
 * Relative time, with the absolute value in the tooltip.
 *
 * "4 min ago" answers the question an operator actually has — is this user active right now? — and a
 * raw locale timestamp does not. The absolute time stays reachable on hover because relative time
 * alone is useless the moment you have to write an incident down.
 */
function ago(iso) {
  if (!iso) return node('span', 'muted', '—');
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return node('span', null, iso);

  const delta = Date.now() - then;
  let text;
  // Never render a future time: the browser's own clock can be behind the server's, and "in 2
  // hours" reads as a bug in the data rather than a bug in the laptop.
  if (delta < MINUTE) text = 'just now';
  else if (delta < HOUR) text = Math.round(delta / MINUTE) + ' min ago';
  else if (delta < DAY) text = Math.round(delta / HOUR) + ' h ago';
  else if (delta < 30 * DAY) text = Math.round(delta / DAY) + ' d ago';
  else text = stamp(iso);

  const n = node('span', null, text);
  n.title = stamp(iso);
  return n;
}

/**
 * A UUID, shortened.
 *
 * Nobody reads a UUID; they recognise its first few characters and they copy the whole thing. So the
 * cell shows the prefix, the tooltip holds the full value, and the drill-down URL carries it intact.
 * Eight full-width ids per row was the single biggest reason these tables were unreadable.
 */
function shortId(id) {
  const text = String(id);
  const n = node('span', 'mono', text.length > 12 ? text.slice(0, 8) + '…' : text);
  n.title = text;
  return n;
}

/**
 * A 0–1 score as a bar plus its number: the bar is for scanning a column, the number for quoting.
 *
 * `alarming` is opt-in per call rather than a property of the value, because 0.9 means opposite
 * things in the two columns this renders: a high automation score is the finding, a high confidence
 * is just good evidence. Colouring both red would say "suspicious" about the one number that is
 * *reassuring* when it is large.
 */
function meter(value, alarming) {
  if (value === null || value === undefined) return '—';
  const wrap = node('div', 'meter' + (alarming && value >= AUTOMATION_THRESHOLD ? ' high' : ''));
  const track = node('div', 'track');
  const fill = node('div', 'fill');
  fill.style.width = (Math.max(0, Math.min(1, Number(value))) * 100).toFixed(1) + '%';
  track.appendChild(fill);
  wrap.appendChild(track);
  wrap.appendChild(node('span', 'num', score(value)));
  return wrap;
}

function totalOf(counts) {
  return counts.HUMAN + counts.AUTOMATION + counts.UNKNOWN;
}

/** A table whose rows may be clickable. `rows` are arrays of strings or nodes. */
function table(headers, rows, onRow) {
  if (!rows.length) return node('p', 'empty', 'Nothing here yet.');

  const wrap = node('div', 'scroll');
  const t = node('table');
  const thead = node('thead');
  const hr = node('tr');
  headers.forEach((h) => hr.appendChild(node('th', null, h)));
  thead.appendChild(hr);
  t.appendChild(thead);

  const tbody = node('tbody');
  rows.forEach((cells, index) => {
    const tr = node('tr');
    if (onRow) {
      tr.className = 'clickable';
      tr.addEventListener('click', () => onRow(index));
    }
    cells.forEach((cell) => {
      const td = node('td');
      if (cell instanceof Node) td.appendChild(cell);
      else td.textContent = cell === null || cell === undefined ? '—' : String(cell);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  t.appendChild(tbody);
  wrap.appendChild(t);
  return wrap;
}

function tile(label, value, className) {
  const t = node('div', 'tile' + (className ? ' ' + className : ''));
  t.appendChild(node('div', 'label', label));
  const box = node('div', 'value');
  if (value instanceof Node) box.appendChild(value);
  else box.textContent = value === null || value === undefined ? '—' : String(value);
  t.appendChild(box);
  return t;
}

/** A stacked proportion bar: the classification mix, readable without reading any number. */
function mix(counts) {
  const total = totalOf(counts);
  if (!total) return node('p', 'empty', 'No analysis has arrived for this user yet.');

  const wrap = node('div', 'mix');
  ['HUMAN', 'AUTOMATION', 'UNKNOWN'].forEach((kind) => {
    if (!counts[kind]) return;
    const seg = node('div', 'seg ' + kind, counts[kind]);
    seg.style.width = ((counts[kind] / total) * 100).toFixed(1) + '%';
    seg.title = `${counts[kind]} of ${total} ${kind}`;
    wrap.appendChild(seg);
  });
  return wrap;
}

function kv(pairs) {
  const list = node('dl', 'kv');
  pairs.forEach(([label, value]) => {
    const row = node('div');
    row.appendChild(node('dt', null, label));
    const dd = node('dd');
    if (value instanceof Node) dd.appendChild(value);
    else dd.textContent = value === null || value === undefined ? '—' : String(value);
    row.appendChild(dd);
    list.appendChild(row);
  });
  return list;
}

// ------------------------------------------------------------------------------------------------
// Fleet
// ------------------------------------------------------------------------------------------------

async function loadStats() {
  const stats = await api('/v1/stats/summary', { since: sinceParam() });

  clear(dom.stats);
  dom.stats.appendChild(tile('Results', stats.totalResults));
  dom.stats.appendChild(tile('Human', stats.counts.HUMAN, 'human'));
  dom.stats.appendChild(tile('Automation', stats.counts.AUTOMATION, 'automation'));
  dom.stats.appendChild(tile('Unknown', stats.counts.UNKNOWN, 'unknown'));
  dom.stats.appendChild(tile('Automation rate', (stats.automationRate * 100).toFixed(1) + '%'));
  dom.stats.appendChild(tile('Installations', stats.uniqueInstallations));
  dom.stats.appendChild(tile('Users', stats.uniqueUsers));
  // Context, never risk (§49/§50). Labelled as such so nobody reads these two as bot counts.
  dom.stats.appendChild(tile('Accessibility sessions', stats.accessibilitySessions));
  dom.stats.appendChild(tile('Emulator installs', stats.emulatorInstallations));

  const peak = Math.max(1, ...stats.scoreHistogram.map((b) => b.count));
  clear(dom.histogram);
  stats.scoreHistogram.forEach((bucket) => {
    const column = node('div', 'bucket' + (bucket.from >= AUTOMATION_THRESHOLD ? ' high' : ''));
    column.appendChild(node('div', 'count', bucket.count));
    const bar = node('div', 'bar');
    // Proportional to the tallest bucket, floored so a non-zero count is never invisible.
    bar.style.height = (bucket.count ? Math.max(3, (bucket.count / peak) * 100) : 0) + '%';
    column.appendChild(bar);
    column.appendChild(node('div', 'range', bucket.from.toFixed(1)));
    dom.histogram.appendChild(column);
  });
}

// ------------------------------------------------------------------------------------------------
// Users
// ------------------------------------------------------------------------------------------------

async function loadUsers(append) {
  const page = await api('/v1/users', {
    classification: dom.classification.value,
    since: sinceParam(),
    limit: dom.limit.value,
    cursor: append ? nextCursor : '',
  });

  nextCursor = page.nextCursor;
  dom.more.hidden = !nextCursor;

  const rows = page.items.map((u) => [
    u.externalUserId,
    u.installationCount,
    u.counts.HUMAN,
    u.counts.AUTOMATION,
    u.counts.UNKNOWN,
    ago(u.lastSeenAt),
  ]);
  const headers = ['User', 'Devices', 'Human', 'Automation', 'Undecided', 'Last activity'];
  const rendered = table(headers, rows, (i) => navigate('user/' + page.items[i].externalUserId));

  if (append) {
    // Keyset pagination: pages cannot overlap, so appending rows is safe even while ingest runs.
    const existing = dom.users.querySelector('tbody');
    const incoming = rendered.querySelectorAll('tbody tr');
    if (existing && incoming.length) incoming.forEach((tr) => existing.appendChild(tr));
    return;
  }
  clear(dom.users);
  dom.users.appendChild(rendered);
}

// ------------------------------------------------------------------------------------------------
// Installations
// ------------------------------------------------------------------------------------------------

/**
 * Who is who, on a row that may have nobody.
 *
 * `userId: null` is not missing data — it is an install that reported while logged out, which is the
 * one thing the Users table structurally cannot show. Saying "logged out" rather than leaving the
 * cell empty is the difference between "the SDK stopped" and "the SDK is running anonymously".
 */
function identityCell(installation) {
  if (installation.userId) return node('span', null, installation.userId);
  const badge = node('span', 'badge', 'logged out');
  badge.title = 'No user id attached. The app is reporting anonymously — after clearUser(), or '
    + 'before anyone signed in.';
  return badge;
}

async function loadInstallations(append) {
  const page = await api('/v1/installations', {
    identity: dom.identity.value,
    since: sinceParam(),
    limit: dom.instLimit.value,
    cursor: append ? nextInstallationCursor : '',
  });

  nextInstallationCursor = page.nextCursor;
  dom.moreInstallations.hidden = !nextInstallationCursor;

  const rows = page.items.map((i) => [
    shortId(i.id),
    identityCell(i),
    deviceName(i),
    [i.platform, i.osVersion].filter(Boolean).join(' ') || '\u2014',
    deviceKind(i),
    i.counts.HUMAN,
    i.counts.AUTOMATION,
    i.counts.UNKNOWN,
    i.sessionCount,
    ago(i.lastSeenAt),
  ]);
  const headers = [
    'Installation', 'User', 'Device', 'OS', 'Kind', 'Human', 'Automation', 'Undecided', 'Sessions',
    'Last activity',
  ];
  const rendered = table(headers, rows, (i) => navigate('installation/' + page.items[i].id));

  if (append) {
    const existing = dom.installations.querySelector('tbody');
    const incoming = rendered.querySelectorAll('tbody tr');
    if (existing && incoming.length) incoming.forEach((tr) => existing.appendChild(tr));
    return;
  }
  clear(dom.installations);
  dom.installations.appendChild(rendered);
}

// ------------------------------------------------------------------------------------------------
// Detail views
// ------------------------------------------------------------------------------------------------

function sessionRows(sessions) {
  return sessions.map((s) => [
    shortId(s.id),
    pill(s.latestClassification),
    meter(s.latestAutomationScore, true),
    meter(s.latestConfidence),
    s.resultCount,
    s.context || '—',
    ago(s.lastReceivedAt),
  ]);
}

const SESSION_HEADERS = [
  'Session', 'Verdict', 'Automation score', 'Confidence', 'Analyses', 'Context', 'Last activity',
];

/** Said once, near the numbers it explains, because "0.91" means nothing on its own. */
function scoreLegend() {
  return node('p', 'hint',
    'Automation score: how machine-like the behaviour looked, 0 (like a person) to 1 (like a '
    + 'script). Confidence: how much evidence stood behind that number. A high score with low '
    + 'confidence stays UNKNOWN on purpose — TouchGuard would rather say “undecided” than call a '
    + 'real user a bot.');
}

//: What each signal actually looks at, in one line, as a tooltip. Five short names in a cell are
//: unreadable without this — and the meanings are the part an operator has no other way to learn.
const SIGNAL_HELP = {
  timing: 'How evenly spaced the taps were. People are irregular; timers are not.',
  repetition: 'How near-identical the recent gestures were to each other — the record-and-replay '
    + 'shape.',
  trajectory: 'How straight and how smooth the movement was. A finger curves and corrects itself.',
  coordinate: 'How often touches landed on the exact same spot, and how spread out they were.',
  environment: 'Context such as constant pressure or an emulator. Weight 0.0 — it never adds risk '
    + 'on its own.',
};

/**
 * The five signals as chips.
 *
 * `n/a` is a first-class value here, not a gap: a signal the device cannot supply is renormalised
 * out of the score rather than counted against the user (§31), and showing it greyed is how an
 * operator sees that "no pressure data" is missing evidence, not suspicion.
 */
function signalSummary(signals) {
  if (!signals) {
    const strict = node('span', 'muted', 'STRICT — not reported');
    strict.title = 'The SDK is in STRICT privacy mode, which sends the verdict without the '
      + 'per-signal breakdown.';
    return strict;
  }

  const wrap = node('span', 'signals');
  Object.entries(signals).forEach(([name, signal]) => {
    const available = signal && signal.availability === 'AVAILABLE';
    const value = available ? Number(signal.value) : null;
    const chip = node('span',
      'chip' + (available ? (value >= 0.7 ? ' hot' : '') : ' off'),
      name + ' ' + (available ? value.toFixed(2) : 'n/a'));
    chip.title = (SIGNAL_HELP[name] || name)
      + (available ? '' : ' — not available on this device, so it was left out of the score '
        + 'entirely rather than counted against the user.');
    wrap.appendChild(chip);
  });
  return wrap;
}

function flagSummary(flags) {
  if (!flags) return node('span', 'muted', '—');
  const wrap = node('span');
  const show = (label) => wrap.appendChild(node('span', 'flag', label));

  // Present-and-true for the two context flags, and present-and-*false* for the two capability
  // flags: "this device reports no pressure" is the interesting state, and it is the one an
  // absent-means-nothing rule would hide. Neither is a risk input on its own (§31, §49, §50).
  if (flags.isEmulator === true) show('emulator');
  if (flags.accessibilityActive === true) show('accessibility');
  if (flags.pressureCapable === false) show('no pressure');
  if (flags.areaCapable === false) show('no area');

  if (!wrap.firstChild) wrap.appendChild(node('span', 'muted', '—'));
  return wrap;
}

function resultRows(results) {
  return results.map((r) => [
    pill(r.classification),
    meter(r.automationScore, true),
    meter(r.confidence),
    r.gestureCount,
    r.classificationReason,
    r.action || '—',
    r.privacyMode,
    signalSummary(r.signals),
    flagSummary(r.contextFlags),
    // Server clock. `clientTimestamp` is shown as the skew beside it and never used to order.
    ago(r.receivedAt),
    // `-0.0s` is what `toFixed` does to a tiny negative skew, and it reads as a defect in the data.
    r.clockSkewSeconds === null ? '—'
      : (Math.abs(r.clockSkewSeconds) < 0.05 ? '0.0' : r.clockSkewSeconds.toFixed(1)) + 's',
  ]);
}

const RESULT_HEADERS = [
  'Verdict', 'Automation score', 'Confidence', 'Gestures', 'Why', 'Action', 'Privacy',
  'Signals', 'Context', 'Received (server)', 'Clock skew',
];

function installationRows(installations) {
  return installations.map((i) => [
    shortId(i.id),
    deviceName(i),
    [i.platform, i.osVersion].filter(Boolean).join(' ') || '—',
    i.appVersion,
    i.sdkVersion,
    deviceKind(i),
    ago(i.lastSeenAt),
  ]);
}

const INSTALLATION_HEADERS =
  ['Installation', 'Device', 'OS', 'App', 'SDK', 'Kind', 'Last seen'];

function deviceName(installation) {
  return [installation.manufacturer, installation.model].filter(Boolean).join(' ')
    || 'Unnamed device';
}

/**
 * Emulator is *environment context*, never risk (§50) — it carries weight 0.0 in the engine.
 * Labelled and coloured as neutral information here for exactly that reason: a red "EMULATOR" badge
 * in a security console is read as an accusation within about a second.
 */
function deviceKind(installation) {
  if (installation.isEmulator === null || installation.isEmulator === undefined) {
    return node('span', 'badge muted', 'not reported');
  }
  const badge = installation.isEmulator
    ? node('span', 'badge context', 'emulator')
    : node('span', 'badge', 'real device');
  badge.title = installation.isEmulator
    ? 'Environment context only. An emulator is never automation by itself.'
    : 'Physical device, as reported by the SDK.';
  return badge;
}

/**
 * One device, as a card rather than a table row.
 *
 * A user has a handful of installations, each with nine attributes — which is the shape a table is
 * worst at: eight narrow columns of UUID and version string, nothing legible. As a card the first
 * line is the answer ("Apple iPhone15,3 · iOS 18.6") and the rest is detail underneath it.
 */
function deviceCard(installation, onOpen) {
  const card = node('button', 'card');
  card.type = 'button';
  card.addEventListener('click', onOpen);

  const head = node('div', 'card-head');
  head.appendChild(node('strong', null, deviceName(installation)));
  head.appendChild(deviceKind(installation));
  card.appendChild(head);

  const os = [installation.platform, installation.osVersion].filter(Boolean).join(' ');
  const screen = installation.screenWidth && installation.screenHeight
    ? `${installation.screenWidth}×${installation.screenHeight}` : null;
  card.appendChild(node('div', 'card-line',
    [os, screen, installation.locale, installation.timezone].filter(Boolean).join(' · ') || '—'));
  card.appendChild(node('div', 'card-line muted',
    [installation.appVersion ? 'app ' + installation.appVersion : null,
      installation.sdkVersion ? 'SDK ' + installation.sdkVersion : null]
      .filter(Boolean).join(' · ') || '—'));

  const foot = node('div', 'card-foot');
  foot.appendChild(shortId(installation.id));
  foot.appendChild(ago(installation.lastSeenAt));
  card.appendChild(foot);
  return card;
}

/**
 * The headline: what this user looks like, in a sentence.
 *
 * The old version of this view opened with six bare numbers, which is a report an analyst can read
 * and nobody else can. The counts are still all here — but the first thing on the page now says what
 * they add up to, and says what the word means, because `UNKNOWN` is the most misread value in the
 * system: it means *undecided*, not *suspicious*, and it is the normal state early in a session.
 */
function verdict(counts) {
  const total = totalOf(counts);
  const wrap = node('section', 'verdict');

  let kind = 'UNKNOWN';
  let line;
  let explain;
  if (!total) {
    line = 'Nothing analysed yet.';
    explain = 'The user exists because an installation reported under this id, but no analysis has '
      + 'been accepted yet.';
  } else if (counts.AUTOMATION > 0) {
    kind = 'AUTOMATION';
    line = `${counts.AUTOMATION} of ${total} ${total === 1 ? 'analysis' : 'analyses'} looked like `
      + 'automation.';
    explain = 'This never comes from a single signal — at least two independent ones had to agree. '
      + 'Read it as one input to your own risk decision: the client can be patched, so this is '
      + 'evidence, not proof.';
  } else if (counts.HUMAN > 0) {
    kind = 'HUMAN';
    line = `${counts.HUMAN} of ${total} ${total === 1 ? 'analysis' : 'analyses'} looked like a real `
      + 'person, and none looked like automation.';
    explain = 'Uneven timing, curved paths and small corrections — the things a script does not '
      + 'bother to fake.';
  } else {
    line = `All ${total} ${total === 1 ? 'analysis' : 'analyses'} came back undecided.`;
    explain = 'UNKNOWN means “not enough evidence”, not “suspicious”. It is the normal answer until '
      + 'a session has enough gestures (10 by default) and the signals agree with each other.';
  }

  const head = node('div', 'verdict-head');
  head.appendChild(pill(kind));
  head.appendChild(node('span', 'verdict-line', line));
  wrap.appendChild(head);
  wrap.appendChild(node('p', 'hint', explain));
  return wrap;
}

async function showUser(externalUserId) {
  const data = await api('/v1/users/' + encodeURIComponent(externalUserId));
  const u = data.user;
  const total = totalOf(u.counts);

  dom.detailTitle.textContent = 'User ' + u.externalUserId;
  clear(dom.detail);

  dom.detail.appendChild(verdict(u.counts));

  const tiles = node('div', 'stats');
  tiles.appendChild(tile('Analyses', total));
  tiles.appendChild(tile('Human', u.counts.HUMAN, 'human'));
  tiles.appendChild(tile('Automation', u.counts.AUTOMATION, 'automation'));
  tiles.appendChild(tile('Undecided', u.counts.UNKNOWN, 'unknown'));
  tiles.appendChild(tile('Devices', u.installationCount));
  tiles.appendChild(tile('Last activity', ago(u.lastSeenAt)));
  tiles.appendChild(tile('First seen', ago(u.firstSeenAt)));
  dom.detail.appendChild(tiles);

  if (total) {
    dom.detail.appendChild(mix(u.counts));
    dom.detail.appendChild(node('p', 'hint',
      'Every analysis this user produced, by verdict. Hover a band for its count.'));
  }

  dom.detail.appendChild(node('h3', null, `Devices (${data.installations.length})`));
  if (data.installations.length) {
    const cards = node('div', 'cards');
    data.installations.forEach((installation) => {
      cards.appendChild(deviceCard(installation,
        () => navigate('installation/' + installation.id)));
    });
    dom.detail.appendChild(cards);
    dom.detail.appendChild(node('p', 'hint',
      'One card per app install. A device that is reinstalled becomes a new card: the id is a random '
      + 'UUID stored by the app, not a hardware identifier, so it cannot follow anyone across an '
      + 'uninstall. Click one to see its sessions.'));
  } else {
    dom.detail.appendChild(node('p', 'empty', 'No device is attached to this user any more.'));
  }

  dom.detail.appendChild(node('h3', null, `Recent sessions (${data.recentSessions.length})`));
  dom.detail.appendChild(table(SESSION_HEADERS, sessionRows(data.recentSessions),
    (i) => navigate('session/' + data.recentSessions[i].id)));
  if (data.recentSessions.length) dom.detail.appendChild(scoreLegend());

  dom.detail.appendChild(eraseSection(u.externalUserId));
}

/**
 * Erasure, gated behind typing the id.
 *
 * There is no confirm button that a mis-click can reach: the operator has to reproduce the exact
 * `externalUserId`, which is the same gate the CLI gets by being a command you have to write out.
 * `window.confirm` was the alternative and it is worse — a dialog you dismiss by reflex is not
 * consent, and this request cannot be undone.
 *
 * Only in the *user detail* view, never on a list row. A delete control in a table is a delete
 * control next to a row you were trying to open.
 */
function eraseSection(externalUserId) {
  const wrap = node('section', 'erase');
  wrap.appendChild(node('h3', null, 'Erase this user'));
  wrap.appendChild(node('p', 'hint',
    'Deletes every result and session attributed to ' + externalUserId + '. Installations are '
    + 'detached, not deleted: an installation id belongs to an app install, not to a person, and a '
    + 'later anonymous session from it is not this user’s data. This cannot be undone.'));

  const form = node('form', 'erase-form');
  const input = node('input');
  input.type = 'text';
  input.autocomplete = 'off';
  input.spellcheck = false;
  input.placeholder = 'type ' + externalUserId + ' to confirm';
  input.setAttribute('aria-label', 'Type the user id to confirm erasure');

  const button = node('button', 'danger', 'Erase');
  button.type = 'submit';
  button.disabled = true;

  // The button is dead until the typed value matches exactly. Trimmed, because a trailing space
  // pasted from a table cell is a typo, not a different user.
  input.addEventListener('input', () => {
    button.disabled = input.value.trim() !== externalUserId;
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (input.value.trim() !== externalUserId) return;
    button.disabled = true;
    button.textContent = 'Erasing…';
    try {
      const receipt = await eraseUser(externalUserId);
      // Straight back to the list: the view we are standing in describes a user that no longer
      // exists, and re-fetching it would only produce a 404.
      navigate('');
      dom.detailPanel.hidden = true;
      await reload();
      showHint(`Erased ${receipt.externalUserId}: ${receipt.deletedResults} results, `
        + `${receipt.deletedSessions} sessions, ${receipt.detachedInstallations} installations `
        + 'detached.');
    } catch (error) {
      button.textContent = 'Erase';
      button.disabled = false;
      showError(error.message);
    }
  });

  form.appendChild(input);
  form.appendChild(button);
  wrap.appendChild(form);
  return wrap;
}

async function showInstallation(installationId) {
  const data = await api('/v1/installations/' + encodeURIComponent(installationId));
  const i = data.installation;

  dom.detailTitle.textContent = 'Installation ' + i.id;
  clear(dom.detail);
  dom.detail.appendChild(verdict(data.counts));
  dom.detail.appendChild(kv([
    ['User', i.userId || 'anonymous'],
    ['Platform', i.platform],
    ['Device', [i.manufacturer, i.model].filter(Boolean).join(' ')],
    ['OS version', i.osVersion],
    ['App version', i.appVersion],
    ['SDK version', i.sdkVersion],
    ['Screen', i.screenWidth && i.screenHeight
      ? `${i.screenWidth}×${i.screenHeight} @${i.screenDensity ?? '?'}` : null],
    ['Device class', i.deviceClass],
    ['Locale', i.locale],
    ['Timezone', i.timezone],
    // Environment context only: it carries weight 0.0 in the engine and must not be read as risk.
    ['Kind', deviceKind(i)],
    ['First seen', ago(i.firstSeenAt)],
    ['Last seen', ago(i.lastSeenAt)],
    ['Human / Automation / Undecided',
      `${data.counts.HUMAN} / ${data.counts.AUTOMATION} / ${data.counts.UNKNOWN}`],
  ]));

  dom.detail.appendChild(node('h3', null, `Sessions (${data.sessions.length})`));
  dom.detail.appendChild(table(SESSION_HEADERS, sessionRows(data.sessions),
    (idx) => navigate('session/' + data.sessions[idx].id)));

  dom.detail.appendChild(node('h3', null, 'Recent analyses'));
  dom.detail.appendChild(table(RESULT_HEADERS, resultRows(data.recentResults)));
  if (data.recentResults.length) dom.detail.appendChild(scoreLegend());
}

async function showSession(sessionId) {
  const data = await api('/v1/sessions/' + encodeURIComponent(sessionId));
  const s = data.session;

  dom.detailTitle.textContent = 'Session ' + s.id;
  clear(dom.detail);
  dom.detail.appendChild(kv([
    ['User', s.userId || 'anonymous'],
    ['Installation', shortId(s.installationId)],
    ['Latest verdict', pill(s.latestClassification)],
    ['Latest automation score', meter(s.latestAutomationScore, true)],
    ['Latest confidence', meter(s.latestConfidence)],
    ['Analyses', s.resultCount],
    ['Context', s.context],
    ['Started (client, untrusted)', ago(s.startedAtClient)],
    ['First received (server)', ago(s.firstReceivedAt)],
    ['Last received (server)', ago(s.lastReceivedAt)],
  ]));

  dom.detail.appendChild(node('h3', null, 'Analyses, oldest first'));
  dom.detail.appendChild(table(RESULT_HEADERS, resultRows(data.results)));
  if (data.results.length) dom.detail.appendChild(scoreLegend());
}

// ------------------------------------------------------------------------------------------------
// Routing — the hash is the whole router, so a drill-down is linkable and Back works
// ------------------------------------------------------------------------------------------------

function navigate(route) {
  window.location.hash = route;
}

async function renderRoute() {
  const hash = window.location.hash.replace(/^#/, '');
  const [kind, ...rest] = hash.split('/');
  const id = decodeURIComponent(rest.join('/'));

  if (!kind || !id) {
    dom.detailPanel.hidden = true;
    return;
  }

  dom.detailPanel.hidden = false;
  dom.back.hidden = history.length <= 1;
  // Retitled before the fetch, so a failed load cannot leave the previous view's heading above an
  // empty panel — a stale title is how a dashboard tells a lie.
  dom.detailTitle.textContent = kind.charAt(0).toUpperCase() + kind.slice(1) + ' ' + id;
  clear(dom.detail);
  dom.detail.appendChild(node('p', 'empty', 'Loading…'));

  try {
    if (kind === 'user') await showUser(id);
    else if (kind === 'installation') await showInstallation(id);
    else if (kind === 'session') await showSession(id);
    else dom.detailPanel.hidden = true;
    clearError();
  } catch (error) {
    clear(dom.detail);
    dom.detail.appendChild(node('p', 'empty', 'Could not load it.'));
    showError(error.message);
  }
  dom.detailPanel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

// ------------------------------------------------------------------------------------------------
// Wiring
// ------------------------------------------------------------------------------------------------

async function reload() {
  try {
    await Promise.all([loadStats(), loadUsers(false), loadInstallations(false)]);
    clearError();
  } catch (error) {
    showError(error.message);
  }
  await renderRoute();
}

dom.refresh.addEventListener('click', () => reload());
dom.since.addEventListener('change', () => reload());
dom.classification.addEventListener('change', () => reload());
dom.limit.addEventListener('change', () => reload());
dom.identity.addEventListener('change', () => reload());
dom.instLimit.addEventListener('change', () => reload());

dom.more.addEventListener('click', async () => {
  try {
    await loadUsers(true);
  } catch (error) {
    showError(error.message);
  }
});

dom.moreInstallations.addEventListener('click', async () => {
  try {
    await loadInstallations(true);
  } catch (error) {
    showError(error.message);
  }
});

dom.back.addEventListener('click', () => history.back());
dom.closeDetail.addEventListener('click', () => {
  dom.detailPanel.hidden = true;
  // Leaves history alone deliberately: Back still returns to whatever was open before.
  if (window.location.hash) navigate('');
});

window.addEventListener('hashchange', () => renderRoute());

// Nothing to type and nothing to connect: opening the URL is the whole interaction, so the page
// loads its data immediately.
reload();
