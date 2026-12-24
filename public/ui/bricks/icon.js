// Line icons inherit their size and color from the control.
const paths = {
  // One per section of a project, under the key of its tab (../tabs/).
  overview: 'M4 4h7v9H4Z M13 4h7v5h-7Z M13 11h7v9h-7Z M4 15h7v5H4Z',
  deployments: 'M12 16V4 M7 9l5-5 5 5 M4 15v5h16v-5',
  logs: 'M3 5h18v14H3Z M7 10l3 2.5L7 15 M12.5 15H17',
  runtime: 'M4 6h10 M4 10.5h16 M4 15h7 M4 19.5h12 M18 4v4 M16 6h4',
  analytics: 'M4 4v16h16 M7.5 15l4-5 3 2.5 5-6.5',
  reading: 'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
  speed: 'M3 18a10 10 0 1 1 18 0Z M12 14l5-6 M5 12h1 M12 5v1 M7 8l1 1',
  variables: 'M8 4H7Q5 4 5 6v3q0 3-2 3 2 0 2 3v3q0 2 2 2h1 M16 4h1q2 0 2 2v3q0 3 2 3-2 0-2 3v3q0 2-2 2h-1 M12 9v6 M9.5 10.5l5 3 M14.5 10.5l-5 3',
  server: 'M4 4h16v7H4Z M4 13h16v7H4Z M8 7.5h.01 M8 16.5h.01 M12 7.5h4 M12 16.5h4',
  settings: 'M10 2h4l.7 2.5 2 .9 2.4-1.1 2 3.5-1.9 1.9v4.6l1.9 1.9-2 3.5-2.4-1.1-2 .9L14 22h-4l-.7-2.5-2-.9-2.4 1.1-2-3.5 1.9-1.9V9.7L2.9 7.8l2-3.5 2.4 1.1 2-.9Z M8.5 12a3.5 3.5 0 1 0 7 0 3.5 3.5 0 1 0-7 0',
  // Everything else.
  branch: 'M6.5 3v11.5 M4 17a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0 M15 6.5a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0 M17.5 9q0 6-8.5 7',
  home: 'M4 11l8-7 8 7v9h-5v-6H9v6H4Z',
  project: 'M12 3l8 4.5v9L12 21l-8-4.5v-9Z M4 7.5l8 4.5 8-4.5 M12 12v9',
  globe: 'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0 M3 12h18 M12 3q-8 9 0 18 8-9 0-18',
  external: 'M9 5H5v14h14v-4 M13 4h7v7 M20 4l-9 9',
  menu: 'M4 7h16M4 12h16M4 17h16',
  updown: 'm8 9 4-4 4 4 M8 15l4 4 4-4',
  moon: 'M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z',
  sun: 'M7 12a5 5 0 1 0 10 0 5 5 0 1 0-10 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5',
  exit: 'M10 4H4v16h6 M9 12h12m-5-5 5 5-5 5',
  chevron: 'm6 9 6 6 6-6',
  back: 'm15 6-6 6 6 6',
  check: 'm5 12.5 4.5 4.5L19 7',
  search: 'M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 1 0 0 13 M15.5 15.5 20 20',
  plus: 'M12 5v14M5 12h14',
  close: 'M6 6l12 12M18 6 6 18',
  up: 'm6 15 6-6 6 6',
  down: 'm6 9 6 6 6-6',
  calendar: 'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2 M7 3v4m10-4v4M3 10h18',
};

export const icon = (name) => paths[name] ? `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>` : '';
