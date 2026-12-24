// "New project", the page #import: from one of your repos to the commands left to type. It belongs to no project, but is
// built like a tab. Off when the server does not take that request (`can` in GET /api/projects).
import { T } from '../words.js';
import { state } from '../kit.js';
import { part } from '../bricks/layout.js';
import { chooseRepo, answer, answerPace, sameAnswer, sameRepos } from '../blocks/import.js';

export default {
  key: 'import',
  label: T.import.title,
  period: false,
  data: () => (state.request ? { answer: `/api/requests/${state.request}` } : { repos: '/api/repos' }),
  // The list is read again to find a repo that was just given to the GitHub App. Never the form: someone is typing.
  refresh: (d) => (d.answer ? answerPace(d.answer) : state.repo ? 0 : 30_000),
  update: (d, before) => (d.answer ? sameAnswer(d.answer, before.answer) : sameRepos(d.repos, before.repos)),
  blocks: [part('repos', chooseRepo), part('answer', answer)],
};
