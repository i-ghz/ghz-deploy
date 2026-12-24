// The bar at the top of a page. On the list: a search field, "New project" and "add a site". In a project: the link to the site, how many
// people are online, and the period when the page has one. The picker brick gives its look (styles/picker.css).
import { T } from './words.js';
import { $, esc, n, state, currentProject } from './kit.js';
import { picker, bindPicker } from './bricks/picker.js';
import { icon } from './bricks/icon.js';
import { domainLink } from './blocks/deploys.js';
import { filterCards } from './blocks/projects.js';
import { periodLabel } from './period.js';

export const FEW = 6; // a list longer than this gets a search field
const today = () => new Date().toLocaleDateString('en-CA'); // YYYY-MM-DD in the browser's zone

/** Does this server take a new project from here? */
export const canImport = () => !!state.home?.can?.includes('new');

export const homeBar = () => `<div class="page-bar">
    ${state.home.projects.length > FEW ? `<input class="field search" type="search" id="find" aria-label="${T.projects.search}" placeholder="${T.projects.search}" value="${esc(state.find)}" autocomplete="off" spellcheck="false">` : ''}
    <div class="bar-end"><a class="pill" href="#new">${icon('plus')}${T.settings.add}</a>${canImport() ? `<a class="pill primary" href="#import">${icon('plus')}${T.import.title}</a>` : ''}</div>
  </div>`;

export const bindHomeBar = () => $('#find')?.addEventListener('input', (e) => ((state.find = e.target.value), filterCards()));

/** People online now, measured by analytics. Empty for a project it does not know. */
export const onlineNow = (p) => (p?.online == null ? '' : `<span class="dot"></span>${n(p.online)} ${T.online}`);

function periodPicker() {
  const periods = [
    ...Object.entries(T.periods).map(([value, label]) => ({ value, label })),
    ...(state.period === 'custom' ? [{ value: 'custom', label: periodLabel() }] : []),
  ];
  return `<div class="period">${picker({ id: 'period', value: state.period, options: periods, variant: 'pill', icon: 'calendar', label: T.period, width: 280, footer: dates })}</div>`;
}

export function projectBar() {
  const p = currentProject();
  return `<div class="page-bar">
    ${p.domain ? `<span class="site-link">${icon('globe')}${domainLink(p.domain)}${icon('external')}</span>` : ''}
    <span class="online">${onlineNow(p)}</span>
    ${state.page.period === false ? '' : periodPicker()}
  </div>`;
}

/** The "exact dates" part at the bottom of the period list. */
function dates(close) {
  const box = document.createElement('form');
  box.className = 'combo-footer';
  const max = today();
  box.innerHTML = `<strong class="small">${esc(T.customPeriod)}</strong>
    <div class="dates">
      <label>${esc(T.from)}<input class="field" type="date" name="from" max="${max}" value="${esc(state.from ?? '')}" required></label>
      <label>${esc(T.to)}<input class="field" type="date" name="to" max="${max}" value="${esc(state.to ?? max)}" required></label>
    </div>
    <button class="pill primary" type="submit">${esc(T.apply)}</button>`;
  box.addEventListener('submit', (e) => {
    e.preventDefault();
    let [from, to] = [box.from.value, box.to.value];
    if (!from || !to) return;
    if (from > to) [from, to] = [to, from];
    close();
    onDates?.({ period: 'custom', from, to });
  });
  return box;
}

let onDates;
export function bindPeriod(ui) {
  bindPicker('period', (period) => ui.go({ period }));
  onDates = ui.go;
}
