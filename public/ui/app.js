// The shell of the dashboard: login, which page the address asks for, loading. No framework, no build step.
// Around the page, the sidebar and the top bar (./frame.js). A page is a tab (./tabs/): a list of blocks (./blocks/) built
// from bricks (./bricks/). Words are in ./words.js, the look in /themes/.
import { custom } from './custom.js';
import { T } from './words.js';
import { $, esc, api, state, current, currentProject, hooks, tick } from './kit.js';
import { parseAddress, addressOf } from './address.js';
import { tab, tabs } from './tabs/index.js';
import home from './tabs/home.js';
import importPage from './tabs/import.js';
import login from './tabs/login.js';
import server from './tabs/server.js';
import { renderBlocks } from './bricks/layout.js';
import { addSiteForm, bindAddSite } from './blocks/settings.js';
import { watchIcons } from './bricks/site-icon.js';
import { brand, sidebar, topBar, bindFrame, menu, refreshSections } from './frame.js';
import { homeBar, bindHomeBar, projectBar, bindPeriod, onlineNow } from './context.js';
import { periodQuery } from './period.js';
import { startTheme } from './theme.js';

// What a block or a bar can ask of the shell.
const ui = {
  render: () => render(),
  rerender: () => renderView(),
  /** Read the page again now, without waiting for its turn, and draw what changed. */
  refresh: () => refresh(),
  /** Open a page: ui.go({ tab: 'settings' }) stays in the project, ui.go({ project }) opens another one, ui.go() the list. */
  go(view) {
    const address = view ? addressOf({ ...state, ...view }) : '#';
    if (location.hash === address) open();
    else location.hash = address; // then 'hashchange' calls open()
  },
  /** Fetch the sites and the projects again, after a change. */
  async refreshLists() {
    [state.sites] = await Promise.all([api('/api/sites'), fetchHome()]);
  },
  /** The server ends the session. If it did not answer, the session is still open: that is said, and the page stays. */
  async logout({ everywhere = false } = {}) {
    try {
      await api(everywhere ? '/api/logout/everywhere' : '/api/logout', { method: 'POST' });
    } catch (e) {
      if (e.message !== '401' && everywhere) throw e; // said where it was asked
      if (e.message !== '401') return void ($('#logout-problem').textContent = T.logoutFailed);
    }
    location.reload(); // the lines of a log, a search, a form: nothing that was read or typed stays in memory
  },
};

/** The session is over. What it showed does not stay, an open list neither, and what was still being asked does not come back. */
function leave() {
  latestRequest += 1;
  asking.abort();
  clearTimeout(refreshTimer);
  document.querySelectorAll('dialog').forEach((box) => box.close());
  Object.assign(state, { logged: false, sites: [], home: null, data: null, find: '' });
  render();
}
hooks.loggedOut = leave;

let homeAt = -Infinity;
async function fetchHome(signal) {
  state.home = await api('/api/projects', { signal });
  homeAt = performance.now();
  return state.home;
}

/** Show what the address asks for. */
async function open() {
  if (!state.logged) return;
  const asked = parseAddress(location.hash);
  const before = state.page;
  Object.assign(state, { view: asked.view, project: asked.project ?? null, tab: '', item: asked.item ?? '', domain: asked.domain ?? '', repo: asked.repo ?? '', request: asked.request ?? '' });
  if (asked.period) Object.assign(state, { period: asked.period, from: asked.from, to: asked.to });
  if (state.view === 'project') {
    // Added since this page was opened, or its section has: the log of a first build, for instance.
    if (!currentProject() || (asked.tab && !tabs().flat().some((t) => t.key === asked.tab))) await ui.refreshLists().catch(() => {});
    const p = currentProject();
    if (!p) return ui.go();
    state.page = tab(asked.tab);
    Object.assign(state, { project: p.key, tab: state.page.key });
    history.replaceState(null, '', addressOf(state));
  } else state.page = { home, server, login, import: importPage }[state.view] ?? null;
  if (state.page !== before) scrollTo(0, 0);
  menu(false);
  load();
}

