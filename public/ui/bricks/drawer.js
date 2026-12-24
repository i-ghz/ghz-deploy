// A modal side panel. Native dialog handles focus, background inertness and Escape.
import { esc } from '../kit.js';

export async function openDrawer(content, closeLabel = '×') {
  const box = document.body.appendChild(document.createElement('dialog'));
  box.className = 'drawer';
  box.innerHTML = '<div class="empty">…</div>';
  const close = () => box.close();
  box.addEventListener('close', () => box.remove());
  box.addEventListener('click', (e) => {
    if (e.target === box && e.clientX < box.getBoundingClientRect().left) close();
  });
  box.showModal();
  try {
    box.innerHTML = await content();
  } catch (e) {
    box.innerHTML = `<button class="pill" data-close>${esc(closeLabel)}</button><div class="empty">${esc(e.message)}</div>`;
  }
  if (!box.open) return close;
  const heading = box.querySelector('h1');
  if (heading) box.setAttribute('aria-label', heading.textContent);
  const button = box.querySelector('[data-close]');
  button?.addEventListener('click', close);
  button?.setAttribute('aria-label', closeLabel);
  button?.focus();
  return close;
}
