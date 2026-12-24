// Dashboard (logged in): the list of projects, its first page, and their icons. One project's deployments are in deploys.mjs, its numbers in reports.mjs.
// can: what can be asked of the engine (lib/requests.mjs), for the "New project" button.
import { route } from '../lib/http.mjs';
import { listProjects } from '../lib/projects.mjs';

// The drawing of a site can hold a script. The page shows it as an image, where none runs; opened by itself, it is shut in.
const SHUT_IN = { 'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; sandbox", 'X-Content-Type-Options': 'nosniff', 'Cross-Origin-Resource-Policy': 'same-origin' };

export default ({ db, deploys, requests, left, icons, admin }) => {
  /** icon: the name of the icon of the site (GET /api/icons/<icon>), or null. */
  const list = () => {
    const known = listProjects(db, deploys, left, requests.reads());
    return { ...known, projects: known.projects.map((p) => ({ ...p, icon: icons.mark(p.domain) })) };
  };
  list(); // the icons are asked for when the server starts, to be there before the first page
  return [
    route('GET', '/api/projects', admin(({ send }) => send(200, { ...list(), can: requests.allowed() }))),
    // The same name is always the same image, so the browser keeps it.
    route('GET', '/api/icons/:mark', admin(({ params, send }) => {
      const icon = /^[a-f0-9]{24}$/.test(params.mark) ? icons.read(params.mark) : null;
      return icon ? send(200, Buffer.from(icon.body), { ...SHUT_IN, 'Content-Type': icon.type, 'Cache-Control': 'private, max-age=31536000, immutable' }) : send(404, { error: 'not found' });
    })),
  ];
};
