// What this install changed in customize.json (lib/customize.mjs), written in the page by routes/dashboard.mjs:
// { name, logo (an image address, or '' for the one of the project, ./logo.js), sections (groups of keys, or null for the ones of ./tabs/index.js) }.
const written = globalThis.document?.getElementById('customize'); // no page in the tests
export const custom = written ? JSON.parse(written.textContent) : { name: '', logo: '', sections: null };
