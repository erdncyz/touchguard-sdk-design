// TouchGuard operator console.
//
// Vanilla ES2020, no framework, no build step: the whole thing is one file the browser can read as
// it is, which is also what makes it auditable — an internal tool that reads behavioral history
// should not arrive as a bundle nobody can diff.
//
// Scope, on purpose: gestures, human, automation, undecided, and the device each came from. The API
// carries far more per analysis — five signal values, confidence, clock skew, privacy mode — and all
// of it is at /docs. None of it belongs on a page whose job is to be readable in a glance; a
// dashboard with thirty columns is one nobody reads at all.
//
// One rule holds throughout: every node is built with `textContent`, never `innerHTML`. The strings
// here are user ids and device models supplied by a client; treating them as markup would be an
// injection hole in a page that renders behavioral history.
//
// There is no credential. The read endpoints this page calls are open to anyone who can reach the
// address, so the URL is the whole entry condition — see `app/routers/ui.py` for what that means and
// what it costs.

'use strict';

//: One page of devices. Keyset pagination exists on the endpoint; this console asks for the largest
//: page instead of growing a "load more" button, and says so when there were more.
const PAGE = 200;

const el = (id) => document.getElementById(id);

const dom = {
  error: el('error'),
  refresh: el('refresh'),
  stats: el('stats'),
  devices: el('devices'),
  devicesHint: el('devices-hint'),
  detailPanel: el('detail-panel'),
  detailTitle: el('detail-title'),
  detail: el('detail'),
  closeDetail: el('close-detail'),
};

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
 * The only write primitive in this file, and the only place a non-GET method appears.
 *
 * Deliberately not a `method` option on `api()` above: erasure is irreversible, so it lives in its
 * own function under its own name and nothing in the page can become a write by passing an extra
 * argument. There are two callers below — a user and a device — and both are deletes; that is the
 * whole write surface of the console.
 */
async function destroy(path, notFound) {
  const url = new URL(path, window.location.origin);
  const response = await fetch(url, { method: 'DELETE', cache: 'no-store' });

  if (response.ok) return response.json();
  let detail = '';
  try {
    detail = (await response.json()).error || '';
  } catch (_) { /* not our JSON shape */ }
  if (response.status === 404) throw new Error(notFound);
  throw new Error(`Erase failed: ${response.status} ${response.statusText}`
    + (detail ? ' — ' + detail : ''));
}

/** Cascading erasure of a person: every result and session, on every device they signed into. */
function eraseUser(externalUserId) {
  return destroy('/v1/users/' + encodeURIComponent(externalUserId),
    'No such user — already erased?');
}

/**
 * Erasure of one install's history — the narrower of the two, and the only one that can reach a
 * logged-out device, which has no user id to delete by.
 */
