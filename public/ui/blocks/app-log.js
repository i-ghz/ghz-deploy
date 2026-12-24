// What the app writes (tab "Runtime logs"), of production or of one preview, while someone looks at it. The page asks for it every
// 30 seconds (POST /api/requests): the server then writes the last lines in a file, and removes it when nobody asks any more. The page
// reads that file every two seconds, puts each new line at its place, and never touches the lines that are there: what someone selects or
// reads stays. The shell calls followApp() only while the page is visible, so nothing is asked for a page in the background.
import { T, LOCALE } from '../words.js';
import { $, esc, api, state } from '../kit.js';
import { card, empty, note } from '../bricks/card.js';
import { looksLikeError } from '../bricks/log.js';
import { picker, bindPicker } from '../bricks/picker.js';
import { appLogPath } from './deploys.js';

const L = T.appLog;
const ASK = 30_000;
const SLOW = 15_000; // without a first answer
const NEAR = 40; // pixels from the end that still count as the end
const MOST = 2000; // lines kept on the page. Twice as many for someone who reads higher up
const MANY = 10; // previews, before their list gets a search field
const WHY = "journalctl -u 'sites-requests*'";

/** The log on the page, or null. `rows`: its lines, `end`: is it followed, `answer`: what the server said last, `asked` and `since`: when it was asked. */
let known = null;
let again = false; // the page is drawn again around it
let query = '';

function start(project, preview, tz) {
  const box = Object.assign(document.createElement('div'), { className: 'log-box', id: 'app-log', tabIndex: 0 });
  box.setAttribute('role', 'region');
  box.setAttribute('aria-label', L.log);
  box.innerHTML = '<div class="log app-log"></div><div id="app-log-empty"></div>';
  const day = new Intl.DateTimeFormat(LOCALE, { timeZone: tz, day: 'numeric', month: 'short' }), time = new Intl.DateTimeFormat(LOCALE, { timeZone: tz, hourCycle: 'h23', hour: '2-digit', minute: '2-digit', second: '2-digit' });
  return { project, preview, day, time, box, list: $('.log', box), rows: [], end: true, top: 0, tag: '', answer: null, problem: '', asked: -Infinity, since: Date.now(), reading: false };
}

/** Which app the address asks for: { preview: '' } is production, null a preview that is gone. */
const opened = (p) => (!state.item || p.previews?.list.some((v) => v.name === state.item) ? { preview: state.item } : null);
/** What the frame of the log is made from: drawn again when it changes. */
const frameOf = ({ at, stale, project: p }) => JSON.stringify([at == null, stale, p?.name, p?.previews?.list.map((v) => v.name), p && !!opened(p)]);

/* The lines */

/** "14:03:22", with the day when it is not today. */
function timeOf(at, { day, time }) {
  const when = new Date(`${at.slice(0, 23)}Z`), of = day.format(when);
  return `${of === day.format(new Date()) ? '' : `${of} `}${time.format(when)}`;
}

function rowOf(line, k) {
  const el = document.createElement('div');
  el.className = `line${looksLikeError(line.text) ? ' bad' : ''}`;
  el.innerHTML = `<time datetime="${esc(line.at)}" title="${esc(line.at)}">${esc(timeOf(line.at, k))}</time>${line.copy ? `<b title="${esc(L.copyOne(line.copy))}">${esc(line.copy)}</b>` : ''}<div>${esc(line.text) || ' '}</div>`;
  return el;
}

const folded = (text) => text.toLowerCase();
const matches = (row) => !query || (!row.gap && folded(`${row.copy ?? ''} ${row.text}`).includes(folded(query)));

/** Puts a row at its place, from the end: that is where nearly all of them go. */
function put(k, row) {
  let i = k.rows.length;
  while (i && k.rows[i - 1].at > row.at) i -= 1;
  row.el.hidden = !matches(row);
  k.list.insertBefore(row.el, k.rows[i]?.el ?? null);
  k.rows.splice(i, 0, row);
}

