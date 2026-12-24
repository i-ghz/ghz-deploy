// "Speed": Core Web Vitals from real visits.
import { T } from '../words.js';
import { speedOverall, speedDevices, speedPages } from '../blocks/speed.js';

export default {
  key: 'speed',
  label: T.tabs.speed,
  needs: 'speed',
  data: (site, q) => `/api/sites/${site.id}/speed?${q}`,
  blocks: [speedOverall, speedDevices, speedPages],
};
