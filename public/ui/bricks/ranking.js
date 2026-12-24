// A ranked list in a card: what, a soft bar for its share, its number. It is a block, to put in a tab's list:
//
//   ranking({ id, size: 7, unit: 'Visitors', tabs: [{ key, label, rows: (d, site) => rows, empty? }], all?: (site) => Promise<d> })
//
// A row is { html, value, shown, title? }: `html` is markup you built (escape data yourself), `value` gives the bar and the
// order, `shown` is the text at the right. Past `size` rows, "Show all" opens the whole list, with a search when it is long;
// all(site) fetches it when the data of the page stops earlier.
//
// More, when a list needs it:
//   tab.columns: (d) => [{ label, more? }]   several numbers: `shown` is then a list, one text per column, null for nothing to say.
//                                            On a phone the ones with `more` go under the name.
//   tab.hide: (d) => true                    this tab has nothing to show on this site
//   tab.note: (d) => html                    a line under the list
import { T } from '../words.js';
import { esc, state } from '../kit.js';
import { empty } from './card.js';
import { openDrawer } from './drawer.js';

const LONG = 12; // rows: past that, a search field
function list(rows, columns) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  const row = (r, numbers) => `<li style="--w:${(r.value / max) * 100}%"${r.title ? ` title="${esc(r.title)}"` : ''}><span class="what">${r.html}</span>${numbers}</li>`;
  if (!columns) return `<ol class="ranked">${rows.map((r) => row(r, `<b class="num">${esc(r.shown)}</b>`)).join('')}</ol>`;
  const cell = (r, c, i) => `<span class="num ${r.shown[i] == null ? 'none' : ''}" data-label="${esc(c.label)}">${esc(r.shown[i] ?? '–')}</span>`;
  const cells = (r, more) => columns.map((c, i) => (!!c.more === more ? cell(r, c, i) : '')).join('');
  const sides = columns.some((c) => c.more);
  return `<div class="ranked-head" aria-hidden="true"><span></span>${columns.map((c) => `<span class="${c.more ? 'more' : ''}">${esc(c.label)}</span>`).join('')}</div>
    <ol class="ranked cols">${rows.map((r) => row(r, cells(r, false) + (sides ? `<span class="more">${cells(r, true)}</span>` : ''))).join('')}</ol>`;
}
const ranked = (rows) => rows.filter((r) => r.value > 0).sort((a, b) => b.value - a.value);

export function ranking({ id, size, unit, tabs, all, label }) {
  const chosen = (d) => {
    const shown = tabs.filter((t) => !t.hide?.(d));
    return { shown, open: shown.find((t) => t.key === state.chosen[id]) ?? shown[0] };
  };
  const view = (d, site) => {
    const { shown, open } = chosen(d);
    const rows = ranked(open.rows(d, site)), columns = open.columns?.(d), note = open.note?.(d);
    const tab = (t) => `<button role="tab" id="${id}-${t.key}" data-tab="${t.key}" aria-selected="${t === open}" tabindex="${t === open ? 0 : -1}">${t.label}</button>`;
    return `<section class="card ranking" data-ranking="${id}">
      <header>${shown.length > 1 ? `<div class="heads" role="tablist"${label ? ` aria-label="${esc(label)}"` : ''}>${shown.map(tab).join('')}</div>` : `<h2>${open.label}</h2>`}${columns ? '' : `<span class="unit">${unit}</span>`}</header>
      <div ${shown.length > 1 ? `role="tabpanel" aria-labelledby="${id}-${open.key}"` : ''}>${rows.length ? list(rows.slice(0, size), columns) : empty(open.empty ?? T.none)}</div>
      ${note ? `<p class="remarks">${note}</p>` : ''}
      ${rows.length > size ? `<button class="pill all" data-all aria-haspopup="dialog">${T.showAll}</button>` : ''}
    </section>`;
  };
  const bind = (d, site) => {
    const card = document.querySelector(`[data-ranking="${id}"]`);
    const choose = (key) => {
      state.chosen[id] = key;
      card.outerHTML = view(d, site);
      bind(d, site);
      document.getElementById(`${id}-${key}`).focus();
    };
    bindTabs(card, choose);
    card.querySelector('[data-all]')?.addEventListener('click', async () => {
      const { open } = chosen(d);
      await openDrawer(async () => {
        const whole = all ? await all(site) : d, rows = ranked(open.rows(whole, site)), columns = open.columns?.(whole);
        return `<header class="drawer-head"><div><h1>${open.label}</h1><div class="small muted">${T.rowsBy(rows.length, columns?.[0].label ?? unit)}</div></div><button class="pill" data-close>${T.close}</button></header>
          ${rows.length > LONG ? `<input class="field search" type="search" data-find aria-label="${T.searchPlaceholder}" placeholder="${T.searchPlaceholder}" autocomplete="off" spellcheck="false">` : ''}
          ${list(rows, columns)}<div class="empty hidden" data-nothing role="status">${T.noMatch}</div>`;
      }, T.close);
      const box = [...document.querySelectorAll('dialog.drawer')].at(-1);
      if (!box) return;
      box.querySelector('[data-find]')?.addEventListener('input', (e) => {
        const asked = e.target.value.trim().toLowerCase();
        let found = 0;
        for (const li of box.querySelectorAll('.ranked li')) {
          const fits = `${li.querySelector('.what').textContent} ${li.title}`.toLowerCase().includes(asked);
          li.classList.toggle('hidden', !fits), (found += fits ? 1 : 0);
        }
        box.querySelector('[data-nothing]').classList.toggle('hidden', found > 0);
      });
    });
  };
  return { id, view, bind };
}

/** Tabs inside a card: choose(key) on a click or with the arrows. */
export function bindTabs(root, choose) {
  const buttons = [...root.querySelectorAll('[role=tab]')];
  buttons.forEach((b, i) => {
    b.addEventListener('click', () => choose(b.dataset.tab));
    b.addEventListener('keydown', (e) => {
      const to = { ArrowRight: i + 1, ArrowLeft: i - 1 }[e.key];
      if (to != null) (e.preventDefault(), choose(buttons.at(to % buttons.length).dataset.tab));
    });
  });
}
