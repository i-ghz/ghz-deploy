// Light or dark, and which theme file, remembered on this browser. Themes are the files in public/themes/.
const link = () => document.getElementById('theme-css');

/** Use public/themes/<name>.css, or the server's default theme when name is empty. */
export function applyTheme(name) {
  if (name) localStorage.setItem('ghza-look', name);
  else localStorage.removeItem('ghza-look');
  link().href = name ? `/themes/${encodeURIComponent(name)}.css` : '/theme.css';
}

export const mode = () => document.documentElement.dataset.theme;
export function setMode(m) {
  document.documentElement.dataset.theme = m;
  localStorage.setItem('ghza-theme', m);
}

/** At start: the theme and the mode saved in this browser, else the ones of customize.json (already in index.html). */
export function startTheme() {
  const saved = localStorage.getItem('ghza-look');
  if (saved) link().href = `/themes/${encodeURIComponent(saved)}.css`;
  document.documentElement.dataset.theme = localStorage.getItem('ghza-theme') || mode();
}
