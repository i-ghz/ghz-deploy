// What makes each site different, kept in sites.config (JSON).
//
// {
//   "pages":  { "/pricing": "Pricing", "/blog/*": "Article" },   // readable names of important pages
//   "exclude": ["/admin", "/account/*"]                          // never tracked: these addresses, and what begins with them
// }
import { W } from './words.mjs';

export function readConfig(site) {
  let c = {};
  try {
    c = JSON.parse(site?.config || '{}');
  } catch {}
  return {
    pages: c.pages && typeof c.pages === 'object' ? c.pages : {},
    exclude: Array.isArray(c.exclude) ? c.exclude : [],
  };
}

/** Keep only what the config understands, so a typo cannot break the dashboard. */
export function cleanConfig(input) {
  const text = (v, n = 80) => (typeof v === 'string' ? v.trim().slice(0, n) : '');
  /** A path as a person writes it: "account" and "https://example.com/account" are "/account". */
  const path = (v, n) => text(v, n).replace(/^https?:\/\/[^/]*/i, '').replace(/^(?=[^/])/, '/');
  const map = (v) =>
    Object.fromEntries(
      Object.entries(v && typeof v === 'object' ? v : {})
        .slice(0, 300)
        .map(([k, val]) => [path(k, 200), text(val, 120)])
        .filter(([k, val]) => k && val),
    );
  return {
    pages: map(input?.pages),
    exclude: [...new Set((Array.isArray(input?.exclude) ? input.exclude : []).map((x) => path(x, 120)).filter(Boolean))].slice(0, 50),
  };
}

/** Readable name of a page: from the config, else a short form of the path. */
export function pageName(config, path) {
  if (!path) return '';
  if (Object.hasOwn(config.pages, path) && config.pages[path]) return config.pages[path];
  for (const [prefix, label] of Object.entries(config.pages)) {
    if (prefix.endsWith('*') && path.startsWith(prefix.slice(0, -1))) return `${label} ${path.slice(prefix.length - 1)}`.trim();
  }
  if (path === '/') return W.home;
  if (path === 'other') return W.other; // imported pages past the limit of the other tool
  return path;
}
