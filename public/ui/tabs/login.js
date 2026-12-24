// "Login": what concerns every way in and no site. It belongs to no project, so a dashboard that measures no site has it too.
import { T } from '../words.js';
import { secondFactor } from '../blocks/second-factor.js';
import { sessions } from '../blocks/settings.js';

export default {
  key: 'login',
  label: T.login.title,
  period: false,
  data: () => '/api/me',
  blocks: [secondFactor, sessions],
};