/** The lines the server has now, put with the ones of the page. A line is known by its time and its copy: its text can change, when a value is hidden later. */
function merge(k, { lines, cut }) {
  const seen = new Map(), there = new Map(k.rows.map((row) => [row.key, row]));
  const now = lines.map((line) => {
    const name = `${line.at} ${line.copy ?? ''}`, nth = seen.get(name) ?? 0;
    seen.set(name, nth + 1);
    return { ...line, key: `${name} ${nth}` };
  });
  const fresh = now.filter((line) => !there.has(line.key));
  for (const line of now) {
    const row = there.get(line.key);
    if (!row || row.text === line.text) continue;
    const el = rowOf(line, k);
    row.el.replaceWith(el);
    Object.assign(row, { text: line.text, el });
    el.hidden = !matches(row);
  }
  if (cut && k.rows.length && fresh.length && fresh.length === now.length) {
    const el = Object.assign(document.createElement('div'), { className: 'line gap', textContent: L.missed });
    put(k, { key: `gap ${fresh[0].at}`, at: fresh[0].at, gap: true, el });
  }
  for (const line of fresh) put(k, { ...line, el: rowOf(line, k) });
  const most = k.end ? MOST : 2 * MOST;
  for (const row of k.rows.splice(0, Math.max(0, k.rows.length - most))) row.el.remove();
}

/** Runs `change`, then leaves the box where it was: at the end or, for someone who reads higher up, on the same line. */
function still(k, change) {
  const { box } = k, top = box.scrollTop;
  const first = k.end ? null : k.rows.find((row) => !row.el.hidden && row.el.offsetTop + row.el.offsetHeight > top)?.el;
  const before = first?.offsetTop;
  change();
  box.hidden = false; // it has no height while it is: tell() hides it again when it is empty
  if (k.end) box.scrollTop = box.scrollHeight;
  else if (first?.isConnected && !first.hidden) box.scrollTop = top + first.offsetTop - before;
  showEnd(k);
}
const showEnd = (k) => $('#app-log-end').toggleAttribute('hidden', k.end || k.box.scrollHeight <= k.box.clientHeight);

/* What is said about it */

function situation(k) {
  if (k.problem) return note(esc(k.problem), 'red');
  const d = k.answer, lines = k.rows.length > 0;
  if (d?.status === 'waiting' && d.message) return note(esc(d.message), 'red');
  if (!d || d.status === 'waiting') return Date.now() - k.since > SLOW ? note(esc(L.slow(WHY))) : `<div class="deploy-building"><span class="dot"></span><div>${L.waiting}</div></div>`;
  const copies = d.copies.some((c) => c.status !== 'running') ? `<p class="small muted">${esc(L.copies(d.copies.map((c) => L.copy[c.status](c.name)).join(', ')))}</p>` : '';
  return `${d.message ? note(esc(d.message), 'red') : ''}${d.status === 'running' ? `<div class="deploy-building"><span class="dot live"></span><div>${L.live}${lines ? ` <span class="muted small">${L.liveHint}</span>` : ''}</div></div>`
    : note(L.status[d.status](lines), { restarting: 'red', unknown: 'red', absent: 'plain' }[d.status])}${copies}`;
}

function tell(k) {
  const now = situation(k), el = $('#app-log-state');
  if (el.dataset.said !== now) (el.innerHTML = now, el.dataset.said = now); // read aloud when it changes, and not every two seconds
  const lines = k.rows.filter((row) => !row.gap), found = query ? lines.filter(matches).length : lines.length;
  $('#app-log-found').textContent = query ? L.found(found, lines.length) : '';
  const nothing = found ? '' : query && lines.length ? L.noMatch : k.answer?.lines && k.answer.status !== 'absent' && !k.answer.message ? (k.answer.status === 'running' ? L.nothing : L.nothingKept) : '';
  $('#app-log-empty').innerHTML = nothing && empty(nothing);
  k.box.hidden = !lines.length && !nothing;
}

/* Asking and reading */

