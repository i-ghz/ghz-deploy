// What is left before a new project is online: its domain, its variables, its first start. Shown when "New project" has
// worked, and on the overview of a project until its first version is live.
import { T } from '../words.js';
import { copyable } from '../bricks/copy.js';

const S = T.steps;
const step = (title, hint, copies) => `<li><h3>${title}</h3><p class="small muted">${hint}</p>${copies.map(copyable).join('')}</li>`;

/** `project`: its name, which the server checked. Then bindCopy(). */
export function steps({ project, domains }) {
  return `<ol class="steps">
    ${domains.length ? step(S.domain(domains.length > 1), S.domainHint, domains) : ''}
    ${step(S.env, S.envHint, [`sudo sites env ${project} edit`])}
    ${step(S.start, S.startHint, [`sudo sites start ${project}`])}
  </ol>`;
}
