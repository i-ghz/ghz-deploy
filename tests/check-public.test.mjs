// The private-details check finds what it must, and lets the examples of the project through.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { checkPublic, findPrivate, isPrivateFile, readWords } from '../scripts/check-public.mjs';

// Written in pieces, so that this file passes the check itself.
const bad = {
  'email address': ['ann@' + 'company.io', 'Reply to <a.b+c@' + 'mail.company.co.uk>'],
  'public IP address': ['ssh root@' + '8.8' + '.4.4', 'http://' + '51.15' + '.20.30:8080/x', 'host=' + '93.184' + '.216.34.'],
  'home folder': ['/Users/' + 'ann/project', '/home/' + 'ann', 'C:\\Users\\' + 'Ann'],
  'private key': ['-----BEGIN OPENSSH ' + 'PRIVATE KEY-----\n' + `${'b3Bl'.repeat(16)}\n`.repeat(4), 'KEY="-----BEGIN ' + 'PRIVATE KEY-----\\n' + 'MIIE'.repeat(40),
    '-----BEGIN PGP ' + 'PRIVATE KEY BLOCK-----\n\n' + `${'lQdG'.repeat(16)}\n`.repeat(4)],
  'key or token': ['gh' + 'p_' + 'a'.repeat(36), 'sk_' + 'live_' + 'a1B2'.repeat(6), 'AK' + 'IA' + 'ABCDEFGH12345678', 'sk-' + 'ant-' + 'a'.repeat(30),
    'TUNNEL_TOKEN=ey' + 'JhIjoi' + 'YWJj'.repeat(30), 'TELEGRAM_TOKEN=1234' + '56789:A' + 'A' + 'b1-_'.repeat(8),
    'https://hooks.' + 'slack.com/services/' + 'T00000000/B00000000/' + 'x1'.repeat(12), 'https://discord' + '.com/api/webhooks/' + '1'.repeat(18) + '/' + 'x-1_'.repeat(17)],
};
const good = [
  'person@example.com', 'a@shop.example.com', 'b@site.test', 'git clone git@github.com:me/shop.git', '@media (min-width: 1px)', '@import url(x)',
  '127.0.0.1', '0.0.0.0', '10.1.2.3', '172.18.0.2', '192.168.1.1', '192.0.2.1', '198.51.100.7', '203.0.113.9', '::1', 'Chrome/140.0.0.0 Safari/537.36', '1.2.3', '2026.12.22.1.5', 'M8.5.5.5 10',
  '/Users/me/site', '/home/node', 'sk_test_123', 'STRIPE_SECRET_KEY',
  'sk_live_your_key', '-----BEGIN PRIVATE KEY-----', '-----BEGIN PGP PRIVATE KEY BLOCK-----', 'https://hooks.slack.com/services/...', 'https://discord.com/api/webhooks/...', '123456789:AA...',
];

test('finds each kind of private detail', () => {
  for (const [what, samples] of Object.entries(bad)) for (const sample of samples) assert.deepEqual(findPrivate(`first line\n${sample}`).map((f) => [f.line, f.what]), [[2, what]], sample);
  const [token] = findPrivate(bad['key or token'][0]);
  assert.ok(token.text.length < 12, 'a key is not printed whole');
});

test('lets examples, local addresses and versions through', () => {
  for (const sample of good) assert.deepEqual(findPrivate(sample), [], sample);
});

test('files that stay on the machine', () => {
  for (const path of ['.env', 'app/.env.local', '.private-words', 'customize.json', 'customize.logo.svg', 'data/x.db', 'server.pem', 'id_ed25519']) assert.ok(isPrivateFile(path), path);
  for (const path of ['.env.example', 'customize.example.json', 'lib/customize.mjs', 'lib/db.mjs', 'docs/keys.md']) assert.ok(!isPrivateFile(path), path);
});

test('in a folder: ignored files are left alone, own words are found in any case, in names too', (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'ghza-private-'));
  t.after(() => rmSync(dir, { recursive: true }));
  mkdirSync(join(dir, 'lib'));
  writeFileSync(join(dir, 'lib/a.mjs'), '// The Acme server\n');
  writeFileSync(join(dir, 'lib/acme.css'), 'a {}\n');
  writeFileSync(join(dir, '.gitignore'), '.private-words\nlocal.txt\n');
  writeFileSync(join(dir, 'local.txt'), bad['email address'][0]);
  writeFileSync(join(dir, 'picture.png'), Buffer.from([0x89, 0x50, 0, 1]));
  execFileSync('git', ['init', '-q'], { cwd: dir });
  assert.deepEqual(checkPublic(dir), { files: 4, words: null, found: [] });
  writeFileSync(join(dir, '.private-words'), '# mine\n\nACME\n');
  assert.deepEqual(checkPublic(dir).found.sort(), ['lib/a.mjs:1  word of .private-words: acme', 'lib/acme.css  word of .private-words in the file name: acme']);
  assert.deepEqual(readWords('# mine\n\n ACME \n'), ['acme']);
});

test('a folder whose name starts with a dot is read too, with git and without', (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'ghza-private-'));
  t.after(() => rmSync(dir, { recursive: true }));
  mkdirSync(join(dir, '.github/workflows'), { recursive: true });
  writeFileSync(join(dir, '.github/workflows/a.yml'), `uses: actions/checkout@${'0a'.repeat(20)} # v1.2.3\n# ask ${bad['email address'][0]}\n`);
  const expected = [`.github/workflows/a.yml:2  email address: ${bad['email address'][0]}`];
  assert.deepEqual(checkPublic(dir).found, expected);
  execFileSync('git', ['init', '-q'], { cwd: dir });
  assert.deepEqual(checkPublic(dir).found, expected);
});
