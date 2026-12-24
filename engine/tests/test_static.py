"""What can be checked without running anything."""
import ast
import configparser
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from support import ENGINE

SCRIPTS = [ENGINE / 'install.sh', ENGINE / 'bin/sites-firewall']


class Static(unittest.TestCase):
    def test_python(self):
        """Compiled in memory: nothing is written next to the code."""
        files = [*ENGINE.rglob('*.py'), ENGINE / 'bin/sites']
        self.assertGreater(len(files), 20)
        for f in files:
            compile(f.read_text(encoding='utf8'), str(f), 'exec')

    def test_only_the_standard_library(self):
        known = {*sys.stdlib_module_names, 'sites', 'support', 'backups'}
        for f in ENGINE.rglob('*.py'):
            for node in ast.walk(ast.parse(f.read_text(encoding='utf8'))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
                for name in names:
                    self.assertIn(name.split('.')[0], known, f.name)

    def test_bash(self):
        for f in SCRIPTS:
            done = subprocess.run(['bash', '-n', str(f)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(f.stat().st_mode & 0o100, f'{f.name} can be run')

    @unittest.skipUnless(shutil.which('shellcheck'), 'shellcheck is not installed')
    def test_shellcheck(self):
        done = subprocess.run(['shellcheck', *map(str, SCRIPTS)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_json(self):
        for f in ENGINE.rglob('*.json'):
            json.loads(f.read_text())

    def test_images_that_the_server_runs_cannot_change(self):
        """A tag can be moved by whoever publishes it, a digest cannot."""
        for f in (*ENGINE.glob('proxy/*/compose.yml'), ENGINE / 'tunnel/compose.yml'):
            self.assertRegex(f.read_text(), r'\n    image: [\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}\n', f)

    def test_headers_that_a_visitor_writes(self):
        """The tunnel is trusted, so Traefik keeps them all: the shared middleware takes them away before the app."""
        for mode, headers in {'tunnel': ('X-Forwarded-Host', 'X-Forwarded-Port', 'X-Forwarded-Prefix', 'Forwarded'), 'direct': ('Forwarded',)}.items():
            asked = (ENGINE / f'proxy/{mode}/_shared.yml').read_text().split('customRequestHeaders:')[1].split('customResponseHeaders:')[0]
            for header in headers:
                self.assertIn(f'\n          {header}: ""\n', asked, mode)

    def test_units(self):
        """What a timer starts exists, and what systemd runs is what install.sh puts there."""
        for f in (ENGINE / 'system').glob('*.service'):
            unit = configparser.RawConfigParser(strict=False)
            unit.read_string(f.read_text())
            program = unit['Service']['ExecStart'].split()[0]
            self.assertIn(program, ('/usr/local/bin/sites', '/usr/local/lib/sites/bin/sites-firewall'))
        for f in (ENGINE / 'system').glob('*.timer'):
            self.assertTrue(f.with_suffix('.service').exists())

    def test_packages_come_from_the_lock_file(self):
        """The install steps of the Next.js template, run by a shell with package managers that only say what they were asked."""
        text = (ENGINE / 'templates/nextjs/Dockerfile').read_text().replace('\\\n', ' ')
        steps = [re.sub(r'--mount=\S+ ', '', line[4:]) for line in text.splitlines() if line.startswith('RUN ') and 'pnpm install' in line]
        self.assertEqual(len(steps), 2)
        for step in steps:
            for lock, asked in {None: None, 'package-lock.json': 'npm ci', 'pnpm-lock.yaml': 'pnpm install --frozen-lockfile', 'yarn.lock': 'yarn install --frozen-lockfile'}.items():
                with self.subTest(lock), tempfile.TemporaryDirectory() as folder:
                    if lock:
                        (pathlib.Path(folder) / lock).touch()
                    fakes = ''.join(f'{name}() {{ echo "{name} $*"; }}; ' for name in ('npm', 'pnpm', 'yarn', 'corepack'))
                    done = subprocess.run(['sh', '-c', fakes + step], cwd=folder, capture_output=True, text=True)
                    if asked:
                        self.assertEqual(done.returncode, 0, done.stderr)
                        self.assertIn(asked, done.stdout)
                    else:
                        self.assertEqual((done.returncode, done.stdout), (1, ''))
                        self.assertIn('No lock file in the repo', done.stderr)

    def test_the_documents_name_real_files_and_commands(self):
        from sites.cli import parser
        commands = set(next(a for a in parser()._actions if a.dest == 'command').choices)
        for name in ('README.md', 'AGENTS.md'):
            text = (ENGINE / name).read_text(encoding='utf8')
            for command in re.findall(r'(?:^|`|sudo )sites ([a-z]+)', text, re.M):
                self.assertIn(command, commands, name)
            for path in re.findall(r'`(?:engine/)?((?:sites|bin|tests|templates|proxy|system|github|tunnel)/[\w./-]*)`', text):
                self.assertTrue((ENGINE / path).exists(), f'{name}: {path}')
            for command in commands:
                self.assertIn(command, text, f'{name} does not mention sites {command}') if name == 'README.md' else None


if __name__ == '__main__':
    unittest.main()