function eraseDevice(installationId) {
  return destroy('/v1/installations/' + encodeURIComponent(installationId),
    'No such device — already erased?');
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
 * "4 min ago" answers the question an operator actually has — is this device active right now? — and
 * a raw locale timestamp does not. The absolute time stays reachable on hover because relative time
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

function kv(pairs) {
  const list = node('dl', 'kv');
  pairs.forEach(([label, value]) => {
    if (value === null || value === undefined || value === '') return;
    const row = node('div');
    row.appendChild(node('dt', null, label));
    const dd = node('dd');
    if (value instanceof Node) dd.appendChild(value);
    else dd.textContent = String(value);
    row.appendChild(dd);
    list.appendChild(row);
  });
  return list;
}

// ------------------------------------------------------------------------------------------------
// Devices
// ------------------------------------------------------------------------------------------------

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
 * Who is who, on a row that may have nobody.
 *
 * `userId: null` is not missing data — it is an install reporting while logged out, which is the
 * normal state before anyone signs in and after `clearUser()`. Saying "logged out" rather than
 * leaving the cell empty is the difference between "the SDK stopped" and "the SDK is anonymous".
 */
function identityCell(installation) {
  if (installation.userId) return node('span', null, installation.userId);
  const badge = node('span', 'badge', 'logged out');
  badge.title = 'No user id attached — the app is reporting anonymously.';
  return badge;
}

const DEVICE_HEADERS =
  ['Device', 'User', 'Status', 'Gestures', 'Human', 'Automation', 'Undecided', 'Sessions', 'Last seen'];

async function loadDevices() {
  const page = await api('/v1/installations', { limit: PAGE });

  const rows = page.items.map((i) => [
    deviceName(i),
    identityCell(i),
    statusOf(i.counts),
    i.gestureCount,
    i.counts.HUMAN,
    i.counts.AUTOMATION,
    i.counts.UNKNOWN,
    i.sessionCount,
    ago(i.lastSeenAt),
  ]);

  clear(dom.devices);
  dom.devices.appendChild(
    table(DEVICE_HEADERS, rows, (i) => navigate('device/' + page.items[i].id)));

  // A silent cap would read as "this is all of them". It is not, so it says so.
  dom.devicesHint.hidden = !page.nextCursor;
  dom.devicesHint.textContent = page.nextCursor
    ? `Showing the ${PAGE} most recently active devices. There are more — /v1/installations pages `
      + 'through the rest.'
    : '';
}

/** The single verdict for a set of counts: automation if any, else human if any, else undecided. */
function statusOf(counts) {
  if (counts.AUTOMATION > 0) return pill('AUTOMATION');
  if (counts.HUMAN > 0) return pill('HUMAN');
  return pill('UNKNOWN');
}

// ------------------------------------------------------------------------------------------------
// Fleet totals
// ------------------------------------------------------------------------------------------------

async function loadStats() {
  const stats = await api('/v1/stats/summary');

  clear(dom.stats);
  const gestures = tile('Gestures', stats.totalGestures);
  gestures.title = 'Gestures the SDK held while analysing, added up per session. The SDK keeps at '
    + 'most 100 at a time, so a very long session stops adding to this.';
  dom.stats.appendChild(gestures);
  dom.stats.appendChild(tile('Human', stats.counts.HUMAN, 'human'));
  dom.stats.appendChild(tile('Automation', stats.counts.AUTOMATION, 'automation'));
  dom.stats.appendChild(tile('Undecided', stats.counts.UNKNOWN, 'unknown'));
  dom.stats.appendChild(tile('Devices', stats.uniqueInstallations));
}

// ------------------------------------------------------------------------------------------------
// One device
// ------------------------------------------------------------------------------------------------

/**
 * The headline: what this device looks like, in a sentence.
 *
 * Bare counts are a report an analyst can read and nobody else can. The first thing on the page says
 * what they add up to, and says what the word means, because `UNKNOWN` is the most misread value in
 * the system: it means *undecided*, not *suspicious*, and it is the normal state early in a session.
 */
function verdict(counts) {
  const total = counts.HUMAN + counts.AUTOMATION + counts.UNKNOWN;
  const wrap = node('section', 'verdict');

  let kind = 'UNKNOWN';
  let line;
  let explain;
  if (!total) {
    line = 'Nothing analysed yet.';
    explain = 'The device has enrolled but no analysis has been accepted from it yet.';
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

const SESSION_HEADERS = ['Session started', 'Gestures', 'Status', 'Human', 'Automation', 'Undecided'];

/**
 * One row per session — which is one row per visit to the app.
 *
 * A session ends when the app is closed or left idle past the timeout, so this table is the history
 * of separate uses rather than one endless stream. `startedAtClient` is the device's own clock and
 * untrusted; the server's first-seen time is what the row falls back to.
 */
function sessionRows(sessions) {
  return sessions.map((s) => [
    ago(s.startedAtClient || s.firstReceivedAt),
    s.gestureCount,
    pill(s.latestClassification),
    s.counts.HUMAN,
    s.counts.AUTOMATION,
    s.counts.UNKNOWN,
  ]);
}

async function showDevice(installationId) {
  const data = await api('/v1/installations/' + encodeURIComponent(installationId));
  const i = data.installation;

  dom.detailTitle.textContent = deviceName(i);
  clear(dom.detail);
  dom.detail.appendChild(verdict(data.counts));

  const screen = i.screenWidth && i.screenHeight ? `${i.screenWidth}×${i.screenHeight}` : null;
  dom.detail.appendChild(kv([
    ['User', i.userId || 'logged out'],
    ['System', [i.platform, i.osVersion].filter(Boolean).join(' ')],
    ['Screen', screen],
    ['App', i.appVersion],
    ['SDK', i.sdkVersion],
    ['Kind', deviceKind(i)],
    ['First seen', ago(i.firstSeenAt)],
    ['Last seen', ago(i.lastSeenAt)],
  ]));

  dom.detail.appendChild(node('h3', null, `Sessions (${data.sessions.length})`));
  dom.detail.appendChild(table(SESSION_HEADERS, sessionRows(data.sessions)));

  dom.detail.appendChild(eraseDeviceSection(i));
  if (i.userId) dom.detail.appendChild(eraseUserSection(i.userId));
}

/**
 * An erasure form, gated behind typing the id out.
 *
 * There is no confirm button a mis-click can reach: the operator has to reproduce `token` exactly,
 * which is the same friction the CLI gets from being a command you have to write out. `window.confirm`
 * was the alternative and it is worse — a dialog dismissed by reflex is not consent, and neither of
 * these requests can be undone.
 *
 * Only on a device's own page, never on a list row. A delete control in a table is a delete control
 * next to the row you were trying to open.
 *
 * @param token   the value that must be typed, and the argument the erasure is performed with
 * @param run     () => Promise<receipt>
 * @param receipt (receipt) => string, the line printed back to the operator
 */
function eraseSection({ heading, explain, token, label, run, receipt }) {
  const wrap = node('section', 'erase');
  wrap.appendChild(node('h3', null, heading));
  wrap.appendChild(node('p', 'hint', explain));

  const form = node('form', 'erase-form');
  const input = node('input');
  input.type = 'text';
  input.autocomplete = 'off';
  input.spellcheck = false;
  input.placeholder = 'type ' + token + ' to confirm';
  input.setAttribute('aria-label', label);

  const button = node('button', 'danger', 'Erase');
  button.type = 'submit';
  button.disabled = true;

  // The button is dead until the typed value matches exactly. Trimmed, because a trailing space
  // pasted from a table cell is a typo, not a different target.
  input.addEventListener('input', () => {
    button.disabled = input.value.trim() !== token;
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (input.value.trim() !== token) return;
    button.disabled = true;
    button.textContent = 'Erasing…';
    try {
      const result = await run();
      // Straight back to the list: this view describes something that no longer exists.
      navigate('');
      dom.detailPanel.hidden = true;
      await reload();
      showHint(receipt(result));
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

/**
 * Erase this device's history. The id is spelled out in the form because it is the gate — this is
 * the one place in the console where a raw installation UUID is worth showing.
 */
function eraseDeviceSection(installation) {
  return eraseSection({
    heading: 'Erase this device',
    explain: 'Deletes every session and analysis from this install, and the device row itself. '
      + 'Its ingest key is kept, so erasing cannot re-open enrollment for it — and an app that is '
      + 'still installed will report again within seconds and come back as a device with no '
      + 'history. Any user attached to it is left alone; use the form below for that. This cannot '
      + 'be undone.',
    token: installation.id,
    label: 'Type the installation id to confirm erasure',
    run: () => eraseDevice(installation.id),
    receipt: (r) => `Erased device: ${r.deletedResults} results, ${r.deletedSessions} sessions. `
      + 'Its ingest key was kept.',
  });
}

/** Erase the person. Reaches every device they signed into, not just this one. */
function eraseUserSection(externalUserId) {
  return eraseSection({
    heading: 'Erase this user',
    explain: 'Deletes every result and session attributed to ' + externalUserId + ', on every '
      + 'device. Installations are detached, not deleted: an installation id belongs to an app '
      + 'install, not to a person, and a later anonymous session from it is not this user’s data. '
      + 'This cannot be undone.',
    token: externalUserId,
    label: 'Type the user id to confirm erasure',
    run: () => eraseUser(externalUserId),
    receipt: (r) => `Erased ${r.externalUserId}: ${r.deletedResults} results, `
      + `${r.deletedSessions} sessions, ${r.detachedInstallations} installations detached.`,
  });
}

// ------------------------------------------------------------------------------------------------
// Routing — the hash is the whole router, so a device page is linkable and Back works
// ------------------------------------------------------------------------------------------------

function navigate(route) {
  window.location.hash = route;
}

async function renderRoute() {
  const hash = window.location.hash.replace(/^#/, '');
  const [kind, ...rest] = hash.split('/');
  const id = decodeURIComponent(rest.join('/'));

  if (kind !== 'device' || !id) {
    dom.detailPanel.hidden = true;
    return;
  }

  dom.detailPanel.hidden = false;
  // Retitled before the fetch, so a failed load cannot leave the previous view's heading above an
  // empty panel — a stale title is how a dashboard tells a lie.
  dom.detailTitle.textContent = 'Device';
  clear(dom.detail);
  dom.detail.appendChild(node('p', 'empty', 'Loading…'));

  try {
    await showDevice(id);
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
    await Promise.all([loadStats(), loadDevices()]);
    clearError();
  } catch (error) {
    showError(error.message);
  }
  await renderRoute();
}

dom.refresh.addEventListener('click', () => reload());
dom.closeDetail.addEventListener('click', () => {
  dom.detailPanel.hidden = true;
  // Leaves history alone deliberately: Back still returns to whatever was open before.
  if (window.location.hash) navigate('');
});

window.addEventListener('hashchange', () => renderRoute());

// Nothing to type and nothing to connect: opening the URL is the whole interaction, so the page
// loads its data immediately.
reload();
