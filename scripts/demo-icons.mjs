// The icons of the made-up sites. Dated far ahead, so the demo never asks example.com for one. The last one has none: it shows its letter.
import { keepIcon } from '../lib/icons.mjs';

const tile = (color, lines) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="${color}"/><g fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">${lines}</g></svg>`;
const ICONS = {
  'garden.example.com': tile('#1f8a4c', '<path d="M16 25V14M16 17c0-5 3-8 8-8 0 5-3 8-8 8ZM16 21c0-4-3-7-8-7 0 4 3 7 8 7Z"/>'),
  'www.journal.example.com': tile('#c2410c', '<path d="M8 9h12v14H10a2 2 0 0 1-2-2ZM20 13h4v8a2 2 0 0 1-4 0M11.5 13h5M11.5 17h5"/>'),
  'recipes.example.com': tile('#b8860b', '<path d="M8 14h16v5a5 5 0 0 1-5 5h-6a5 5 0 0 1-5-5ZM5.5 14h21M13 10V7M19 10V7"/>'),
  // Without a background, as many are: it gets one in the dark theme.
  'docs.example.com': '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><path fill="none" stroke="#1a1a22" stroke-width="3" stroke-linejoin="round" d="M16 9c-3-2-7-2-11-1v16c4-1 8-1 11 1 3-2 7-2 11-1V8c-4-1-8-1-11 1Zm0 0v16"/></svg>',
  'api.example.com': null,
};

export function demoIcons(db, now) {
  for (const [domain, drawing] of Object.entries(ICONS)) keepIcon(db, domain, drawing && { type: 'image/svg+xml', body: Buffer.from(drawing) }, now + 3650 * 86_400_000);
}
