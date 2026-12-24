// A question inside the page, before something that visitors will notice. The native dialog keeps the focus inside, closes
// on Escape and gives the focus back to the button that opened it. The page under it is not drawn again meanwhile.
//
//   if (await ask({ title, body, action, run })) …     true once run() has worked, false when the person said no
//
// Closed while run() is under way (the browser went back, or a second Escape), the answer waits for its end: what was asked of the
// server is done all the same.
// title, body and action are HTML: pass what comes from data through esc(). When run() fails, its message is shown and the
// question stays, to try again: what was typed last is selected. Enter in a field of the body answers yes. `cancel: false` leaves out
// the button that says no, when there is only something to read: Escape still closes it, and the answer is then false.
import { T } from '../words.js';
import { esc } from '../kit.js';

export function ask({ title, body, action, run, cancel = true }) {
  const box = document.body.appendChild(document.createElement('dialog'));
  box.className = 'dialog';
  box.setAttribute('aria-labelledby', 'ask-title');
  box.innerHTML = `<h2 id="ask-title">${title}</h2><div class="ask">${body}</div><div class="error" role="alert"></div>
    <div class="answers"><button type="button" class="pill ${cancel ? '' : 'hidden'}" data-no>${T.cancel}</button><button type="button" class="pill primary" data-yes>${action}</button></div>`;
  const [no, yes, problem] = ['[data-no]', '[data-yes]', '.error'].map((s) => box.querySelector(s));
  const close = () => box.close();
  let sending = false, worked = false, asked;
  const send = (on) => {
    sending = on;
    no.disabled = on;
    yes.setAttribute('aria-disabled', String(on));
    yes.innerHTML = on ? esc(T.sending) : action;
  };
  const answer = async () => {
    problem.textContent = '';
    send(true);
    try {
      await run();
      worked = true;
      close();
    } catch (e) {
      send(false);
      if (e.message === '401') return close(); // the login page is behind
      problem.textContent = e.message;
      [...box.querySelectorAll('input')].at(-1)?.select();
    }
  };
  yes.addEventListener('click', () => sending || (asked = answer()));
  no.addEventListener('click', close);
  // Not when the key is kept down since the question before, nor when it ends a word in an input method.
  box.addEventListener('keydown', (e) => e.key === 'Enter' && !e.repeat && !e.isComposing && e.target.matches('input') && yes.click());
  box.addEventListener('cancel', (e) => sending && e.preventDefault());
  box.addEventListener('click', (e) => {
    const r = box.getBoundingClientRect();
    const outside = e.target === box && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom);
    if (outside && !sending) close();
  });
  addEventListener('hashchange', close); // the browser went back: the question is about another page
  box.showModal();
  return new Promise((done) => box.addEventListener('close', async () => {
    removeEventListener('hashchange', close);
    box.remove();
    await asked;
    done(worked);
  }));
}
