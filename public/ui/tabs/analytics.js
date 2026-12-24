// "Analytics": who visits. The blocks below, in this order; wrap one in half() or third() to share a row.
import { T } from '../words.js';
import { half } from '../bricks/layout.js';
import { trafficFigures } from '../blocks/traffic-chart.js';
import { visitsPath, pages, referrers, countries, devices, goals } from '../blocks/audience.js';

export default {
  key: 'analytics',
  label: T.tabs.analytics,
  needs: 'visits',
  data: visitsPath,
  blocks: [trafficFigures, half(pages), half(referrers), half(countries), half(devices), goals],
};