function render() {
  const root = $('#app');
  if (!state.logged) return renderLogin(root);
  const { page } = state;
  const title = page?.label ?? T.settings.add;
  document.title = [title, currentProject()?.name, custom.name].filter(Boolean).join(' · ');
  const bar = state.view === 'home' ? homeBar() : state.view === 'project' ? projectBar() : '';
  root.innerHTML = `${sidebar()}<div class="screen">${topBar(title)}<div class="offline" id="offline" role="status"></div>
    <main>${bar}<div id="view"></div></main></div>`;
  bindFrame(ui);
  if (state.view === 'home') bindHomeBar();
  if (state.view === 'project') bindPeriod(ui);
  renderView();
}

const GITHUB_MARK = '<svg viewBox="0 0 16 16" width="16" height="16" fill="currentColor" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59 .4 .07 .55-.17 .55-.38 0-.19-.01-.82-.01-1.49-2.01 .37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53 .63-.01 1.08 .58 1.23 .82 .72 1.21 1.87 .87 2.33 .66 .07-.52 .28-.87 .51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87 .31-1.59 .82-2.15-.08-.2-.36-1.02 .08-2.12 0 0 .67-.21 2.2 .82 .64-.18 1.32-.27 2-.27s1.36 .09 2 .27c1.53-1.04 2.2-.82 2.2-.82 .44 1.1 .16 1.92 .08 2.12 .51 .56 .82 1.27 .82 2.15 0 3.07-1.87 3.75-3.65 3.95 .29 .25 .54 .73 .54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21 .15 .46 .55 .38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z"/></svg>';
function renderLogin(root) {
  document.title = custom.name;
  const { github, password, code } = state.login ?? { password: true }; // unknown when the server did not answer
  const asked = new URLSearchParams(location.search).get('login'); // back from GitHub without a session
  const problem = { refused: T.login.refused, failed: T.login.failed }[asked] ?? (github || password ? '' : T.login.off);
  if (asked) history.replaceState(null, '', location.pathname + location.hash);
  const form = `<form id="login">
    <label class="block">${T.password}<input class="field" type="password" name="password" autocomplete="current-password" ${github ? '' : 'autofocus'} required></label>
    <label class="block ${code ? '' : 'hidden'}" id="code">${T.login.code}<input class="field" name="code" inputmode="numeric" autocomplete="one-time-code" ${code ? 'required' : ''}><span class="small muted">${T.login.codeHint}</span></label>
    <button class="pill ${github ? '' : 'primary'}" type="submit">${T.enter}</button>
  </form>`;
  root.innerHTML = `<div class="login"><div class="card">
    ${brand()}
    <div class="error" id="err" role="alert">${problem}</div>
    ${github ? `<a class="pill primary" href="/api/login/github">${GITHUB_MARK}${T.login.github}</a>` : ''}
    ${password ? (github ? `<details><summary>${T.login.usePassword}</summary>${form}</details>` : form) : ''}
  </div></div>`;
  $('#login')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const { password: typed, code: second } = e.target.elements;
    try {
      await api('/api/login', { method: 'POST', json: { password: typed.value, code: second.value } });
      await boot();
    } catch (err) {
      $('#err').textContent = err.message;
      if (err.field !== 'code') return;
      $('#code').classList.remove('hidden'); // the second factor may have been turned on since this page was opened
      second.required = true;
      second.select();
    }
  });
}

/** What the page shows: one answer, or { name: answer } when it asks for several. */
async function fetchPage(data = state.page.data) {
  const { signal } = asking, paths = data(current(), periodQuery(), currentProject());
  if (typeof paths !== 'string') return Object.fromEntries(await Promise.all(Object.entries(paths).map(async ([name, path]) => [name, await api(path, { signal })])));
  // The list of projects was fetched a moment ago, to know which one to open: not twice.
  if (paths === '/api/projects') return performance.now() - homeAt < 2000 ? state.home : fetchHome(signal);
  return api(paths, { signal });
}

