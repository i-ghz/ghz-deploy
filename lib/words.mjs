// Every word the server writes: labels in the reports, error messages.
// The dashboard's own words are in public/ui/words.js.

export const W = {
  home: 'Home',

  // Devices and "other" are stored as these keys; the label is chosen when a report is read.
  device: { tablet: 'Tablet', mobile: 'Mobile', desktop: 'Desktop' },
  other: 'Other',
  // Sources that are not a site or an app.
  source: { direct: 'Direct', link: 'Tracked link', unknown: 'Unknown', other: 'Other' },

  tooManyTries: 'Too many tries. Try again in 15 minutes.',
  wrongPassword: 'Wrong password.',
  // The second factor of the password (lib/second-factor.mjs).
  factor: {
    wrong: 'Wrong password or code. A code works once: if you have just used it, wait for the next one. If a right code is refused, use a recovery code.',
    unreadable: 'No code can be checked: SESSION_SECRET has changed on the server. Put it back, or turn the second factor off there (docs/login.md, “A second factor for the password”).',
    wrongFirst: 'This is not the right code. Take the next one. If it is refused too, look at the time of your phone and of the server.',
    isOn: 'The second factor is on already. Reload the page.',
    isOff: 'The second factor is off already. Reload the page.',
    startAgain: 'This key was shown too long ago. Close this and start again.',
  },
  badDomain: 'Not a valid domain (example.com).',

  // What the dashboard asks of the engine (lib/requests.mjs).
  requests: {
    off: 'This is not available: it is off on this server, or the server has sent nothing for a while.',
    unknown: 'This request is no longer known. The server only keeps the last ones.',
    tooMany: 'Too many requests already wait for the server. Try again once it has answered.',
    cannotWrite: 'The dashboard could not write the request in its folder (REQUESTS_DIR). Its log says why.',
    notTaken: 'The server did not take this request within 10 minutes, so it was dropped.',
    noEnd: 'The server never said how it ended. On the server, sites says what needs attention.',
    noProject: 'This project is not on the server.',
    notOurs: 'The dashboard may not open the folder app-logs of the engine. It must run with the group of the folder where it leaves its requests.',
    noApp: 'This project, or this preview, is not on the server any more.',
    tooManyLogs: (most) => `The server shows ${most} logs at the same time, and ${most} are open now. Close the page of another one, and this one shows within a few seconds.`,
    building: 'A version of this project is being built. Wait for its end.',
    pending: 'The server is already working on a request for this project.',
    neverStarted: (name) => `${name} was never started. On the server: sudo sites start ${name}`,
    noRelease: 'This version never went live, or it is not in the list any more.',
    isLive: 'This version is already live.',
    badName: 'Small letters, digits and dashes, 40 at most. No dash at the start or the end.',
    nameTaken: (name) => `A project named ${name} already exists.`,
    badRepo: 'This repo is not in the list of the ones the server can read.',
    badBranch: 'This is not the name of a branch.',
    badDomain: (domain) => (domain ? `${domain} is not a domain. Write it like www.example.com.` : 'Write a domain, like www.example.com.'),
    domainTaken: (domain, name) => `${domain} already belongs to ${name}.`,
    domainTwice: (domain) => `${domain} is there twice.`,
    tooManyDomains: (most) => `${most} other domains at most.`,
  },
};

/** The label of a stored device, browser or system. */
export const nameOf = (key) => (key === 'other' ? W.other : Object.hasOwn(W.device, key) ? W.device[key] : key);
