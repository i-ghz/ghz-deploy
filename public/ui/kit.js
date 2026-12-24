// Shared helpers: formatting, the API call, and the dashboard state.
import { T, LOCALE } from './words.js';

export const $ = (s, el = document) => el.querySelector(s);
export const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
export const nf = new Intl.NumberFormat(LOCALE);
export const n = (v) => (v == null ? '–' : nf.format(v));
export const pct = (v, digits = 0) => (v == null ? '–' : new Intl.NumberFormat(LOCALE, { style: 'percent', minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v));
export const dur = (ms) => {
  if (ms == null) return '–';
  const s = Math.round(ms / 1000);
  const two = (v) => String(v).padStart(2, '0');
  return s < 60 ? T.seconds(s) : s < 3600 ? T.minutes(Math.floor(s / 60), two(s % 60)) : T.hours(Math.floor(s / 3600), two(Math.floor(s / 60) % 60));
};
export const date = (ts, tz) => new Date(ts).toLocaleString(LOCALE, { timeZone: tz, day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
const since = new Intl.RelativeTimeFormat(LOCALE, { style: 'short' });
/** How long ago, in the largest unit that fits: "3 hr. ago". */
export const ago = (ts) => {
  if (ts == null) return '–';
  const s = Math.max(1, Math.round((Date.now() - ts) / 1000));
  const [unit, size] = [['year', 31_536_000], ['month', 2_592_000], ['day', 86_400], ['hour', 3600], ['minute', 60], ['second', 1]].find(([, size]) => s >= size);
  return since.format(-Math.floor(s / size), unit);
};
// Two texts that keep themselves up to date: tick(), called every second by the shell.
/** The time since then: "1 min 12 s". */
export const elapsed = (since) => (since == null ? '' : `<span class="num" data-since="${Number(since)}">${dur(Math.max(0, Date.now() - since))}</span>`);
/** The same as ago(). */
export const agoLive = (ts) => (ts == null ? '' : `<span data-ago="${Number(ts)}">${esc(ago(ts))}</span>`);
export function tick() {
  for (const el of document.querySelectorAll('[data-since]')) el.textContent = dur(Math.max(0, Date.now() - Number(el.dataset.since)));
  for (const el of document.querySelectorAll('[data-ago]')) if (el.textContent !== ago(Number(el.dataset.ago))) el.textContent = ago(Number(el.dataset.ago));
}
/** Say something that changed by itself to people who listen to the page. */
export const say = (message) => ($('#say').textContent = message);
export const day = (ts, tz) => new Date(ts).toLocaleDateString(LOCALE, { timeZone: tz, day: 'numeric', month: 'long', year: 'numeric' });
export const tag = (label, color = '') => `<span class="tag ${color}">${esc(label)}</span>`;
export const channelLabel = (c) => T.channel[c] ?? c;
export const countryNames = new Intl.DisplayNames([LOCALE], { type: 'region' });
export const country = (code) => {
  try {
    return code ? countryNames.of(code) : '–';
  } catch {
    return code;
  }
};

/** The flag of a country code, as text: two letters of the flag alphabet. */
export const flag = (code) => (/^[A-Z]{2}$/.test(code ?? '') ? String.fromCodePoint(...[...code].map((c) => 0x1f1a5 + c.charCodeAt(0))) : '');

// The shell sets this so a lost session sends you back to the login screen.
export const hooks = { loggedOut: () => {} };

/** `json`: what to send. `raw`: the answer itself, for its headers; "not changed" (304) is an answer too. */
export async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { 'content-type': 'application/json', ...opts.headers }, body: opts.json ? JSON.stringify(opts.json) : undefined })
    .catch((e) => {
      throw e.name === 'AbortError' ? e : new Error(T.noAnswer); // the browser's own words are for developers
    });
  if (res.status === 401 && !path.startsWith('/api/login')) {
    state.logged = false;
    hooks.loggedOut();
    throw new Error('401');
  }
  if (opts.raw && (res.ok || res.status === 304)) return res;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(body.error || res.statusText), { status: res.status, field: body.field });
  return body;
}

// What the dashboard knows. The view, the project, the tab and the period are in the address (./address.js).
//   view: 'home', 'server', 'login', 'new', 'import' or 'project'. project: the key of the open one, tab and item: what is open in it.
//   repo, request: what "New project" is about, once a repo is chosen, then once it is asked.
//   page: the tab on screen (./tabs/), null for "add a site". data: what it fetched.
//   sites: the analytics sites. home: GET /api/projects, where `can` lists what may be asked of the server. deploys: told by /api/me, this server has deployments to show.
//   chosen: the tab chosen in each card that has some. find: the search of the first page. versions: the filters of the versions of a project. allPreviews: the project whose previews are all shown.
export const state = { logged: false, deploys: false, sites: [], home: null, view: 'home', page: null, project: null, domain: '', repo: '', request: '', tab: '', item: '', period: '30d', data: null, chosen: {}, error: '', find: '', versions: {}, allPreviews: null };
/** The open project, as GET /api/projects lists it. A project that has a site since then is still found by its name. */
export const currentProject = () => state.home?.projects.find((p) => p.key === state.project || `@${p.project}` === state.project);
/** What blocks receive as `site`: the project's analytics site or, without one, its name and domain ({ id: null }). */
export const current = () => {
  const p = currentProject();
  return p && (state.sites.find((s) => s.id === p.site) ?? { id: null, project: p.project, name: p.name, domain: p.domain });
};
