// A log as text: monospace, one row per line, long lines wrapped. Lines that look like errors stand out (class "bad").
import { esc } from '../kit.js';

const ERROR = /(^|[\s[("'])(?!onerror)(\w*error|fatal|failed|failure|exception|panic|cannot find|not found)s?\b|\berr!|exit(ed)?( with)?( code)?:? [1-9]/i;
const NO_ERROR = /\b(0|no|without) (\w+ )?(errors?|failed|failures?)\b/i;

export const looksLikeError = (line) => ERROR.test(line) && !NO_ERROR.test(line);

const rows = (text) => text.trimEnd().split(/\r?\n/);
const row = (line) => `<span class="${looksLikeError(line) ? 'bad' : ''}">${esc(line) || ' '}</span>`;

export const log = (text) => `<pre class="log">${rows(text).map(row).join('')}</pre>`;

/** The same log, longer: only what changed is drawn again, so what someone selected or reads stays. `pre`: the one on the page. */
export function growLog(pre, before, after) {
  const [old, now] = [rows(before), rows(after)];
  let same = 0;
  while (same < old.length && same < now.length && old[same] === now[same]) same++;
  while (pre.children.length > same) pre.lastElementChild.remove();
  pre.insertAdjacentHTML('beforeend', now.slice(same).map(row).join(''));
}
