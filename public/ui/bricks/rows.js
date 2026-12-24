// An editable list of rows: add, remove and reorder, one text field per column.
//
//   rows({ id, items, columns, add, empty }) -> HTML
//   bindRows(root, id)                         after the HTML is on the page
//   readRows(root, id) -> items
//
// A column: { key, label, placeholder? }
import { esc } from '../kit.js';
import { T } from '../words.js';
import { icon } from './icon.js';

const lists = new Map();

function row(cfg, item) {
  const field = (c) => `<input class="field" name="${esc(c.key)}" value="${esc(item[c.key] ?? '')}" placeholder="${esc(c.placeholder ?? '')}" spellcheck="false">`;
  return `<div class="row-item">
    <div class="row-fields">${cfg.columns.map((c) => `<label class="row-field"><span>${esc(c.label)}</span>${field(c)}</label>`).join('')}</div>
    <div class="row-tools">
      <button type="button" data-move="-1" aria-label="${esc(T.moveUp)}" title="${esc(T.moveUp)}">${icon('up')}</button>
      <button type="button" data-move="1" aria-label="${esc(T.moveDown)}" title="${esc(T.moveDown)}">${icon('down')}</button>
      <button type="button" data-remove aria-label="${esc(T.remove)}" title="${esc(T.remove)}">${icon('close')}</button>
    </div>
  </div>`;
}

export function rows(cfg) {
  lists.set(cfg.id, cfg);
  return `<div class="rows" data-rows="${esc(cfg.id)}">
    <div class="rows-list">${cfg.items.map((it) => row(cfg, it)).join('')}</div>
    <p class="rows-empty small muted">${esc(cfg.empty ?? '')}</p>
    <button type="button" class="pill rows-add">${icon('plus')}${esc(cfg.add ?? T.add)}</button>
  </div>`;
}

export function bindRows(root, id) {
  const box = root.querySelector(`[data-rows="${CSS.escape(id)}"]`);
  const cfg = lists.get(id);
  if (!box || !cfg) return;
  const list = box.querySelector('.rows-list');
  box.querySelector('.rows-add').addEventListener('click', () => {
    list.insertAdjacentHTML('beforeend', row(cfg, {}));
    list.lastElementChild.querySelector('input').focus();
  });
  list.addEventListener('click', (e) => {
    const el = e.target.closest('.row-item');
    if (!el) return;
    if (e.target.closest('[data-remove]')) return el.remove();
    const move = e.target.closest('[data-move]');
    if (move) {
      const to = move.dataset.move === '-1' ? el.previousElementSibling : el.nextElementSibling?.nextElementSibling;
      if (move.dataset.move === '-1' && !to) return;
      list.insertBefore(el, to ?? null);
    }
  });
}

export function readRows(root, id) {
  const cfg = lists.get(id);
  const box = root.querySelector(`[data-rows="${CSS.escape(id)}"]`);
  if (!cfg || !box) return [];
  return [...box.querySelectorAll('.row-item')].map((el) =>
    Object.fromEntries(cfg.columns.map((c) => [c.key, el.querySelector(`[name="${CSS.escape(c.key)}"]`).value.trim()])));
}
