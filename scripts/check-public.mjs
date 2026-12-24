// Nothing private in the project: npm run check:public
// Looks in every file git would share (committed or new, not ignored) for email addresses, public IP addresses, home folders
// and keys, then for the words of .private-words: one per line, in a file git ignores, where you list the names of your own
// servers, products and people. Ends with an error when something is found. Pictures are not read: look at them yourself.
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

// Addresses made for examples (RFC 2606 and 6761), and the user name of GitHub's SSH address.
const EXAMPLE_HOST = /(?:^|\.)(?:example\.(?:com|net|org)|example|test|invalid|localhost)$/i;
const SHARED_EMAIL = /^(?:git@github\.com|noreply@anthropic\.com)$/i;
/** Loopback, private networks, link-local, documentation (RFC 5737), benchmarks (RFC 2544), carrier NAT, multicast and above, and the one address that Azure has in every server. */
const harmlessIp = ([a, b, c, d]) =>
  a === 0 || a === 10 || a === 127 || a >= 224 || (a === 172 && b >= 16 && b < 32) || (a === 192 && b === 168) || (a === 169 && b === 254) ||
  (a === 100 && b >= 64 && b < 128) || (a === 192 && b === 0 && (c === 0 || c === 2)) || (a === 198 && b === 51 && c === 100) || (a === 198 && (b === 18 || b === 19)) || (a === 203 && b === 0 && c === 113) || (a === 168 && b === 63 && c === 129 && d === 16);

const RULES = [
  { what: 'email address', find: /[\w.+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/gi, ok: (m) => SHARED_EMAIL.test(m[0]) || EXAMPLE_HOST.test(m[0].split('@')[1]) },
  // Not a version, as in Chrome/140.0.0.0.
  { what: 'public IP address', find: /(?<![\w.]|[a-z]\/)(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\w.]*\d)/gi, ok: (m) => m.slice(1).some((n) => n > 255) || harmlessIp(m.slice(1).map(Number)) },
  { what: 'home folder', find: /(?:\/Users\/|\/home\/|[A-Z]:\\Users\\)(?!(?:me|you|user|node|runner)\b)[a-z][\w.-]*/gi },
  // With its content: the first line alone is only the name of the format.
  { what: 'private key', find: /-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----(?:\\n|[\s\w+/=:,-]){120,}/g, hide: true },
  { what: 'key or token', find: /\b(?:gh[pousr]_\w{20,}|github_pat_\w{20,}|sk_live_\w{24,}|rk_live_\w{24,}|whsec_\w{20,}|sk-ant-[\w-]{20,}|AKIA[A-Z0-9]{16}|xox[abprs]-[\w-]{10,}|eyJ[\w-]{20,}\.[\w-]{20,}\.[\w-]{10,})/g, hide: true },
  // What a server with this project holds: the token of a Cloudflare tunnel, a Telegram bot, a Slack or Discord webhook.
  { what: 'key or token', find: /\b(?:eyJhIjoi[\w+/=-]{80,}|\d{8,10}:AA[\w-]{30,}|hooks\.slack\.com\/\w+\/\w{6,}\/\w{6,}\/\w{16,}|discord(?:app)?\.com\/api\/webhooks\/\d{10,}\/[\w-]{40,})/g, hide: true },
];
const PRIVATE_FILE = /^customize\.(?!example\.json$)|(?:^|\/)(?:\.env(?:\.(?!example$)[\w-]+)?|\.private-words|id_(?:rsa|ed25519|ecdsa)|[^/]+\.(?:db|db-wal|db-shm|sqlite|pem|p12|key))$/;

/** [{ line, what, text }] for one file. words: extra texts to refuse, whatever their case. */
export function findPrivate(text, words = []) {
  const found = [];
  const lineOf = (index) => text.slice(0, index).split('\n').length;
  for (const { what, find, ok, hide } of RULES) {
    for (const m of text.matchAll(find)) if (!ok?.(m)) found.push({ line: lineOf(m.index), what, text: hide ? `${m[0].slice(0, 8)}…` : m[0] });
  }
  text.toLowerCase().split('\n').forEach((line, i) => {
    for (const word of words) if (line.includes(word)) found.push({ line: i + 1, what: 'word of .private-words', text: word });
  });
  return found.sort((a, b) => a.line - b.line);
}

export const isPrivateFile = (path) => PRIVATE_FILE.test(path);
export const readWords = (text) => text.split('\n').map((l) => l.trim().toLowerCase()).filter((l) => l && !l.startsWith('#'));

/** The files git would share or, without git, every file that is not data or a dependency. */
function shared(root) {
  try {
    return execFileSync('git', ['ls-files', '-co', '--exclude-standard', '-z'], { cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).split('\0').filter((f) => f && existsSync(join(root, f)));
  } catch {
    return readdirSync(root, { recursive: true, withFileTypes: true }).filter((e) => e.isFile()).map((e) => join(e.parentPath, e.name).slice(root.length + 1).split('\\').join('/')).filter((f) => !/^(?:data|node_modules|\.git)\//.test(f) && !isPrivateFile(f));
  }
}

/** { files, words, found: ['path:line  what: text'] } for the project in `root`. */
export function checkPublic(root) {
  const list = join(root, '.private-words');
  const words = existsSync(list) ? readWords(readFileSync(list, 'utf8')) : null;
  const files = [...new Set(shared(root))];
  const found = files.flatMap((path) => {
    const here = [
      ...(isPrivateFile(path) ? [`${path}  a file that stays on your machine`] : []),
      ...(words ?? []).filter((w) => path.toLowerCase().includes(w)).map((w) => `${path}  word of .private-words in the file name: ${w}`),
    ];
    const bytes = readFileSync(join(root, path));
    if (bytes.includes(0)) return here; // a picture
    return [...here, ...findPrivate(bytes.toString('utf8'), words ?? []).map((f) => `${path}:${f.line}  ${f.what}: ${f.text}`)];
  });
  return { files: files.length, words: words?.length ?? null, found };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { files, words, found } = checkPublic(join(dirname(fileURLToPath(import.meta.url)), '..'));
  for (const line of found) console.log(line);
  console.log(`${found.length ? `${found.length} private details` : 'nothing private'} in ${files} files${words == null ? ' (no .private-words file: your own names were not looked for)' : `, with ${words} words of your own`}`);
  process.exitCode = found.length ? 1 : 0;
}
