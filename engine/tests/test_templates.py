"""What the Dockerfiles of the templates do, without Docker: their steps run in a shell, and the settings of the web server in a real
nginx when there is one (NGINX=/path/to/nginx, or in the PATH)."""
import http.client
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unittest

from support import SHOP, Case
from sites import config as settings, newsite

NGINX = os.environ.get('NGINX') or shutil.which('nginx')
SERVER = re.compile(r"COPY <<'EOF' /etc/nginx/nginx\.conf\n(.*?)\nEOF\n", re.S)


def rendered(template, port=8080):
    """{name: content} of a site's folder."""
    config = settings.Config({'sites': {'shop': {**SHOP, 'port': port}}})
    return newsite.files(config.site('shop'), template)


def steps(template, starts):
    """The commands of the RUN lines that start like this, as the shell of the build gets them."""
    text = re.sub(r'\\\n(?:\s*#.*\n)*', ' ', rendered(template)['Dockerfile'])
    return [re.sub(r'^RUN\s+(?:--mount=\S+\s+)*', '', line) for line in text.splitlines() if re.match(rf'RUN\s+(?:--mount=\S+\s+)*{starts}', line)]


class Files(unittest.TestCase):
    def test_everything_is_filled_in(self):
        for template in newsite.templates():
            for name, text in rendered(template, 4321).items():
                self.assertNotIn('{{', text, f'{template}/{name}')
                if template in ('html', 'static') and name == 'Dockerfile' or template == 'node' and name == 'compose.yml':
                    self.assertIn('4321', text, f'{template}/{name}: the app must listen where the proxy asks')

    def test_the_same_server_for_files_built_or_not(self):
        """Two templates, one web server: a fix in one goes in the other. Only a tool puts a mark of the content in /assets/."""
        html, static = (SERVER.search(rendered(t)['Dockerfile'])[1] for t in ('html', 'static'))
        self.assertEqual(html, '\n'.join(line for line in static.splitlines() if '/assets/' not in line))

    def test_build_secrets(self):
        """Never an argument, which the history of the image keeps, and never a file of the context."""
        for template in newsite.templates():
            files = rendered(template)
            for line in files.get('Dockerfile', '').splitlines():
                if line.startswith(('ARG', 'ENV')):
                    self.assertRegex(line, r'^(ARG (SITES_BUILD_ENV|EXTRA|FOLDER)=""|ENV (\w+=\S+ ?)+$)')
            if template in ('static', 'node', 'nextjs'):
                self.assertIn('--mount=type=secret,id=buildenv', files['Dockerfile'])
            if template != 'dockerfile':
                for never in ('.git', '**/.env', '**/.env.*', '**/*.pem', '**/*.key'):
                    self.assertIn(never, files['Dockerfile.dockerignore'].splitlines(), template)


