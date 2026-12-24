"""The config, and everything made from it for a new site: its folder, its key, its routes."""
import http.server
import json
import os
import shutil
import stat
import subprocess
import threading
import time
import unittest
from unittest import mock

from support import SHOP, Case, FakeDocker, FakeVisitors
from sites import config as settings, deploy, envfiles, newsite, proxy, store
from sites.branch import Branch
from sites.errors import UserError

REPO = 'git@github.com:me/shop.git'


class New(Case):
    def add(self, config, **kw):
        given = {'template': 'nextjs', 'repo': REPO, 'branch': 'main', 'domains': ['www.example.com', 'example.com'], **kw}
        return newsite.add(config, given.pop('name', 'shop'), **given)

    def test_what_is_written(self):
        config, site, written = self.add(self.configure())
        self.assertEqual(sorted(written), ['Dockerfile', 'Dockerfile.dockerignore', 'build.env', 'compose.yml', 'runtime.env'])
        compose = (site.folder / 'compose.yml').read_text()
        self.assertNotIn('{{', compose)
        for line in ('container_name: site-shop', 'name: site-shop', f'dockerfile: {site.folder}/Dockerfile', f'file: {site.folder}/build.env'):
            self.assertIn(line, compose)
        for name, mode in {'runtime.env': 0o600, 'build.env': 0o600, 'compose.yml': 0o644}.items():
            self.assertEqual(stat.S_IMODE((site.folder / name).stat().st_mode), mode, name)
        self.assertEqual(stat.S_IMODE(config.file.stat().st_mode), 0o600)
        self.assertEqual(json.loads(config.file.read_text())['sites']['shop'], {
            'repo': REPO, 'branch': 'main', 'domain': 'www.example.com', 'aliases': ['example.com'], 'port': 3000, 'check': {'pages': ['/'], 'sitemap': '/sitemap.xml'}})
        self.assertEqual(settings.load(config.file).site('shop').domain, 'www.example.com')

    def test_twice(self):
        """Nothing that exists is written again, and what the person wrote in the config stays."""
        config, site, _ = self.add(self.configure())
        site.runtime_env.write_text('KEY=mine\n')
        (site.folder / 'Dockerfile').unlink()
        data = json.loads(config.file.read_text())
        data['sites']['shop']['check']['pages'] = ['/', '/about']
        config.file.write_text(json.dumps(data))
        config, site, written = self.add(settings.load(config.file), domains=['other.example.com'])
        self.assertEqual(written, ['Dockerfile'])
        self.assertEqual(site.runtime_env.read_text(), 'KEY=mine\n')
        self.assertEqual((site.domain, site.check['pages']), ('www.example.com', ['/', '/about']))

    def test_every_template(self):
        self.assertEqual(newsite.templates(), ['dockerfile', 'html', 'nextjs', 'node', 'static'])
        config = self.configure()
        for n, template in enumerate(newsite.templates()):
            config, site, _ = self.add(config, name=template, template=template, domains=[f'{template}.example.com'], repo=f'git@github.com:me/{template}.git')
            compose = (site.folder / 'compose.yml').read_text()
            self.assertNotIn('{{', compose)
            # What a site is never allowed, whatever its app.
            for rule in ('user: "1000:1000"', 'read_only: true', 'cap_drop: [ALL]', 'no-new-privileges:true', 'mem_limit:', 'cpus:', 'pids_limit:', 'networks: [edge]'):
                self.assertIn(rule, compose, template)
            for never in ('ports:', 'privileged', 'docker.sock', 'network_mode', 'cap_add'):
                self.assertNotIn(never, compose, template)

    def test_a_port_and_a_public_repo(self):
        config, site, _ = self.add(self.configure(), port=4000, repo='https://github.com/me/shop')
        self.assertEqual((site.port, site.repo_name), (4000, 'me/shop'))
        self.assertIsNone(newsite.deploy_key(site))

    def test_refused_before_anything_is_written(self):
        config = self.configure({'blog': {**SHOP, 'domain': 'blog.example.com', 'aliases': []}})
        before = config.file.read_text()
        for wrong, reason in (({'name': '../etc'}, 'a name is made of'), ({'name': 'Shop'}, 'a name is made of'), ({'name': '-rf'}, 'a name is made of'),
                              ({'template': 'rails'}, 'no template named'), ({'repo': 'git@github.com:me/x.git --upload-pack=sh'}, 'must look like'),
                              ({'repo': 'file:///etc'}, 'must look like'), ({'branch': '--upload-pack=sh'}, 'is not a branch'), ({'branch': 'a..b'}, 'is not a branch'),
                              ({'domains': ['www.example.com`) || Host(`x.com']}, 'is not a domain'), ({'domains': ['https://example.com']}, 'is not a domain'),
                              ({'domains': ['blog.example.com']}, 'belongs to both'), ({'port': 99999}, 'is not a port')):
            with self.subTest(wrong), self.assertRaisesRegex(UserError, reason):
                self.add(config, **wrong)
        self.assertEqual(config.file.read_text(), before)
        self.assertEqual([p.name for p in config.sites_folder.iterdir()], ['blog'])

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'needs ssh-keygen')
    def test_deploy_key(self):
        _, site, _ = self.add(self.configure())
        key = newsite.deploy_key(site)
        self.assertTrue(key.startswith('ssh-ed25519 '))
        self.assertEqual(newsite.deploy_key(site), key, 'the same one the second time')
        self.assertEqual(stat.S_IMODE(site.key.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(site.key.parent.stat().st_mode), 0o700)
        self.assertNotIn('PRIVATE', key)


def package(**fields):
    return json.dumps(fields)


LOCK = {'package-lock.json': ''}


class Detect(Case):
    def found(self, template, files, **settings):
        """detect() says this template, and what it returns is a config the engine accepts."""
        found = newsite.detect(files)
        self.assertEqual(found.template, template, found.why)
        for sentence in found.why:
            self.assertNotRegex(sentence, r'[.\n]$')
        if template:
            _, site, _ = newsite.add(self.configure(), 'shop', template, REPO, 'main', ['www.example.com'], more=found.settings)
            self.assertEqual({k: site.settings[k] for k in settings}, settings)
        return found

    def test_next(self):
        next_app = {**LOCK, 'package.json': package(dependencies={'next': '16'}, scripts={'build': 'next build', 'start': 'next start'})}
        check = {**settings.SITE['check'], 'sitemap': None}
        self.found('nextjs', next_app, port=3000, check=check)
        for sitemap in ('app/sitemap.ts', 'src/app/(site)/sitemap.js', 'app/sitemap.xml/route.ts', 'public/sitemap.xml', 'pages/sitemap.xml.tsx'):
            self.found('nextjs', {**next_app, sitemap: ''}, check={**check, 'sitemap': '/sitemap.xml'})
        self.found('nextjs', {**next_app, 'app/blog/sitemap.ts': '', 'tests/sitemap.xml': ''}, check=check)
        self.assertIn('--template dockerfile', self.found('nextjs', {**next_app, 'Dockerfile': 'FROM node'}).why[1])

    def test_files_made_to_be_slow_to_read(self):
        """A pattern that starts again at each character takes minutes on a file of 500 KB, while every other request waits."""
        next_app = package(dependencies={'next': '16'})
        for files in ({'Dockerfile': '\n' * 60_000}, {'package.json': next_app, 'next.config.js': '\n' * 60_000}, {'package.json': next_app, 'next.config.js': '/* ' * 40_000}):
            before = time.monotonic()
            newsite.detect(files)
            self.assertLess(time.monotonic() - before, 2, str(files)[:60])
        before = time.monotonic()
        self.assertEqual(newsite.variables({'.env.example': 'A="' + '\n' * 200_000}), ['A'])
        self.assertLess(time.monotonic() - before, 2)

    def test_next_built_into_files(self):
        next_app = {**LOCK, 'package.json': package(dependencies={'next': '16'}, scripts={'build': 'next build', 'start': 'next start'})}
        self.found('static', {**next_app, 'next.config.ts': "export default { output: 'export' }"}, port=8080)
        for config in ("// output: 'export'\nexport default {}", "/* output: 'export' */", "export default { output: 'standalone' }", ''):
            self.found('nextjs', {**next_app, 'next.config.mjs': config})

    def test_tools_that_make_files(self):
        for tool, start in {'vite': 'vite', 'astro': 'astro dev', 'react-scripts': 'react-scripts start', '@docusaurus/core': 'docusaurus start', '@11ty/eleventy': 'npm run dev',
                            '@angular/core': 'ng serve', 'gatsby': 'gatsby develop', '@sveltejs/adapter-static': 'vite preview'}.items():
            with self.subTest(tool):
                self.found('static', {**LOCK, 'index.html': '', 'package.json': package(devDependencies={tool: '1', 'vite': '1'}, scripts={'build': 'x', 'start': start})}, port=8080)
        self.assertIn('no "build" script', self.found('static', {**LOCK, 'package.json': package(devDependencies={'vite': '1'})}).why[1])
        self.found('static', {**LOCK, 'package.json': package(scripts={'build': 'node build.js'})})
        astro = {**LOCK, 'package.json': package(dependencies={'astro': '6', '@astrojs/sitemap': '4'}, scripts={'build': 'astro build'})}
        self.found('static', astro, check={**settings.SITE['check'], 'sitemap': '/sitemap-index.xml'})

    def test_node_servers(self):
        for scripts, tools in (({'start': 'node server.js'}, {'express': '5'}), ({'start': 'NODE_ENV=production node dist/index.js', 'build': 'vite build'}, {'vite': '1', 'express': '5'}),
                               ({'start': 'nest start', 'start:prod': 'node dist/main', 'build': 'nest build'}, {'@nestjs/core': '11'}), ({'build': 'nuxt build'}, {'nuxt': '4'}),
                               ({'start': 'astro dev', 'build': 'astro build'}, {'astro': '6', '@astrojs/node': '9'}), ({'start': 'fastify start -l info app.js'}, {'fastify': '5'})):
            with self.subTest(scripts):
                self.assertEqual(len(self.found('node', {**LOCK, 'package.json': package(dependencies=tools, scripts=scripts)}, port=3000).why), 1)
        self.found('node', {**LOCK, 'package.json': package(dependencies={'express': '5'}), 'server.js': ''})
        self.found('static', {**LOCK, 'package.json': package(dependencies={'nuxt': '4'}, scripts={'build': 'nuxt generate'})})

    def test_made_for_another_host(self):
        """The person hears it before the first build."""
        for tool, wanted in {'@astrojs/vercel': '@astrojs/node', '@sveltejs/adapter-auto': '@sveltejs/adapter-node'}.items():
            found = self.found('node', {**LOCK, 'package.json': package(devDependencies={'astro': '6', 'vite': '7', tool: '1'}, scripts={'build': 'x'})})
            self.assertIn(f'replace that adapter by {wanted}', found.why[1])
        self.assertIn('"start" script', self.found('node', {**LOCK, 'package.json': package(devDependencies={'@sveltejs/adapter-node': '1'}, scripts={'build': 'vite build'})}).why[1])

    def test_a_lock_file_is_asked_for_before_the_build(self):
        files = {'package.json': package(dependencies={'next': '16'})}
        self.assertIn('commit package-lock.json', self.found('nextjs', files).why[1])
        for lock in newsite.LOCKS:
            self.assertEqual(len(self.found('nextjs', {**files, lock: ''}).why), 1)

    def test_a_dockerfile(self):
        self.found('dockerfile', {'Dockerfile': 'FROM python\nEXPOSE 9000\nFROM scratch\nexpose 5000/tcp\n', 'requirements.txt': ''}, port=5000)
        self.assertIn('8080 is assumed', self.found('dockerfile', {'Dockerfile': 'FROM python\n# EXPOSE 1\nEXPOSE $PORT\nEXPOSE 99999'}, port=8080).why[0])
        self.found('dockerfile', {'Dockerfile': '', 'package.json': package(devDependencies={'vite': '1'}, scripts={'build': 'x'})})

    def test_plain_files(self):
        self.found('html', {'index.html': '', 'README.md': '', 'sitemap.xml': ''}, port=8080, subdir='.', check={**settings.SITE['check'], 'sitemap': '/sitemap.xml'})
        self.found('html', {'index.html': '', 'package.json': package(devDependencies={'prettier': '3'}, scripts={'format': 'prettier -w .'})})

    def test_in_a_folder(self):
        self.assertIn('in the folder public', self.found('html', {'README.md': '', 'public/index.html': ''}, subdir='public').why[0])
        web = {'web/package.json': package(dependencies={'next': '16'}), 'web/package-lock.json': '', 'web/app/sitemap.ts': ''}
        self.found('nextjs', {**web, 'docs/a.md': '', '.github/index.html': '', 'node_modules/index.html': ''}, subdir='web', check={**settings.SITE['check'], 'sitemap': '/sitemap.xml'})
        self.assertIn('(api, web). Name the one to put online: --subdir', self.found(None, {**web, 'api/Dockerfile': 'FROM python'}).why[0])

    def test_nothing_known(self):
        for files, reason in (({}, 'no Dockerfile'), ({'README.md': ''}, 'no Dockerfile'), ({'requirements.txt': '', 'templates/index.html': ''}, 'a Python app'),
                              ({'_config.yml': '', 'index.html': ''}, 'a Jekyll app'), ({'package.json': package(name='x')}, 'no Dockerfile'),
                              ({'package.json': package(workspaces=['apps/*'], scripts={'build': 'turbo build'}), 'apps/web/package.json': ''}, 'several packages in one repo')):
            with self.subTest(reason):
                self.assertIn(reason, self.found(None, files).why[0])

    def test_whatever_a_repo_holds(self):
        """A repo can hold anything: an answer comes, never an error, and its words are not repeated."""
        for text in ('', 'null', '[]', '"x"', '{', '[' * 100_000, package(scripts='x', dependencies=['next']), package(scripts={'start': 3, 'build': None}, workspaces=True), '\x1b[2J'):
            newsite.detect({'package.json': text, 'Dockerfile/x': text, '/': text, '': text, 'a\x1b[2J/index.html': ''})
        self.assertNotIn('\x1b', ''.join(newsite.detect({'a\x1b[2J/index.html': '', 'b/index.html': '', 'c/index.html': ''}).why))


class Prepare(Case):
    """With a real git repo in the place of github.com."""

    def setUp(self):
        super().setUp()
        self.origin = self.tmp / 'origin'
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)

    def github(self, files, *addresses, branch='trunk'):
        """These files are the last commit of the repo, which answers at these addresses only."""
        git = ['git', '-C', str(self.origin), '-c', 'user.name=me', '-c', 'user.email=me@example.com', '-c', 'commit.gpgsign=false']
        if not self.origin.exists():
            subprocess.run(['git', 'init', '-q', '-b', branch, str(self.origin)], check=True)
        for name, text in files.items():
            (self.origin / name).parent.mkdir(parents=True, exist_ok=True)
            (self.origin / name).write_text(text)
        subprocess.run([*git, 'add', '-A'], check=True)
        subprocess.run([*git, 'commit', '-q', '-m', 'x', '--allow-empty'], check=True)
        # Any other address leads to a folder that does not exist: nothing here ever goes on the network.
        places = {'https://github.com/': f'{self.tmp}/nowhere/', 'git@github.com:': f'{self.tmp}/nowhere/', **{a: str(self.origin) for a in addresses}}
        os.environ['GIT_CONFIG_COUNT'] = str(len(places))
        for n, (address, place) in enumerate(places.items()):
            os.environ.update({f'GIT_CONFIG_KEY_{n}': f'url.{place}.insteadOf', f'GIT_CONFIG_VALUE_{n}': address})

    def prepare(self, config, repo='me/shop', branch='', domains=('www.example.com',), **kw):
        return newsite.prepare(config, 'shop', repo, branch, list(domains), **kw)

    VITE = {**LOCK, 'package.json': package(devDependencies={'vite': '7'}, scripts={'build': 'vite build'})}
    HTTPS = 'https://github.com/me/shop.git'

    def test_one_file_under_thousands_of_names(self):
        self.github({f'app{i:03}/package.json': '{}' for i in range(205)}, self.HTTPS)
        config = self.configure({'shop': {**SHOP, 'repo': self.HTTPS, 'branch': 'trunk'}})
        found = newsite.look(config, config.site('shop'))
        self.assertEqual((len(found), sum(map(bool, found.values()))), (205, 200))

    def test_what_a_person_saves_while_the_repo_is_read(self):
        """For instance to take a right away from the dashboard, because of what they just saw there."""
        self.github(self.VITE, self.HTTPS)
        config, look = self.configure(requests={'allow': ['new']}), newsite.look

        def meanwhile(*args):
            data = json.loads(config.file.read_text())
            config.file.write_text(json.dumps({**data, 'requests': {'allow': []}}))
            return look(*args)
        with mock.patch.object(newsite, 'look', meanwhile):
            self.prepare(config)
        written = json.loads(config.file.read_text())
        self.assertEqual((written['requests'], list(written['sites'])), ({'allow': []}, ['shop']))

    def test_a_public_repo_needs_no_key(self):
        self.github({**self.VITE, '.env.example': 'VITE_NAME=an example value\n# a comment\nAPI_KEY=\n'}, self.HTTPS)
        made = self.prepare(self.configure())
        self.assertEqual((made.template, made.key, made.unread, made.site.repo, made.site.branch), ('static', None, None, self.HTTPS, 'trunk'))
        self.assertEqual((envfiles.names(made.site.build_env), envfiles.waiting(made.site.build_env), envfiles.waiting(made.site.runtime_env)), ([], ['VITE_NAME', 'API_KEY'], []))
        self.assertNotIn('an example value', made.site.build_env.read_text())
        self.assertEqual(settings.load(made.config.file).site('shop').port, 8080)
        self.assertTrue((made.site.state / 'repo.git').is_dir(), 'the first start fetches only what is new')
        self.assertEqual(stat.S_IMODE(made.site.state.stat().st_mode), 0o700)

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'needs ssh-keygen')
    def test_a_private_repo_then_the_same_command(self):
        """The first time nobody can read it: Next.js is assumed. Once the key is on GitHub, the template is corrected."""
        self.github(self.VITE)
        made = self.prepare(self.configure())
        self.assertEqual((made.template, made.found, made.site.repo, made.site.branch), ('nextjs', None, REPO, 'main'))
        self.assertTrue(made.key.startswith('ssh-ed25519 '))
        made.site.runtime_env.write_text('KEY=mine\n')
        data = json.loads(made.config.file.read_text())
        data['sites']['shop'].update(auto=False, branch='trunk')
        made.config.file.write_text(json.dumps(data))

        self.github({}, REPO)
        again = self.prepare(settings.load(made.config.file), branch='trunk')
        self.assertEqual((again.template, again.key, again.site.port, again.site.auto), ('static', made.key, 8080, False))
        self.assertIn('nginx', (again.site.folder / 'Dockerfile').read_text())
        self.assertEqual(again.site.runtime_env.read_text(), 'KEY=mine\n')
        self.assertEqual(self.prepare(again.config, branch='trunk').written, [])

    def test_a_name_that_is_taken(self):
        """The site there would stay as it is, and the person would believe that it changed."""
        self.github(self.VITE, self.HTTPS, 'https://github.com/me/shpo.git')
        made = self.prepare(self.configure(), 'me/shpo')
        before = made.config.file.read_text()
        with self.assertRaisesRegex(UserError, 'already here: me/shpo, branch trunk, on www.example.com.*"repo": "https://github.com/me/shop.git" under "shop"'):
            self.prepare(made.config, 'me/shop')
        with self.assertRaisesRegex(UserError, '"domain": "new.example.com"'):
            self.prepare(made.config, 'me/shpo', domains=['new.example.com'])
        with self.assertRaisesRegex(UserError, '"branch": "dev"'):
            self.prepare(made.config, 'me/shpo', branch='dev')
        self.assertEqual(made.config.file.read_text(), before)
        self.assertEqual(self.prepare(made.config, 'me/shpo', branch='trunk').written, [])

        store.State(made.site).update(trusted='f' * 40)
        with self.assertRaisesRegex(UserError, 'take another name$'):
            self.prepare(made.config, 'me/shop')

    def test_what_an_older_site_left(self):
        """Taken out of the config by hand: its history and its commit would be those of the new site."""
        self.github(self.VITE, self.HTTPS)
        made = self.prepare(self.configure())
        store.State(made.site).update(trusted='f' * 40)
        config = self.configure()
        with self.assertRaisesRegex(UserError, 'older site named shop'):
            self.prepare(config)
        self.assertEqual(settings.load(config.file).sites, {})

    def answering(self, code):
        """A github.com on this computer that gives this answer to everything."""
        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(code)
                if code == 401:
                    self.send_header('WWW-Authenticate', 'Basic realm="GitHub"')
                self.end_headers()

            def log_message(self, *args):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Answer)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        os.environ.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0=f'url.http://127.0.0.1:{server.server_port}/.insteadOf', GIT_CONFIG_VALUE_0='https://github.com/')

    def test_github_asks_who_is_there_or_does_not_answer(self):
        """A private repo needs a key, and git never asks a password. A GitHub that is down says nothing about the repo."""
        config = self.configure()
        self.answering(401)
        self.assertEqual(newsite.address(config, 'shop', 'me/shop'), REPO)
        self.answering(503)
        with self.assertRaisesRegex(UserError, 'GitHub does not answer.*503.*Nothing was changed'):
            self.prepare(config)
        self.assertEqual((config.file.read_text(), (config.folder / 'keys').exists()), (self.configure().file.read_text(), False))

    def test_then_the_first_start(self):
        """The clone made to look at the repo is the one the start goes on with, and a commit that came in between is taken."""
        self.github(self.VITE, self.HTTPS)
        made = self.prepare(self.configure())
        self.github({'new.txt': 'later'}, self.HTTPS)
        docker = FakeDocker()
        branch = Branch(made.config, deploy.Deployer(made.config, docker, FakeVisitors(docker)), made.site)
        with store.lock(made.site, wait=0), self.quiet():
            entry = branch.start()
        self.assertEqual((entry['status'], docker.running, docker.source['new.txt']), ('ready', entry['id'], 'later'))
        self.assertEqual(branch.state.get('trusted'), branch.repo.commit('trunk'))
        self.assertTrue(newsite.started(made.site))

    def test_the_files_of_a_person_stay(self):
        """A file that was changed, or a site that was started, keeps its template."""
        self.github(self.VITE, self.HTTPS)
        config = self.configure({'shop': {**SHOP, 'branch': 'trunk'}})
        site = config.site('shop')
        store.State(site).update(trusted='f' * 40)
        self.assertEqual(self.prepare(config).written, [])
        store.State(site).update(trusted=None)
        (site.folder / 'compose.yml').write_text('mine')
        self.assertEqual(self.prepare(config).written, [])
        self.assertIn('next', (site.folder / 'Dockerfile').read_text())

    def test_the_person_decides(self):
        self.github(self.VITE, self.HTTPS)
        made = self.prepare(self.configure(), template='node', port=4000)
        self.assertEqual((made.template, made.found.template, made.site.port), ('node', 'static', 4000))
        self.assertIn('PORT: "4000"', (made.site.folder / 'compose.yml').read_text())

    def test_a_folder_of_the_repo(self):
        self.github({**{f'apps/web/{k}': v for k, v in self.VITE.items()}, 'apps/api/Dockerfile': 'FROM python'}, self.HTTPS)
        with self.assertRaisesRegex(UserError, 'no Dockerfile'):
            self.prepare(self.configure())
        made = self.prepare(self.configure(), subdir='apps/web/')
        self.assertEqual((made.template, made.site.subdir), ('static', 'apps/web'))

    def test_nothing_is_written_when_it_cannot_go_on(self):
        self.github({'go.mod': ''}, self.HTTPS)
        config = self.configure()
        before = config.file.read_text()
        for kw, reason in (({}, 'a Go app'), ({'branch': 'nope'}, 'me/shop has no branch nope'), ({'template': 'rails'}, 'no template named'), ({'subdir': '../x'}, 'must stay inside'),
                           ({'domains': ['https://x']}, 'is not a domain'), ({'template': 'html', 'port': 99999}, 'is not a port')):
            with self.subTest(reason), self.assertRaisesRegex(UserError, reason):
                self.prepare(config, **kw)
        self.assertEqual((config.file.read_text(), list(config.sites_folder.iterdir())), (before, []))

    def test_a_link_is_not_followed(self):
        self.github({'x': ''}, self.HTTPS)
        (self.origin / 'package.json').symlink_to('/etc/passwd')
        self.github({'index.html': ''}, self.HTTPS)
        self.assertEqual(self.prepare(self.configure()).template, 'html')


