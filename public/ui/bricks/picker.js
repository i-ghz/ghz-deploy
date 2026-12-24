// A polished dropdown that replaces the browser's <select>: a button, then a list in a popover (a sheet from the
// bottom on a phone), with optional search, groups, a hint on each option, extra actions and a custom footer.
//
//   picker({ id, value, options, ... }) -> HTML      options: [{ value, label, hint?, group?, keywords?, image? }]
//   bindPicker(id, (value) => ...)                     after the HTML is on the page
//
// Options:
//   search: true          a search field on top (searches label, hint, value and keywords, accents ignored)
//   name: 'timezone'      also writes the value in a hidden input, so the picker works inside a <form>
//   variant: 'field'      looks like a text field ('field'), a pill button ('pill') or the project switcher ('switch')
//   icon: 'calendar'      an icon before the value (see icon.js). `image` of an option is HTML, before its label and before the value
//   actions: [{ value, label }]   entries under the list, set apart (e.g. "+ Measure a site")
//   footer: (close, choose) => element   anything at the bottom of the popover (e.g. a date range)
//   label: 'Time zone'    the accessible name of the button
import { esc } from '../kit.js';
import { T } from '../words.js';
import { icon } from './icon.js';

const pickers = new Map();
const fold = (s) => String(s ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

export function picker(cfg) {
  const { id, value, options, variant = 'field', name, label = '', placeholder = '–' } = cfg;
  pickers.set(id, cfg);
  const current = options.find((o) => o.value === value);
  return `<div class="combo combo-${variant}" data-picker="${esc(id)}">
    <button type="button" class="combo-button" aria-haspopup="listbox" aria-expanded="false" aria-label="${esc(label)}">
      ${current?.image ?? (cfg.icon ? icon(cfg.icon) : '')}<span class="combo-value">${esc(current?.label ?? (value || placeholder))}</span>${icon(variant === 'switch' ? 'updown' : 'chevron')}
    </button>
    ${name ? `<input type="hidden" name="${esc(name)}" value="${esc(value ?? '')}">` : ''}
  </div>`;
}

export function bindPicker(id, onChange = () => {}) {
  const root = document.querySelector(`[data-picker="${CSS.escape(id)}"]`);
  const cfg = pickers.get(id);
  if (!root || !cfg) return;
  const button = root.querySelector('.combo-button');
  button.addEventListener('click', () => (root.classList.contains('open') ? null : open(root, button, cfg, onChange)));
  button.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') (e.preventDefault(), open(root, button, cfg, onChange));
  });
}

let active = null; // the open popover, one at a time