class Steps(Case):
    def sh(self, step, folder, code=0, env=None):
        done = subprocess.run(['sh', '-c', step], cwd=folder, capture_output=True, text=True, env={**os.environ, **(env or {})})
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def put(self, *paths, text='<html></html>'):
        for path in paths:
            f = self.tmp / 'app' / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        return self.tmp / 'app'

    def test_packages_come_from_the_lock_file(self):
        fakes = ''.join(f'{name}() {{ echo "{name} $*"; }}; ' for name in ('npm', 'pnpm', 'yarn', 'corepack'))
        for template in ('static', 'node'):
            step, = steps(template, r'if \[ -f pnpm-lock.yaml \]')
            for lock, asked in {None: None, 'package-lock.json': 'npm ci', 'pnpm-lock.yaml': 'pnpm install --frozen-lockfile', 'yarn.lock': 'yarn install --frozen-lockfile'}.items():
                with self.subTest(template=template, lock=lock), tempfile.TemporaryDirectory() as folder:
                    if lock:
                        (pathlib.Path(folder) / lock).touch()
                    self.assertIn(asked or 'No lock file in the repo', self.sh(fakes + step, folder, code=0 if asked else 1))

    @unittest.skipUnless(shutil.which('npm'), 'needs npm')
    def test_the_build_gets_the_variables(self):
        """In a file for the tools that read one, and in the environment for the others."""
        app = self.put('.env.production.local', text='# mine\nVITE_NAME="a b"\n')
        for template in ('static', 'node'):
            step, = steps(template, r': "\$SITES_BUILD_ENV"')
            self.put('package.json', text=json.dumps({'type': 'module', 'scripts': {'build': "node -e 'console.log(process.env.VITE_NAME)'"}}))
            self.assertIn('a b', self.sh(step, app).splitlines(), template)  # npm says more, or nothing with --silent
            self.put('package.json', text='{"scripts": {}}')
            self.sh(step, app, code=0 if template == 'node' else 1)  # files to serve come from somewhere, a server may need no build

    def folder(self, code=0, named=''):
        """Runs the end of the build. Returns what is served."""
        out = self.tmp / 'out'
        shutil.rmtree(out, ignore_errors=True)
        find, page = steps('static', 'for folder in'), steps('static', r'if \[ "\$\(find')
        said = self.sh(find[0].replace('/out', str(out)), self.tmp / 'app', code, {'FOLDER': named})
        if code:
            return said
        self.sh(page[0].replace('/out', str(out)), self.tmp / 'app')
        return sorted(str(f.relative_to(out)) for f in out.rglob('*') if f.is_file())

    def test_the_folder_the_build_made(self):
        for made in ('dist', 'build', 'out', '_site', '.output/public', 'dist/shop/browser', 'docs/.vitepress/dist'):
            with self.subTest(made):
                shutil.rmtree(self.tmp / 'app', ignore_errors=True)
                self.put(f'{made}/index.html', f'{made}/about/index.html', f'{made}/.well-known/x', 'public/index.html', 'src/index.html')
                self.assertEqual(self.folder(), ['.well-known/x', 'about/index.html', 'index.html'])

    def test_a_folder_with_another_name(self):
        self.put('www/index.html', 'www/404.html')
        self.assertIn('set FOLDER in the build args', self.folder(code=1))
        self.assertEqual(self.folder(named='www'), ['404.html', 'index.html'])
        self.put('dist/index.html')
        self.assertIn('set FOLDER', self.folder(code=1, named='wwww'), 'a wrong name is not replaced by a guess')

    def test_a_single_page_app(self):
        self.put('dist/index.html', 'dist/assets/a.js')
        self.assertEqual(self.folder(), ['200.html', 'assets/a.js', 'index.html'])

    def test_what_starts_a_node_server(self):
        line = next(line for line in rendered('node')['Dockerfile'].splitlines() if line.startswith('CMD '))
        program, flag, script = json.loads(line[4:])
        self.assertEqual((program, flag), ('sh', '-c'))
        script = 'node() { echo "node $*"; exit; }; npm() { echo "npm $*"; exit; }; ' + script.replace('exec ', '')
        app = self.put('package.json', text='{"scripts": {"start": "node ."}}')
        self.assertEqual(self.sh(script, app), 'npm start\n')
        self.put('package.json', text='{"scripts": {"start": "nest start", "start:prod": "node dist/main"}}')
        self.assertEqual(self.sh(script, app), 'npm run start:prod\n')
        self.put('.output/server/index.mjs')
        self.assertEqual(self.sh(script, app), 'node .output/server/index.mjs\n')


