// The frame around every page. On the left, the sidebar: the way home, a search, the sections of the open project.
// On top, which project is open (and the list of the others) and the title of the page. On a phone the sidebar is a menu.
import { custom } from './custom.js';
import { WORDMARK } from './logo.js';
import { T } from './words.js';
import { $, esc, state, currentProject } from './kit.js';
import { addressOf } from './address.js';
import { tabs, allowed } from './tabs/index.js';
import { picker, bindPicker } from './bricks/picker.js';
import { icon } from './bricks/icon.js';
import { siteIcon } from './bricks/site-icon.js';
import { mode, setMode } from './theme.js';
import { FEW, canImport } from './context.js';

const F = T.frame;
const themeButton = () => `${icon(mode() === 'dark' ? 'sun' : 'moon')}${mode() === 'dark' ? F.light : F.dark}`;

/** The logo and the name, in the sidebar and on the login page. */
export const brand = () => `<span class="brand">${custom.logo ? `<img src="${esc(custom.logo)}" alt="">${esc(custom.name)}` : WORDMARK}</span>`;

const item = ({ href, name, image, label, hint = '', current = false }) =>
  `<a href="${esc(href)}" ${current ? 'aria-current="page"' : ''}>${image ?? icon(name)}<span>${esc(label)}</span>${hint ? `<small>${esc(hint)}</small>` : ''}</a>`;

/** The sections of the open project, in groups. The project keeps its period from one section to the next. */
const sections = () => tabs().map((group) => group.map((t) => ({ href: addressOf({ ...state, tab: t.key, item: '' }), name: t.key, label: t.label, current: state.page === t })));

/** The pages that belong to no project. */
const general = () => [
  { href: '#', name: 'home', label: T.projects.title, current: state.view === 'home' },
  ...(state.home.server && allowed('server') ? [{ href: '#server', name: 'server', label: T.tabs.server, current: state.view === 'server' }] : []),
  ...(canImport() ? [{ href: '#import', name: 'project', label: T.import.title, current: state.view === 'import' }] : []),
  { href: '#new', name: 'plus', label: T.settings.add, current: state.view === 'new' },
  { href: '#login', name: 'settings', label: T.login.title, current: state.view === 'login' },
];

/** What the sidebar lists: the sections or, once something is typed, the sections and projects that match. */
function links(typed = '') {
  const wanted = typed.trim().toLowerCase();
  const here = currentProject() ? sections() : [general()];
  if (!wanted) return here.map((group) => group.map(item).join('')).join('<hr>');
  const projects = state.home.projects.map((p) => ({ href: addressOf({ project: p.key }), image: siteIcon(p), label: p.name, hint: p.domain && p.domain !== p.name ? p.domain : '' }));
  const found = [...here.flat(), ...projects].filter((x) => `${x.label} ${x.hint ?? ''}`.toLowerCase().includes(wanted));
  return found.map((x) => item({ ...x, current: false })).join('') || `<p class="muted">${T.noMatch}</p>`;
}

let drawn = '';
const draw = (typed) => (drawn = links(typed));
/** After the lists were fetched again: a section can have its first data. Left alone when nothing changed, to keep the focus. */
export function refreshSections() {
  const typed = $('#side-find')?.value;
  if (typed != null && links(typed) !== drawn) $('#sections').innerHTML = draw(typed);
}

export function sidebar() {
  return `<aside class="side" id="side">
    <div class="side-head"><a href="#">${brand()}</a><button class="ghost" id="menu-close" aria-label="${F.close}">${icon('close')}</button></div>
    <label class="side-find">${icon('search')}<input type="search" id="side-find" placeholder="${F.find}" aria-label="${F.findLabel}" autocomplete="off" spellcheck="false"><kbd>F</kbd></label>
    ${currentProject() ? `<a class="side-back" href="#">${icon('back')}${T.projects.all}</a>` : ''}
    <nav id="sections" aria-label="${F.sections}">${draw()}</nav>
    <div class="side-foot">
      <button id="theme">${themeButton()}</button>
      <button id="logout">${icon('exit')}${T.logout}</button>
      <div class="error small" id="logout-problem" role="alert"></div>
    </div>
  </aside><div class="side-veil" id="menu-veil"></div>`;
}

export function topBar(title) {
  const p = currentProject();
  const projects = state.home.projects.map((x) => ({ value: x.key, image: siteIcon(x), label: x.name, hint: x.domain && x.domain !== x.name ? x.domain : '' }));
  return `<header class="top">
    <button class="ghost" id="menu-open" aria-label="${F.menu}" aria-controls="side" aria-expanded="false">${icon('menu')}</button>
    ${projects.length ? picker({ id: 'project', value: p?.key, options: projects, variant: 'switch', label: F.switch, placeholder: T.projects.all, search: projects.length > FEW, width: 300, actions: [{ value: '', label: T.projects.all, icon: 'home' }, ...(canImport() ? [{ value: 'import', label: T.import.title, icon: 'project' }] : []), { value: 'new', label: T.settings.add, icon: 'plus' }] }) : ''}
    <h1>${esc(title)}</h1>
  </header>`;
}

/** Open or close the menu of the phone. The class stays on <html>, so a page that is drawn again keeps it. */
export function menu(open) {
  document.documentElement.classList.toggle('menu', open);
  $('.screen')?.toggleAttribute('inert', open);
  $('#menu-open')?.setAttribute('aria-expanded', String(open));
}

export function bindFrame({ go, logout }) {
  bindPicker('project', (key) => (key === 'new' || key === 'import' ? (location.hash = `#${key}`) : key ? go({ project: key, item: '' }) : go()));
  $('#menu-open').addEventListener('click', () => (menu(true), $('#menu-close').focus()));
  for (const id of ['#menu-close', '#menu-veil']) $(id).addEventListener('click', () => (menu(false), $('#menu-open').focus()));
  $('#theme').addEventListener('click', () => (setMode(mode() === 'dark' ? 'light' : 'dark'), ($('#theme').innerHTML = themeButton())));
  $('#logout').addEventListener('click', logout);
  const find = $('#side-find');
  find.addEventListener('input', () => ($('#sections').innerHTML = draw(find.value)));
  find.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && find.value.trim()) $('#sections a')?.click();
    if (e.key === 'Escape' && find.value) (e.stopPropagation(), (find.value = ''), find.dispatchEvent(new Event('input')));
  });
  // The section that is already open: nothing to load, only the menu to close.
  $('#sections').addEventListener('click', (e) => e.target.closest('a') && menu(false));
}

// The window got wide while the menu was open: the sidebar is in its place, nothing to close.
matchMedia('(min-width: 901px)').addEventListener('change', (e) => e.matches && menu(false));

addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && document.documentElement.classList.contains('menu')) return menu(false), $('#menu-open')?.focus();
  const typing = e.target.closest?.('input, textarea, select, [contenteditable], dialog, .combo-pop');
  if (e.key.toLowerCase() !== 'f' || e.metaKey || e.ctrlKey || e.altKey || typing || !$('#side-find')) return;
  e.preventDefault();
  if (getComputedStyle($('#menu-open')).display !== 'none') menu(true);
  $('#side-find').focus();
});
