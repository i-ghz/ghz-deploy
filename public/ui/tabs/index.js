// The sections of a project: the entries of the sidebar, in order, in groups separated by a line. To add one: write a file
// next to these, named after its key, then import it here and put it in a group. Give it an icon in ../bricks/icon.js and a
// label under `tabs` in ../words.js, both under its key. customize.json can hide sections or change their order.
// A tab is { key, label, needs, data(site, query, project), blocks: [block, ...], period?: false, refresh? }.
//   needs: what must exist, else the section is left out: a key of `has` in lib/projects.mjs, or 'server'.
//   data: the API path to fetch or, for several, { name: path }: then part(name, block) gives a block its own answer.
//   refresh(data): milliseconds before the shell fetches the tab again by itself, 0 for never. Not while nobody looks at it.
//   update(data, before, site): then, true when the page has changed what moved by itself, so it is not drawn again.
// A block is { id, view(data, site) -> HTML, bind?(data, site, ui), resize?(data, site) }: see ../blocks/ and ../bricks/layout.js.
import overview from './overview.js';
import deployments from './deployments.js';
import logs from './logs.js';
import runtime from './runtime.js';
import analytics from './analytics.js';
import reading from './reading.js';
import speed from './speed.js';
import variables from './variables.js';
import server from './server.js';
import settings from './settings.js';
import { custom } from '../custom.js';
import { state, currentProject } from '../kit.js';

const groups = [
  [overview, deployments, logs, runtime],
  [analytics, reading, speed],
  [variables, server, settings],
];
const all = groups.flat();

/** The groups to show: the ones of customize.json, else the ones above. */
const chosen = () => custom.sections?.map((keys) => keys.map((key) => all.find((t) => t.key === key))) ?? groups;

/** Is this section in the sidebar? customize.json can leave some out. */
export const allowed = (key) => chosen().flat().some((t) => t.key === key);

/** The groups of sections the open project has something for, in the order of customize.json when it gives one. */
export function tabs() {
  const p = currentProject();
  if (!p) return [];
  const shown = (t) => (t.needs === 'server' ? !!state.home.server : p.has[t.needs]);
  const filled = (list) => list.map((group) => group.filter(shown)).filter((group) => group.length);
  const mine = filled(chosen());
  return mine.length ? mine : filled(groups); // a project with none of the chosen sections still opens
}
/** One of them, or the first when the project does not have it. */
export const tab = (key) => tabs().flat().find((t) => t.key === key) ?? tabs()[0][0];