@unittest.skipUnless(NGINX, 'needs nginx')
class Server(Case):
    """The web server of the html and static templates, with its own settings."""

    def serve(self, *paths, template='static'):
        site = self.tmp / 'site'
        for path in paths:
            f = site / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(f'<html>{path}</html>')
        for _ in range(3):  # the free port may be taken by another program before nginx has it
            said = self.listen(template, site)
            if not said:
                return
        self.fail(f'nginx stopped: {said}')

    def listen(self, template, site):
        """Starts nginx on a free port. Returns what it said if it stopped, else nothing: it holds its port once its pid file is there."""
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            self.port = s.getsockname()[1]
        text = SERVER.search(rendered(template, self.port)['Dockerfile'])[1]
        types = next(f for f in (pathlib.Path(NGINX).resolve().parent.parent / 'conf/mime.types', pathlib.Path('/etc/nginx/mime.types'),
                                 pathlib.Path('/opt/homebrew/etc/nginx/mime.types')) if f.exists())
        own = pathlib.Path(tempfile.mkdtemp(dir=self.tmp))
        text = text.replace('/tmp/', f'{own}/').replace('root /site;', f'root {site};').replace('include mime.types;', f'include {types};')
        (own / 'nginx.conf').write_text(text)
        server = subprocess.Popen([NGINX, '-e', 'stderr', '-c', str(own / 'nginx.conf'), '-g', 'daemon off;'], stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (server.terminate(), server.communicate(timeout=10)))
        end = time.monotonic() + 30
        while not list(own.glob('*.pid')):
            if server.poll() is not None:
                return server.stderr.read() or f'code {server.returncode}'
            self.assertLess(time.monotonic(), end, 'nginx did not start in 30 seconds')
            time.sleep(0.05)
        return ''

    def get(self, path):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            c.request('GET', path)
            r = c.getresponse()
            return r.status, r.read().decode(), {k.lower(): v for k, v in r.getheaders()}
        finally:
            c.close()

    def assertPage(self, path, page, status=200):
        self.assertEqual(self.get(path)[:2], (status, f'<html>{page}</html>'), path)

    def assertMissing(self, *paths):
        for path in paths:
            status, body, _ = self.get(path)
            self.assertEqual(status, 404, path)
            self.assertNotIn('index.html', body)

    def test_several_pages(self):
        for template in ('html', 'static'):
            with self.subTest(template):
                self.serve('index.html', 'team.html', 'about/index.html', 'assets/a.js', 'assets/m.mjs', '.git/config', '.secret.html', '.well-known/x', template=template)
                self.assertPage('/', 'index.html')
                self.assertPage('/team', 'team.html')
                self.assertPage('/team.html', 'team.html')
                self.assertPage('/about/', 'about/index.html')
                self.assertPage('/.well-known/x', '.well-known/x')
                status, _, headers = self.get('/about?a=1')
                self.assertEqual((status, headers['location']), (301, '/about/?a=1'), 'no port of the container, no http://')
                self.assertMissing('/nope', '/nope/', '/assets', '/assets/', '/assets/none.js', '/.git/config', '/.secret.html', '/.secret', '/%0d%0aX:1')
                self.assertEqual(self.get('/assets/m.mjs')[2]['content-type'], 'application/javascript; charset=utf-8')
                self.assertEqual(self.get('/')[2]['content-type'], 'text/html; charset=utf-8')
                self.assertNotIn('/', self.get('/')[2]['server'], 'its version is not said')

    def test_a_single_page_app(self):
        """Its page answers for every address, except a file that is missing: an old script must never be a page."""
        self.serve('index.html', '200.html', 'assets/a.js')
        for path in ('/shop', '/shop/12', '/shop/', '/assets', '/user/jane.doe'):
            self.assertPage(path, '200.html')
        self.assertPage('/', 'index.html')
        self.assertEqual([self.get(p)[0] for p in ('/assets/old.js', '/logo.png', '/.git/config')], [404] * 3)

    def test_a_404_page(self):
        self.serve('index.html', '404.html')
        for path in ('/nope', '/nope.js', '/a/b/'):
            self.assertPage(path, '404.html', status=404)

    def test_what_a_browser_keeps(self):
        self.serve('index.html', '_astro/x.css', 'assets/index-DkVy1x2_.js', 'assets/index-Dk-y1x2a.js', 'assets/my-document.css', 'assets/logo.png')
        kept = {p for p in ('/', '/_astro/x.css', '/assets/index-DkVy1x2_.js', '/assets/index-Dk-y1x2a.js', '/assets/my-document.css', '/assets/logo.png')
                if 'immutable' in self.get(p)[2]['cache-control']}
        self.assertEqual(kept, {'/_astro/x.css', '/assets/index-DkVy1x2_.js'})
        status, _, headers = self.get('/')
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        c.request('GET', '/', headers={'If-None-Match': headers['etag']})
        self.assertEqual(c.getresponse().status, 304)
        c.close()


if __name__ == '__main__':
    unittest.main()