class Settings(Case):
    def refused(self, reason, **data):
        with self.assertRaisesRegex(UserError, reason):
            settings.Config(data)

    def test_a_typo_is_never_silent(self):
        self.refused('unknown setting: realeases', realeases={})
        self.refused('unknown setting: sites.shop.check.page', sites={'shop': {**SHOP, 'check': {'page': []}}})
        self.refused('releases.keep must be a number', releases={'keep': '5'})
        self.refused('sites.shop.auto must be true or false', sites={'shop': {**SHOP, 'auto': 'no'}})
        self.refused('sites.shop.aliases must be a list of texts', sites={'shop': {**SHOP, 'aliases': [1]}})
        self.refused('proxy.mode must be', proxy={'mode': 'nginx'})
        self.refused('2 or more', releases={'keep': 1})

    def test_paths_stay_where_they_should(self):
        for subdir in ('/etc', '../other', 'a/../../b'):
            self.refused('must stay inside the repo', sites={'shop': {**SHOP, 'subdir': subdir}})
        self.refused('must start with /', sites={'shop': {**SHOP, 'check': {'pages': ['about']}}})

    def test_what_can_be_ignored(self):
        site = settings.Config({'sites': {'shop': {**SHOP, 'subdir': 'apps/shop', 'ignore': ['docs', 'apps/admin', '*.md', 'apps/shop/docs']}}}).site('shop')
        self.assertEqual(site.ignore[2], '*.md')
        self.assertEqual(settings.Config({'sites': {'shop': SHOP}}).site('shop').ignore, [], 'everything is built unless it is said')
        for path in ('/docs', '../docs', 'docs/../app', '', '*', '.', '**/*', './', 'a\nb'):
            self.refused('is not a path of the repo', sites={'shop': {**SHOP, 'ignore': [path]}})
        for path in ('apps', 'apps/', 'apps/shop'):
            self.refused('no merge would be deployed', sites={'shop': {**SHOP, 'subdir': 'apps/shop', 'ignore': [path]}})
        self.refused('sites.shop.ignore must be a list', sites={'shop': {**SHOP, 'ignore': 'docs'}})

    def test_names_for_docker(self):
        for key, value in dict(container='--privileged', project='Web', service='a b', network='a/b', image='Old:latest').items():
            self.refused(f'docker.{key}: .* is not a name Docker accepts', sites={'shop': {**SHOP, 'docker': {key: value}}})

    def test_two_sites_never_share_a_container_or_images(self):
        other = {**SHOP, 'domain': 'b.example.com', 'aliases': []}
        for key, value in dict(container='site-shop', image='sites/shop', project='site-shop').items():
            self.refused('belongs to both', sites={'shop': SHOP, 'blog': {**other, 'docker': {key: value}}})
        self.refused('container trial-shop belongs to both', sites={'shop': SHOP, 'blog': {**other, 'docker': {'container': 'trial-shop'}}})
        self.refused('is the proxy', sites={'shop': {**SHOP, 'docker': {'container': 'traefik'}}})

    def test_files(self):
        with self.assertRaisesRegex(UserError, 'run engine/install.sh first'):
            settings.load(self.tmp / 'nowhere.json')
        (self.tmp / 'c.json').write_text('{"sites": {},}')
        with self.assertRaisesRegex(UserError, 'is not valid JSON'):
            settings.load(self.tmp / 'c.json')


