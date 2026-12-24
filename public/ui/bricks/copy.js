// A command or a domain, with a button that copies it.
//   copyable('sudo sites start shop') -> HTML, then bindCopy() once it is on the page
import { T } from '../words.js';
import { esc, say } from '../kit.js';

export const copyable = (text) => `<div class="copy"><code>${esc(text)}</code><button type="button" class="pill" data-copy aria-label="${esc(T.copyThis(text))}">${T.copy}</button></div>`;

export const bindCopy = () => document.querySelectorAll('[data-copy]').forEach((button) => button.addEventListener('click', async () => {
  const code = button.previousElementSibling;
  try {
    await navigator.clipboard.writeText(code.textContent);
    button.textContent = T.copied;
  } catch {
    // Browsers only copy on HTTPS or on this machine: the text is selected, ready for the keyboard.
    getSelection().selectAllChildren(code);
    button.textContent = T.copyByHand;
  }
  say(button.textContent);
  setTimeout(() => (button.textContent = T.copy), 2500);
}));