function open(root, button, cfg, onChange) {
  active?.close();
  const phone = matchMedia('(max-width: 600px)').matches;
  const veil = phone ? document.body.appendChild(Object.assign(document.createElement('div'), { className: 'combo-veil' })) : null;
  const pop = document.body.appendChild(Object.assign(document.createElement('div'), { className: `combo-pop${phone ? ' sheet' : ''}` }));
  pop.setAttribute('role', 'dialog');
  pop.innerHTML = `
    ${cfg.search ? `<div class="combo-search">${icon('search')}<input type="search" placeholder="${esc(T.searchPlaceholder)}" aria-label="${esc(T.searchPlaceholder)}" autocomplete="off" spellcheck="false"></div>` : ''}
    <div class="combo-list" role="listbox" tabindex="-1" aria-label="${esc(cfg.label ?? '')}"></div>
    ${cfg.actions?.length ? `<div class="combo-actions">${cfg.actions.map((a) => `<button type="button" class="combo-action" data-value="${esc(a.value)}">${a.icon ? icon(a.icon) : ''}${esc(a.label)}</button>`).join('')}</div>` : ''}`;
  const list = pop.querySelector('.combo-list');
  const input = pop.querySelector('input');
  let shown = [];
  let index = -1;

  const draw = () => {
    const q = fold(input?.value).trim();
    shown = q ? cfg.options.filter((o) => fold(`${o.label} ${o.hint ?? ''} ${o.value} ${o.keywords ?? ''}`).includes(q)) : cfg.options;
    let group = null;
    list.innerHTML = shown.length
      ? shown.map((o, i) => {
          const head = o.group && o.group !== group ? `<div class="combo-group">${esc((group = o.group))}</div>` : '';
          return `${head}<button type="button" role="option" class="combo-option" data-i="${i}" aria-selected="${o.value === cfg.value}">
            ${o.image ?? ''}<span class="combo-label">${esc(o.label)}</span>${o.hint ? `<span class="combo-hint">${esc(o.hint)}</span>` : ''}${o.value === cfg.value ? icon('check') : ''}</button>`;
        }).join('')
      : `<div class="combo-empty">${esc(T.noMatch)}</div>`;
    index = Math.max(0, shown.findIndex((o) => o.value === cfg.value));
    mark(false);
  };
  const mark = (scroll = true) => {
    list.querySelectorAll('.combo-option').forEach((el) => el.classList.toggle('active', Number(el.dataset.i) === index));
    if (scroll) list.querySelector('.combo-option.active')?.scrollIntoView({ block: 'nearest' });
  };
  const choose = (value) => {
    cfg.value = value;
    const opt = cfg.options.find((o) => o.value === value);
    if (opt) root.querySelector('.combo-value').textContent = opt.label;
    const hidden = root.querySelector('input[type=hidden]');
    if (hidden) hidden.value = value;
    close();
    onChange(value);
  };
  const place = () => {
    if (phone) return;
    const r = button.getBoundingClientRect();
    const width = Math.max(r.width, cfg.width ?? 260);
    pop.style.width = `${Math.min(width, innerWidth - 16)}px`;
    pop.style.left = `${Math.max(8, Math.min(r.left, innerWidth - width - 8))}px`;
    const below = innerHeight - r.bottom - 12;
    const above = r.top - 12;
    const up = below < 260 && above > below;
    pop.style.maxHeight = `${Math.min(420, up ? above : below)}px`;
    pop.style.top = up ? '' : `${r.bottom + 6}px`;
    pop.style.bottom = up ? `${innerHeight - r.top + 6}px` : '';
  };
  const outside = (e) => !pop.contains(e.target) && !root.contains(e.target) && close();
  const onKey = (e) => {
    if (e.key === 'Escape') return e.preventDefault(), close(), button.focus();
    if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && !e.target.closest('.combo-footer')) {
      e.preventDefault();
      index = Math.max(0, Math.min(shown.length - 1, index + (e.key === 'ArrowDown' ? 1 : -1)));
      return mark();
    }
    if (e.key === 'Enter' && e.target.closest('.combo-search, .combo-list') && shown[index]) (e.preventDefault(), choose(shown[index].value));
  };
  function close() {
    pop.remove();
    veil?.remove();
    root.classList.remove('open');
    button.setAttribute('aria-expanded', 'false');
    removeEventListener('pointerdown', outside, true);
    removeEventListener('keydown', onKey, true);
    removeEventListener('resize', place);
    removeEventListener('scroll', place, true);
    if (active?.pop === pop) active = null;
  }

  list.addEventListener('click', (e) => {
    const el = e.target.closest('.combo-option');
    if (el) choose(shown[Number(el.dataset.i)].value);
  });
  pop.querySelectorAll('.combo-action').forEach((b) => b.addEventListener('click', () => (close(), onChange(b.dataset.value))));
  input?.addEventListener('input', draw);
  if (cfg.footer) pop.appendChild(cfg.footer(close, choose));
  veil?.addEventListener('click', close);

  draw();
  root.classList.add('open');
  button.setAttribute('aria-expanded', 'true');
  place();
  mark();
  addEventListener('pointerdown', outside, true);
  addEventListener('keydown', onKey, true);
  addEventListener('resize', place);
  addEventListener('scroll', place, true);
  (input ?? list).focus({ preventScroll: true });
  active = { pop, close };
}
