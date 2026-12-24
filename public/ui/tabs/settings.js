// "Settings". No period: it shows the site itself.
import { T } from '../words.js';
import { half } from '../bricks/layout.js';
import { install, leftOut, sessions, siteForm, appearance, removeSite } from '../blocks/settings.js';
import { secondFactor } from '../blocks/second-factor.js';

export default {
  key: 'settings',
  label: T.tabs.settings,
  needs: 'site',
  period: false,
  data: (site) => `/api/sites/${site.id}`,
  blocks: [appearance, siteForm, install, leftOut, secondFactor, sessions, removeSite],
};
