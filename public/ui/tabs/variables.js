// "Environment variables": their names, never their values.
import { T } from '../words.js';
import { freshness, variables, deploysPath } from '../blocks/deploys.js';

export default {
  key: 'variables',
  label: T.tabs.variables,
  needs: 'variables',
  period: false,
  data: deploysPath,
  blocks: [freshness, variables],
};
