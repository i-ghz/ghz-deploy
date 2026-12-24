// What the made-up apps of `npm run demo` write, in the format of docs/deploys.md ("The log of an app"). The same moment always gives the
// same line, so nothing has to be kept: the shop has two copies, the API stops and starts again, and one line in the shop is hostile.
const EVERY = 2200; // ms between two lines
const LINES = 220;

const PAGES = ['/', '/seeds', '/seeds/tomato', '/cart', '/search?q=lavender', '/articles/winter-beds', '/api/stock', '/contact'];
const visit = (n) => `GET ${PAGES[(n * 7) % PAGES.length]} ${n % 23 ? 200 : 404} in ${4 + ((n * 13) % 90)}ms`;
const shop = (n) => (n % 41 === 7 ? 'Error: the payment provider did not answer after 10 s\n    at charge (/app/lib/pay.js:42:11)\n    at async POST (/app/api/checkout/route.js:18:5)'
  : n % 37 === 3 ? 'stock read again: 214 products, key *** accepted' : n % 53 === 9 ? 'search for "<img src=x onerror=alert(1)>": 0 products'
    : n % 61 === 5 ? `cart saved ${JSON.stringify({ products: Array.from({ length: 14 }, (_, i) => ({ id: 1000 + ((n + i) % 90), count: 1 + (i % 3) })) })}` : visit(n));
const START = ['Starting the server', 'Ready in 412ms', 'connected to db.internal:5432', 'Error: relation "limits" does not exist', 'exited with code 1'];

/** The file of one app, or of one preview. `p`: what state.json says of it. */
export function appLog(project, preview, p, now = Date.now()) {
  const broken = p.status === 'down', copies = project === 'garden-shop' && !preview ? ['a1', 'a2'] : [];
  const last = Math.floor(now / EVERY), lines = [];
  if (p.current) {
    for (let n = last - LINES; n <= last; n++) {
      const text = broken ? START[n % START.length] : project === 'garden-shop' ? shop(n) : visit(n);
      text.split('\n').forEach((part, i) => lines.push({
        at: `${new Date(n * EVERY + ((n * 377) % 1000)).toISOString().slice(0, -1)}${String(100_000 + i * 1000).slice(-6)}Z`, copy: copies.length ? copies[(n * 5) % 3 ? 0 : 1] : null, text: part,
      }));
    }
  }
  const status = !p.current ? 'absent' : broken ? 'restarting' : 'running';
  return { version: 1, project, preview: preview ?? null, until: now + 90_000, status, message: null, copies: copies.map((name) => ({ name, status })), cut: true, lines: lines.filter((l) => l.at <= new Date(now).toISOString()) };
}