let latestRequest = 0, asking = new AbortController(), wholeAt = 0, shownFor = '';
const waiting = (yes) => $('#view')?.setAttribute('aria-busy', yes);
const refocus = (id) => id && document.getElementById(id)?.focus({ preventScroll: true });
async function load() {
  const request = ++latestRequest;
  asking.abort(); // what the page before still waits for
  asking = new AbortController();
  clearTimeout(refreshTimer);
  // Another period of the page on screen: what it shows stays, dimmed, until the answer comes.
  const same = state.page && state.page.period !== false && state.data && !state.error && shownFor === `${state.project}/${state.tab}`, focused = same && document.activeElement?.id;
  state.data = state.page === home ? state.home : same ? state.data : null; // the list is known already: shown at once, then fetched again
  state.error = '';
  state.shown = 0; // rows shown in a long list: 0 is the block's own first page
  shownFor = `${state.project}/${state.tab}`;
  render();
  if (same) waiting(true), refocus(focused);
  if (!state.page) return;
  try {
    const data = await fetchPage();
    if (request !== latestRequest) return;
    state.data = data;
    wholeAt = performance.now();
  } catch (e) {
    if (request !== latestRequest || e.message === '401') return;
    state.error = T.error(e.message);
  }
  // Only the page: what is being typed or opened in the frame stays.
  redraw();
  waiting(false);
  refreshSections();
  scheduleRefresh();
}

// A page with refresh(data) is fetched again by itself. Only its blocks are redrawn, so it keeps its scroll position.
let refreshTimer;
function scheduleRefresh() {
  clearTimeout(refreshTimer);
  const ms = state.data && state.page?.refresh?.(state.data);
  if (ms) refreshTimer = setTimeout(refresh, ms);
}
async function refresh() {
  clearTimeout(refreshTimer);
  const request = latestRequest;
  const sameScreen = () => state.logged && request === latestRequest;
  // Nobody is looking, or a drawer or a list is open: leave the page as it is and try again later.
  const free = () => !document.hidden && !$('dialog[open], .combo-pop');
  if (!sameScreen()) return;
  if (free()) {
    // A page can name what moves fast in it (`live`): the rest is asked once a minute.
    const { live } = state.page, whole = !live || performance.now() - wholeAt > 60_000;
    const data = await fetchPage(whole ? undefined : live).catch(() => null); // failed: keep what is shown
    if (!sameScreen()) return;
    $('#offline').textContent = data ? '' : T.offline;
    if (data && whole) wholeAt = performance.now();
    if (data && free()) {
      const before = state.data;
      state.data = whole ? data : { ...before, ...data };
      if (!before || !state.page.update?.(state.data, before, current())) redraw();
    }
  }
  scheduleRefresh();
}

/** The blocks again, and the focus where it was. */
function redraw() {
  const focused = document.activeElement?.id;
  renderView();
  refocus(focused);
}

/** What is under the bar: the form to add a site, the blocks of the page, or why there is nothing yet. */
function renderView() {
  if (!state.page) return ($('#view').innerHTML = addSiteForm()), bindAddSite(ui);
  if (state.error || !state.data) {
    $('#view').innerHTML = `<div class="card empty"><p>${esc(state.error || '…')}</p>${state.error ? `<p><button type="button" class="pill" id="retry">${T.tryAgain}</button></p>` : ''}</div>`;
    return void $('#retry')?.addEventListener('click', open);
  }
  const { blocks } = state.page;
  const site = current();
  $('#view').innerHTML = renderBlocks(blocks, state.data, site);
  for (const b of blocks) b.bind?.(state.data, site, ui);
}

async function boot() {
  const me = await fetch('/api/me').then((r) => r.json()).catch(() => ({}));
  state.logged = !!me.loggedIn;
  state.login = me.login;
  state.deploys = !!me.deploys;
  if (!state.logged) return render();
  await ui.refreshLists();
  await open();
}

addEventListener('hashchange', open);
watchIcons();
let resizeTimer;
addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => state.data && !state.error && state.page?.blocks.forEach((b) => b.resize?.(state.data, current())), 150);
});
setInterval(async () => {
  if (!state.logged || document.hidden || state.view !== 'project') return;
  await fetchHome(asking.signal).catch(() => {});
  if (!state.logged) return;
  refreshSections();
  if ($('.page-bar .online') && currentProject()) $('.page-bar .online').innerHTML = onlineNow(currentProject());
}, 60_000);
setInterval(() => document.hidden || tick(), 1000);
// Back on this page: what moves on it is read at once.
document.addEventListener('visibilitychange', () => !document.hidden && state.logged && state.data && state.page?.refresh?.(state.data) && refresh());
startTheme();
boot();
