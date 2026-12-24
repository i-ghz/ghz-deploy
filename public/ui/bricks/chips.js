// A list of short values typed one by one (the pages to leave out): Enter or a comma adds one, × removes it.
//
//   chips({ id, values, placeholder, label }) -> HTML        label: the accessible name of the field
//   readChips(id) -> ['/admin', '/account']
import { esc } from '../kit.js';
import { T } from '../words.js';
import { icon } from './icon.js';

const chip = (v) => `<span class="chip" data-value="${esc(v)}">${esc(v)}<button type="button" aria-label="${esc(T.remove)} ${esc(v)}">${icon('close')}</button></span>`;

export const chips = ({ id, values = [], placeholder = '', label = '' }) =>
  `<div class="chips" data-chips="${esc(id)}">${values.map(chip).join('')}<input type="text" placeholder="${esc(placeholder)}" ${label ? `aria-label="${esc(label)}"` : ''} spellcheck="false" autocomplete="off"></div>`;

export function readChips(root, id) {
  const box = root.querySelector(`[data-chips="${CSS.escape(id)}"]`);
  if (!box) return [];
  const typed = box.querySelector('input').value.trim();
  return [...box.querySelectorAll('.chip')].map((c) => c.dataset.value).concat(typed ? [typed] : []);
}

/** Wire every chips box inside root (call once after rendering). */
export function bindChips(root) {
  root.querySelectorAll('.chips:not([data-bound])').forEach((box) => {
    box.dataset.bound = '1';
    const input = box.querySelector('input');
    const add = () => {
      for (const v of input.value.split(',').map((x) => x.trim()).filter(Boolean)) {
        if (![...box.querySelectorAll('.chip')].some((c) => c.dataset.value === v)) input.insertAdjacentHTML('beforebegin', chip(v));
      }
      input.value = '';
    };
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ',') (e.preventDefault(), add());
      else if (e.key === 'Backspace' && !input.value) box.querySelector('.chip:last-of-type')?.remove();
    });
    input.addEventListener('blur', add);
    box.addEventListener('click', (e) => {
      const x = e.target.closest('.chip button');
      if (x) return x.parentElement.remove();
      if (e.target === box) input.focus();
    });
  });
}