class RouteFiles(Case):
    def test_content(self):
        site = self.configure({'shop': {**SHOP, 'aliases': ['example.com', 'example.org'], 'port': 8080}}).site('shop')
        files = proxy.routes(site)
        self.assertIn('rule: "Host(`www.example.com`)"', files['shop.yml'])
        self.assertIn('url: "http://site-shop:8080"', files['shop.yml'])
        for name, domain in (('shop_aliases', 'example.com'), ('shop_aliases_2', 'example.org')):  # one certificate each
            self.assertIn(f'    {name}:\n      rule: "Host(`{domain}`)"\n      middlewares: [', files['shop_aliases.yml'])
        self.assertIn('replacement: "https://www.example.com/${1}"', files['shop_aliases.yml'])
        for text in files.values():
            self.assertNotIn('{{', text)
            self.assertTrue(text.startswith(proxy.OURS))

    @unittest.skipUnless(shutil.which('ruby'), 'needs a YAML reader (ruby)')
    def test_every_yaml_file_can_be_read(self):
        """Python has no YAML reader of its own."""
        config = self.configure({'shop': SHOP, 'bare': {**SHOP, 'domain': 'bare.example.com', 'aliases': ['b.example.com'], 'middlewares': []}})
        texts = [t for s in config.sites.values() for t in proxy.routes(s).values()]
        texts += [(s.folder / 'compose.yml').read_text() for s in config.sites.values()]
        texts += [newsite.files(config.site('shop'), template)['compose.yml'] for template in newsite.templates()]
        texts += [f.read_text() for folder in ('proxy', 'tunnel') for f in (newsite.TEMPLATES.parent / folder).rglob('*.yml')]
        done = subprocess.run(['ruby', '-ryaml', '-rjson', '-e', 'puts JSON.dump(JSON.parse(STDIN.read).map { |t| YAML.load(t) })'],
                              input=json.dumps(texts), capture_output=True, text=True, env={**os.environ, 'LANG': 'en_US.UTF-8'})
        self.assertEqual(done.returncode, 0, done.stderr)
        read = json.loads(done.stdout)
        self.assertEqual(read[1]['http']['routers']['shop_aliases']['middlewares'][-1], 'shop_aliases')
        self.assertEqual(read[2]['http']['routers']['bare']['middlewares'], [])
        self.assertEqual(len(read), len(texts))


if __name__ == '__main__':
    unittest.main()
