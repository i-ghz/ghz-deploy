// The dashboard itself: index.html for every other GET, its .js and .css files, and the themes.
// There is no build step, so the page is many small files. index.html names them all, and they load in one round instead of
// one import after the other. Their address holds a fingerprint of the files (/v/<fingerprint>/ui/app.js), so browsers keep them
// until the next version. With NODE_ENV=development the address stays plain and nothing is kept.
import { createHash } from 'node:crypto';
import { readdirSync } from 'node:fs';
import { join } from 'node:path';
import { route } from '../lib/http.mjs';
import { accentCss, logoUrl, ownBrand, projectIcon, themes as themeNames } from '../lib/customize.mjs';

const CSP = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'";

const escape = (text) => text.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

export default ({ root, file, theme, customize, admin }) => {
  // Listed once at start, so no path can reach outside public/. Restart after adding a file.
  const assets = new Set(readdirSync(join(root, 'public'), { recursive: true }).map((f) => '/' + String(f).split('\\').join('/')).filter((f) => /\.(js|css)$/.test(f) && f !== '/t.js'));
  const themes = themeNames();
  const chosen = themes.includes(theme) ? theme : customize.theme;
  const type = (path) => (path.endsWith('.js') ? 'text/javascript; charset=utf-8' : 'text/css; charset=utf-8');

  // What index.html needs from customize.json. The page reads it in ui/custom.js.
  const { name, mode, sections } = customize;
  const logo = ownBrand(customize) ? logoUrl(customize, customize.folder) : ''; // '': the page draws the one of the project
  const fingerprint = createHash('sha256');
  for (const f of [...assets].sort()) fingerprint.update(f).update(file(f.slice(1)));
  const base = process.env.NODE_ENV === 'development' ? '' : `/v/${fingerprint.digest('hex').slice(0, 12)}`;
  const preload = [...assets].sort().map((f) => (f.startsWith('/ui/') ? `<link rel="modulepreload" href="${base}${f}">` : f.startsWith('/styles/') ? `<link rel="preload" as="style" href="${base}${f}">` : '')).filter(Boolean).join('\n  ');
  const values = { base, preload, name: escape(name), mode, icon: logo || projectIcon(), accent: accentCss(customize), customize: JSON.stringify({ name, logo, sections }).replace(/</g, '\\u003c') };
  const page = () => file('index.html').toString().replace(/\{\{(\w+)\}\}/g, (_, key) => values[key]);

  return [
    // The theme of customize.json (a file in public/themes/). Each browser can pick another one in Settings.
    route('GET', '/theme.css', ({ send }) => send(200, file(`themes/${chosen}.css`), { 'Content-Type': type('.css'), 'Cache-Control': 'no-cache' })),
    route('GET', '/api/themes', admin(({ send }) => send(200, { themes, default: chosen }))),
    route('GET', '*', ({ path, send }) => {
      if (path.startsWith('/api/')) return send(404, { error: 'not found' });
      const kept = base && path.startsWith(`${base}/`) ? path.slice(base.length) : '';
      if (assets.has(kept)) return send(200, file(kept.slice(1)), { 'Content-Type': type(kept), 'Cache-Control': 'public, max-age=31536000, immutable' });
      if (path.startsWith('/v/')) return send(404, 'an older version of the dashboard: reload the page'); // never kept under a wrong address
      if (assets.has(path)) return send(200, file(path.slice(1)), { 'Content-Type': type(path), 'Cache-Control': 'no-cache' });
      return send(200, page(), { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'same-origin', 'Content-Security-Policy': CSP });
    }),
  ];
};
