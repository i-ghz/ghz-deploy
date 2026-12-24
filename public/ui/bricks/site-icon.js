// The icon of a site, the one of its tab in a browser (GET /api/icons/<icon>, kept by lib/icons.mjs), or the first letter of its name.
//
//   siteIcon({ name, icon }) -> HTML      icon: from GET /api/projects, null when it is not known
import { esc } from '../kit.js';

export const siteIcon = ({ name, icon }) => (icon
  ? `<img class="site-icon" src="/api/icons/${esc(icon)}" alt="" decoding="async">`
  : `<span class="site-icon letter" aria-hidden="true">${esc(([...String(name ?? '').trim()][0] ?? '').toUpperCase())}</span>`);

const seen = new Map(); // address of the image -> the class it gets
/** A dark logo without a background cannot be seen in the dark theme, nor a pale one in the light theme: those get a background there (styles/site-icon.css). */
function ground(img) {
  const canvas = Object.assign(document.createElement('canvas'), { width: 16, height: 16 }), pen = canvas.getContext('2d', { willReadFrequently: true });
  pen.drawImage(img, 0, 0, 16, 16);
  const { data } = pen.getImageData(0, 0, 16, 16);
  let there = 0, light = 0;
  for (let i = 0; i < data.length; i += 4) {
    const a = data[i + 3] / 255;
    there += a, light += a * (0.2126 * data[i] + 0.7152 * data[i + 1] + 0.0722 * data[i + 2]) / 255;
  }
  if (!there || there / 256 > 0.75) return ''; // it has its own background
  return light / there < 0.3 ? 'dark' : light / there > 0.7 ? 'pale' : '';
}
/** Once, for every page: images say when they are there, and the ones to come too. */
export function watchIcons() {
  document.addEventListener('load', ({ target }) => {
    if (!target.matches?.('img.site-icon')) return;
    if (!seen.has(target.src)) seen.set(target.src, ground(target));
    if (seen.get(target.src)) target.classList.add(seen.get(target.src));
  }, true);
}
