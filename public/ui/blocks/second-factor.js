// The second factor of the password, in Settings: whether it is on, and the questions that turn it on or off. The server decides
// everything (lib/second-factor.mjs). The key and the recovery codes are in this page only while they are on screen.
import { T } from '../words.js';
import { $, esc, api, day, say, state } from '../kit.js';
import { custom } from '../custom.js';
import { card, note } from '../bricks/card.js';
import { ask } from '../bricks/dialog.js';
import { bindCopy, copyable } from '../bricks/copy.js';
import { qr } from '../bricks/qr.js';

const F = T.factor;
const send = (path, json) => api(`/api/second-factor/${path}`, { method: 'POST', json });
const line = (text) => `<p>${esc(text)}</p>`;
const passwordField = `<label class="block">${T.password}<input class="field" type="password" id="factor-password" autocomplete="current-password"></label>`;
const codeField = (label, more = '') => `<label class="block">${label}<input class="field" id="factor-code" inputmode="numeric" autocomplete="one-time-code" ${more}></label>`;
const typed = (what) => $(`#factor-${what}`).value;
const copyButton = (label) => `<button type="button" class="pill" data-copy aria-label="${esc(label)}">${T.copy}</button>`;

/** What the QR code holds: the key, and the two names the app shows. They are cut, so that it always fits. */
export function otpauth(key, name, host) {
  const cut = (text, most) => {
    let out = '';
    for (const c of text.replaceAll(':', ' ')) {
      if ((out + encodeURIComponent(c)).length > most) break;
      out += encodeURIComponent(c);
    }
    return out;
  };
  const issuer = cut(name, 40);
  return `otpauth://totp/${issuer}:${cut(host, 64)}?secret=${key}&issuer=${issuer}`;
}

/** Ask, with what can be copied. */
function askWithCopy(question) {
  const answer = ask(question);
  bindCopy();
  return answer;
}

/** The password, then the QR code and the first code, then the recovery codes. True once it is on. */
async function turnOn() {
  let password, key, codes;
  if (!(await ask({
    title: F.onTitle, body: line(F.passwordWhy) + passwordField, action: F.next,
    async run() {
      password = typed('password');
      ({ key } = await send('start', { password }));
    },
  }))) return false;
  if (!(await askWithCopy({
    title: F.scanTitle, action: F.turnOn,
    body: line(F.scan) + qr(otpauth(key, custom.name, location.hostname), F.picture)
      + `<div class="copy"><code>${key.match(/.{4}/g).map((part) => `<span>${part}</span>`).join('')}</code>${copyButton(F.copyKey)}</div>`
      + codeField(F.firstCode, 'autofocus') + `<p class="small muted">${F.closes}</p>`,
    run: async () => ({ codes } = await send('on', { password, code: typed('code') })),
  }))) return false;
  // Closed by mistake, they would be lost: shown until the person says they have them.
  while (!(await askWithCopy({ title: F.codesTitle, body: `${line(F.codesWhy)}<pre class="code">${codes.join('\n')}</pre>${copyButton(F.copyCodes)}`, action: F.kept, cancel: false, run() {} })));
  return true;
}

const turnOff = () => ask({
  title: F.offTitle, body: line(F.offBody) + passwordField + codeField(F.code), action: F.turnOff,
  run: () => send('off', { password: typed('password'), code: typed('code') }),
});

const status = (now) => {
  if (!now.on) return `<button type="button" class="pill" id="factor-turn">${F.turnOn}</button>`;
  if (!now.readable) return note(esc(F.unreadable), 'red') + copyable('node scripts/second-factor.mjs off');
  return line(`${F.since(day(now.since))} ${F.left(now.left)}`)
    + (now.wrong ? note(esc(`${F.wrong(now.wrong)}${now.held ? ` ${F.held}` : ''}`)) : '')
    + `<button type="button" class="pill" id="factor-turn">${F.turnOff}</button>`;
};

export const secondFactor = {
  id: 'second-factor',
  view: () => (state.login?.password ? card({ title: F.title, hint: F.hint, body: '<div class="factor" id="factor"></div>' }) : ''),
  async bind() {
    const box = $('#factor');
    if (!box) return;
    const draw = async () => {
      const now = await api('/api/second-factor').catch((e) => ({ problem: e.message }));
      if (!box.isConnected) return; // the page was left meanwhile
      if (now.problem) return void (box.innerHTML = `<div class="error">${esc(now.problem)}</div>`);
      state.login.code = now.on; // for the login page, after logging out
      box.innerHTML = status(now);
      bindCopy();
      $('#factor-turn')?.addEventListener('click', async () => {
        if (!(await (now.on ? turnOff() : turnOn()))) return;
        await draw();
        $('#factor-turn')?.focus();
        say(now.on ? F.isOff : F.isOn);
      });
    };
    await draw();
  },
};
