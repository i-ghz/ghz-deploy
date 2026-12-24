// "Reading": how long a visit lasts, then every page, how long it stays on screen and how far it is read.
import { T } from '../words.js';
import { part } from '../bricks/layout.js';
import { visitsPath } from '../blocks/audience.js';
import { visitDetails } from '../blocks/kpis.js';
import { allPages } from '../blocks/pages.js';

export default {
  key: 'reading',
  label: T.tabs.reading,
  needs: 'visits',
  data: visitsPath,
  blocks: [visitDetails, part('pages', allPages)],
};
