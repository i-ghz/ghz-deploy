// What people change first, without touching the code: customize.json at the root, read when the server starts.
// The file is optional and never committed: customize.example.json shows every field. A wrong value gives one line that
// names the field, and that field keeps its default. Everything here is sent to the browser before the login: no secret.
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
export const CUSTOMIZE_FILE = join(ROOT, 'customize.json');

export const DEFAULTS = { name: 'GHZ Deploy', logo: null, accent: null, theme: 'ghz', mode: 'dark', sections: null };

const filesIn = (folder, end) => readdirSync(join(ROOT, 'public', folder)).filter((f) => f.endsWith(end)).map((f) => f.slice(0, -end.length)).sort();
/** The themes: the files of public/themes/. */
export const themes = () => filesIn('themes', '.css');
/** The sections of a project: the files of public/ui/tabs/, each named after its key. Home, import and login belong to no project. */
export const sectionKeys = () => filesIn('ui/tabs', '.js').filter((key) => !['index', 'home', 'import', 'login'].includes(key));

const COLOR = /^#[0-9a-f]{6}$/i;
const LOGO_FILE = /^customize\.[\w-]+\.(svg|png)$/;
const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v);

// One check per field: check(value, folder of the file) returns what is wrong, or nothing.
const CHECKS = {
  name: (v) => (typeof v !== 'string' || !v.trim() || v.length > 40) && 'must be a text of 1 to 40 characters',
  logo(v, folder) {
    if (v === null) return;
    if (typeof v !== 'string') return 'must be 1 to 3 letters or digits, the name of an image, or null';
    if (/^[\p{L}\p{N}]{1,3}$/u.test(v)) return;
    if (!LOGO_FILE.test(v)) return 'must be 1 to 3 letters or digits, or an image next to this file, named like "customize.logo.svg" (or .png)';
    if (!existsSync(join(folder, v))) return `names the file ${v}, which does not exist next to this file`;
    if (statSync(join(folder, v)).size > 100_000) return `names the file ${v}, which is over 100 KB`;
  },
  accent(v) {
    if (v === null || COLOR.test(v) || (isObject(v) && Object.keys(v).sort().join() === 'dark,light' && COLOR.test(v.light) && COLOR.test(v.dark))) return;
    return 'must be a color like "#1f63d6", or one per mode: { "light": "#1f63d6", "dark": "#4c8dff" }, or null for the color of the theme';
  },
  theme: (v) => !themes().includes(v) && `must be a file of public/themes/, without .css: ${themes().join(', ')}`,
  mode: (v) => v !== 'dark' && v !== 'light' && 'must be "dark" or "light"',
  sections(v) {
    if (v === null) return;
    const known = `Sections: ${sectionKeys().join(', ')}`;
    if (!Array.isArray(v) || !v.length || !v.every(Array.isArray)) return `must be a list of groups, each a list of sections, like [["overview"], ["analytics", "settings"]], or null for all of them. ${known}`;
    const wrong = v.flat().find((key) => !sectionKeys().includes(key));
    if (wrong !== undefined) return `has ${JSON.stringify(wrong)}, which is not a section. ${known}`;
    const twice = v.flat().find((key, i, all) => all.indexOf(key) !== i);
    if (twice) return `has "${twice}" twice`;
  },
};

/** { settings, problems }: every field, with its default when it is missing or wrong, and one line per wrong field. */
export function readCustomize(file) {
  const settings = { ...DEFAULTS };
  if (!file || !existsSync(file)) return { settings, problems: [] };
  const where = basename(file);
  let given;
  try {
    given = JSON.parse(readFileSync(file, 'utf8'));
    if (!isObject(given)) throw new Error('it must be an object: { "name": "…" }');
  } catch (e) {
    return { settings, problems: [`${where} cannot be read, so every default is used: ${e.message}`] };
  }
  const problems = [];
  for (const [field, value] of Object.entries(given)) {
    if (field.startsWith('//')) continue; // a comment
    if (!Object.hasOwn(CHECKS, field)) {
      problems.push(`${where}: "${field}" is not a field, it is ignored. Fields: ${Object.keys(DEFAULTS).join(', ')}.`);
      continue;
    }
    const wrong = CHECKS[field](value, dirname(file));
    if (wrong) problems.push(`${where}: "${field}" ${wrong}. The default is used.`);
    else settings[field] = value;
  }
  return { settings, problems };
}

/** Black or white, whichever reads better on this color. */
function textOn(color) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.179 ? '#000000' : '#ffffff';
}

/** The accent as CSS, after the theme. Empty when the theme keeps its own. */
export function accentCss({ accent }) {
  if (!accent) return '';
  const { light, dark } = typeof accent === 'string' ? { light: accent, dark: accent } : accent;
  const rule = (color) => `{--accent:${color};--on-accent:${textOn(color)}}`;
  return `:root${rule(light)}html[data-theme='dark']${rule(dark)}`;
}

const image = (type, bytes) => `data:image/${type};base64,${Buffer.from(bytes).toString('base64')}`;

/** Neither a name nor a logo of your own: the logo of the project is shown (public/ui/logo.js and public/icon.svg). */
export const ownBrand = ({ name, logo }) => logo !== null || name !== DEFAULTS.name;
export const projectIcon = () => image('svg+xml', readFileSync(join(ROOT, 'public/icon.svg')));

/** Your logo as an image address: the file, the letters on the accent, or the initials of the name. */
export function logoUrl({ name, logo, accent }, folder) {
  logo ??= name.trim().split(/\s+/).slice(0, 2).map((word) => [...word].find((c) => /[\p{L}\p{N}]/u.test(c)) ?? '').join('').toUpperCase();
  if (LOGO_FILE.test(logo)) return image(logo.endsWith('.png') ? 'png' : 'svg+xml', readFileSync(join(folder, logo)));
  const color = accent?.dark ?? accent ?? '#1f63d6';
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="${color}"/><text x="16" y="16.5" dy=".35em" text-anchor="middle" font-family="system-ui,sans-serif" font-weight="600" font-size="${[0, 18, 15, 12][logo.length] ?? 12}" fill="${textOn(color)}">${logo}</text></svg>`;
  return image('svg+xml', svg);
}
