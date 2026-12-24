// The address of a view. It is kept after the #, so every view survives a reload and can be sent to someone:
//   (nothing)                          the list of projects
//   #server                            the server
//   #login                             the second factor and the sessions
//   #new, #new/<domain>                add a site
//   #import, #import/<owner>/<repo>    a new project: choose a repo, then its form
//   #import/<request>                  what the server answered to that form
//   #<project>/<tab>/<period>/<item>   a project: <project> is the id of its analytics site, or @<name> when only the server
//                                      knows it. <item> is the release whose build log is open: <release>, or
//                                      <preview>~<release>, because the same release can exist in production and in a preview.
//                                      In "Runtime logs", it is the name of a preview, or nothing for production.
// No page needed here: tests/compat.test.mjs reads this file too.
import { T } from './words.js';

const SITE = /^[a-f0-9]{12}$/;
const NAME = /^@[A-Za-z0-9][\w.-]*$/; // the names lib/deploys.mjs accepts, after an @ that no site id can have
const ITEM = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?~)?[A-Za-z0-9][\w-]*$/;
const OWNER = /^[A-Za-z0-9][\w-]*$/, REPO = /^[\w.-]+$/; // the ones lib/deploys.mjs accepts
const REQUEST = /^[0-9a-f]{32}$/;
const DAY = /^\d{4}-\d\d-\d\d$/;

const decode = (text) => {
  try {
    return decodeURIComponent(text);
  } catch {
    return '';
  }
};

/** '30d' or 'custom~2030-01-01~2030-01-31' -> { period, from, to }, nothing when it is unknown. */
function periodOf(time) {
  const [period, from, to] = time.split('~');
  if (Object.hasOwn(T.periods, period)) return { period };
  return period === 'custom' && DAY.test(from) && DAY.test(to) ? { period, from, to } : {};
}
const timeOf = ({ period, from, to }) => (period === 'custom' ? `custom~${from}~${to}` : period);

/** '#a1b2c3d4e5f6/analytics/30d' -> { view: 'project', project, tab, period, from, to, item }. What is missing or unknown is left out. */
export function parseAddress(hash) {
  const [first = '', tab = '', time = '', item = ''] = hash.replace(/^#/, '').split('/').map(decode);
  if (first === 'server' || first === 'login') return { view: first };
  if (first === 'new') return { view: 'new', domain: tab };
  if (first === 'import') return { view: 'import', ...(REQUEST.test(tab) && !time ? { request: tab } : OWNER.test(tab) && REPO.test(time) ? { repo: `${tab}/${time}` } : {}) };
  if (!SITE.test(first) && !NAME.test(first)) return { view: 'home' };
  const out = { view: 'project', project: first };
  if (tab) out.tab = tab;
  Object.assign(out, periodOf(time));
  if (ITEM.test(item)) out.item = item;
  return out;
}

/** The other way round. Without a tab, the project opens on its first one. */
export function addressOf({ project, tab, period, from, to, item }) {
  if (!tab) return `#${project}`;
  return `#${project}/${tab}/${timeOf({ period, from, to })}${item ? `/${item}` : ''}`;
}

/** The <item> of a release: what tells it from every other one of its project. `preview`: the name of the preview it belongs to. */
export const itemOf = ({ id, preview }) => (preview ? `${preview}~${id}` : id);
/** The other way round: the name of the preview, or nothing for a release of production. */
export const previewOf = (item) => (item.includes('~') ? item.split('~')[0] : '');