async function read(k, site) {
  if (k.reading) return;
  k.reading = true;
  const here = () => known === k && k.box.isConnected;
  let answer = null, problem = '';
  try {
    if (performance.now() - k.asked > ASK) {
      await api('/api/requests', { method: 'POST', json: { kind: 'logs', project: k.project, preview: k.preview || null } });
      k.asked = performance.now();
    }
    const res = await api(appLogPath(site, k.preview), { raw: true, headers: k.tag ? { 'if-none-match': k.tag } : {} });
    if (res.status !== 304) [answer, k.tag] = [await res.json(), res.headers.get('etag') ?? ''];
  } catch (e) {
    problem = e.message;
  }
  k.reading = false;
  if (!here()) return; // another app was opened meanwhile, or another page
  k.problem = problem;
  if (answer) {
    if (answer.status === 'waiting' && k.answer?.status !== 'waiting') k.since = Date.now();
    if (answer.status === 'waiting' && k.answer?.lines) k.asked = -Infinity; // the server follows another log instead: ask at once
    k.answer = answer;
    if (answer.lines) still(k, () => merge(k, answer));
  }
  tell(k);
}

export const appLog = {
  id: 'app-log',
  view({ at, project: p }) {
    again = !!known?.box.isConnected;
    if (at == null || !p) return '';
    const app = opened(p), previews = p.previews?.list ?? [];
    const options = [{ value: '', label: T.deploys.production, hint: p.domain ?? '' }, ...previews.map((v) => ({ value: v.name, label: T.previews.one(v.name), hint: v.branch ?? '' }))];
    return card({
      title: previews.length || !app ? picker({ id: 'app', value: app ? app.preview : null, placeholder: T.previews.one(state.item), options, label: L.which, search: options.length > MANY, width: 360 }) : esc(p.domain ?? p.name),
      hint: L.hint,
      actions: app ? `<input type="search" class="field search" id="app-log-filter" value="${esc(query)}" placeholder="${L.filter}" aria-label="${L.filter}" autocomplete="off" spellcheck="false">` : '',
      body: !app ? empty(T.previews.gone) : `<div class="app-log-news"><div id="app-log-state" role="status"></div><div class="small muted num" id="app-log-found"></div></div>
        <div id="app-log-box"></div>
        <p class="center" id="app-log-end" hidden><button type="button" class="pill">${T.deploys.toTheEnd}</button></p>`,
    });
  },
  bind(d, site, ui) {
    const place = $('#app-log-box'), { project: p } = d;
    bindPicker('app', (item) => ui.go({ item }));
    if (!place) return void (known = null);
    const { preview } = opened(p);
    if (!again || known.project !== p.name || known.preview !== preview) {
      if (known?.project !== p.name) query = $('#app-log-filter').value = '';
      known = start(p.name, preview, site.timezone);
    } // else the same lines go in the new page
    const k = known, { box } = k, { top } = k;
    k.frame = frameOf(d);
    place.replaceWith(box);
    box.scrollTop = k.end ? box.scrollHeight : top;
    box.onscroll = () => {
      k.top = box.scrollTop;
      k.end = box.scrollHeight - box.scrollTop - box.clientHeight < NEAR;
      showEnd(k);
    };
    $('#app-log-end button').addEventListener('click', () => ((box.scrollTop = box.scrollHeight), box.focus({ preventScroll: true })));
    $('#app-log-filter').addEventListener('input', (e) => {
      query = e.target.value.trim();
      still(k, () => k.rows.forEach((row) => (row.el.hidden = !matches(row))));
      tell(k);
    });
    tell(k);
    showEnd(k);
    read(k, site);
  },
};

/** Is there a log on the page, that reads itself? */
export const following = () => !!known?.box.isConnected;
/** Every two seconds, sooner until the first answer, later when the server refused. */
export const appLogPace = () => (!following() || known.problem ? 4000 : known.answer?.lines ? 2000 : 1000);

/** Only the log moves. False when what is around it has changed, or when there is none on the page. */
export function followApp({ deploys }, before, site) {
  if (!following() || known.frame !== frameOf(deploys)) return false;
  read(known, site);
  return true;
}
