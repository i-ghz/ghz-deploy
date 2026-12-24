// A table from column definitions, so a block only says what to show:
//   { label, text: (row) => string }          text, escaped for you
//   { label, html: (row) => string }          markup you built (escape data yourself)
//   { label, ..., right: true }               right-aligned, tabular numbers
//   { label, ..., bar: (row) => 0..1 }        a bar behind the cell, as a share of the largest
//   { label, ..., title: (row) => string }    hover text
// Options: empty (message when there are no rows), rowAttrs(row) (attributes of each <tr>), scroll, head (false: no header row), records (labelled values on mobile).
import { esc } from '../kit.js';

export function table({ columns, rows, empty = '–', rowAttrs = () => '', scroll = true, head = true, records = false }) {
  const thead = !head ? '' : `<thead><tr>${columns.map((c) => `<th class="${c.right ? 'r' : ''} ${c.className ?? ''}">${esc(c.label)}</th>`).join('')}</tr></thead>`;
  const cell = (c, row) => {
    const content = c.html ? c.html(row) : esc(c.text ? c.text(row) : '');
    const cls = [c.right && 'r num', c.bar && 'bar', c.className].filter(Boolean).join(' ');
    const style = c.bar ? ` style="--w:${Math.max(0, Math.min(1, c.bar(row) || 0)) * 100}%"` : '';
    const title = c.title ? ` title="${esc(c.title(row))}"` : '';
    const label = records ? ` data-label="${esc(c.label)}"` : '';
    return `<td class="${cls}"${label}${style}${title}>${c.bar ? `<span>${content}</span>` : content}</td>`;
  };
  const body = rows.length
    ? rows.map((row) => `<tr ${rowAttrs(row)}>${columns.map((c) => cell(c, row)).join('')}</tr>`).join('')
    : `<tr><td colspan="${columns.length}" class="empty">${empty}</td></tr>`;
  const html = `<table class="${records ? 'records' : ''}">${thead}<tbody>${body}</tbody></table>`;
  return scroll ? `<div class="scroll">${html}</div>` : html;
}

/** Clickable rows: open(tr) on a click, Enter or Space. A link or a button inside a row keeps its own click. */
export const bindRowClicks = (selector, open) => document.querySelectorAll(selector).forEach((tr) => {
  tr.addEventListener('click', (e) => e.target.closest('a, button') || open(tr));
  tr.addEventListener('keydown', (e) => {
    if (e.target !== tr || (e.key !== 'Enter' && e.key !== ' ')) return;
    e.preventDefault();
    open(tr);
  });
});

/** Share of the largest value, for `bar`. */
export const shareOf = (rows, key) => {
  const max = Math.max(1, ...rows.map((r) => r[key] || 0));
  return (row) => (row[key] || 0) / max;
};
