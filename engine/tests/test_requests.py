"""What is asked on the dashboard. Most tests here play someone who took over its container, and writes anything in the folder."""
import contextlib
import json
import os
import re
import signal
import threading
import time
import unittest
from unittest import mock

from support import ENGINE, SHOP, Case, Shop, app_log_errors, commits, contract_errors, repos_errors
from sites import cli, config as settings, dashboard, newsite, requests, store
from sites.errors import UserError
from sites.shell import CommandFailed

EVERY = ['new', 'redeploy', 'rollback']
BLOG = {'project': 'blog', 'repo': 'me/blog', 'branch': 'main', 'domain': 'blog.example.com', 'aliases': []}


def new_id(n):
    return f'{n:032x}'


class Asked(Case):
    """A site that runs, a folder where the dashboard writes, and a systemd that only remembers what it was told to start."""

    def setUp(self):
        super().setUp()
        self.launched, self.count = [], 0
        self.use(Shop(self, letters='ab'))
        for target, value in (('sites.requests.launch', self.launched.append), ('sites.requests.PAUSE', 0), ('sites.branch.refusal', lambda *args: None),
                              ('sites.cli.Branch', lambda config, deployer, site: self.shop.branch), ('sites.newsite.look', self.files_of)):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        # A pipe that blocks would keep the test waiting for ever.
        signal.signal(signal.SIGALRM, lambda *args: self.fail('it waits'))
        signal.alarm(60)
        self.addCleanup(signal.alarm, 0)

    def use(self, shop, allow=EVERY):
        """The same config, with requests allowed and the folder in the temporary one."""
        self.shop, self.folder = shop, self.tmp / 'requests'
        self.folder.mkdir(mode=0o700, exist_ok=True)
        data = json.loads(shop.config.file.read_text())
        data['paths']['requests'], data['requests'], data['github'] = str(self.folder), {'allow': allow}, {'app': '123'}
        shop.config.file.write_text(json.dumps(data))
        self.config = shop.deployer.config = settings.load(shop.config.file)
        self.tools = cli.Tools(self.config, shop.docker)
        self.tools.deployer = shop.deployer
        self.repos()

    # What GitHub gives of the repo of a new site. An error: it cannot be read.
    repo_files = {'package.json': '{"dependencies": {"next": "16.0.0"}}', 'package-lock.json': ''}

    def files_of(self, config, site):
        if isinstance(self.repo_files, Exception):
            raise self.repo_files
        return self.repo_files

    def start(self):
        with self.quiet():
            self.shop.started()

    def repos(self, *names):
        """The list GitHub gave, as `sites report` keeps it."""
        self.config.deploys_folder.joinpath('repos.json').write_text(json.dumps({'version': 1, 'at': requests.now_ms(), 'install': None, 'repos': [
            {'name': n, 'branch': 'main', 'private': True, 'project': None} for n in names or ('me/shop', 'Me/Blog')]}))

    def request(self, kind='redeploy', project='shop', **more):
        self.count += 1
        data = {'version': 1, 'id': new_id(self.count), 'at': requests.now_ms(), 'by': 'me', 'kind': kind, 'project': project, **more}
        return {k: v for k, v in data.items() if v is not ...}

    def ask(self, *args, **more):
        """Written as the dashboard does."""
        data = self.request(*args, **more)
        self.write(data['id'] if isinstance(data.get('id'), str) else new_id(self.count), json.dumps(data))
        return data

    def ask_new(self, **more):
        return self.ask('new', **{**BLOG, **more})

    def write(self, id, text):
        aside = self.folder / f'{id}.tmp'
        aside.write_bytes(text if isinstance(text, bytes) else text.encode())
        aside.rename(self.folder / f'{id}.json')

    def look(self):
        """One run of what systemd starts. Returns the last requests, as the dashboard sees them."""
        with self.quiet() as out:
            requests.watch(self.tools)
        self.said = out.getvalue()
        return self.last()

    def last(self):
        return self.state(self.config)['requests']['last'] if (self.config.deploys_folder / 'state.json').exists() else []

    def act(self, id=None):
        with self.quiet() as out:
            requests.act(self.tools, id or self.launched[-1])
        self.said = out.getvalue()
        return next((line for line in self.last() if line['id'] == (id or self.launched[-1])), None)  # None: newer ones took its place

    def assertRefused(self, why, project='shop'):
        """Refused with this reason, and nothing was done."""
        before = self.config.file.read_text(), list(self.shop.docker.calls)
        line = self.look()[0]
        self.assertEqual(line['status'], 'refused')
        self.assertRegex(line['message'], why)
        self.assertEqual((self.config.file.read_text(), self.shop.docker.calls, self.launched), (*before, []))
        self.assertEqual(sorted(p.name for p in self.config.sites_folder.iterdir()), ['shop'])
        return line


class Folder(Asked):
    """What root does with the files."""

    def setUp(self):
        super().setUp()
        self.start()

    def test_a_link_is_not_followed(self):
        """Its target holds a good request. It is not read, not removed, and the link is gone."""
        good = self.request()
        target = self.tmp / 'elsewhere.json'
        target.write_text(json.dumps(good))
        (self.folder / f'{good["id"]}.json').symlink_to(target)
        self.assertRefused('not a request')
        self.assertTrue(target.exists())
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_the_folder_is_a_link(self):
        real = self.tmp / 'real'
        self.folder.rename(real)
        self.folder.symlink_to(real)
        with self.assertRaisesRegex(UserError, 'cannot be read'):
            requests.take(self.folder)

    def test_a_folder_where_everybody_writes(self):
        self.ask()
        self.folder.chmod(0o777)
        with self.assertRaisesRegex(UserError, 'every user of this server'):
            requests.take(self.folder)
        self.assertEqual(len(list(self.folder.iterdir())), 1)

    def test_a_pipe_does_not_block(self):
        os.mkfifo(self.folder / f'{new_id(1)}.json')
        self.count = 1
        self.assertRefused('not a request')
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_second_link_to_a_file(self):
        good = self.request()
        other = self.tmp / 'secret.json'
        other.write_text(json.dumps(good))
        os.link(other, self.folder / f'{good["id"]}.json')
        self.assertRefused('not a request')
        self.assertTrue(other.exists())

    def test_a_file_too_big(self):
        """One byte too many, then 100 GB that take no room on the disk."""
        good = self.ask()
        padded = json.dumps(good).ljust(requests.SIZE + 1)
        self.write(good['id'], padded)
        self.assertRefused('not a request')
        with open(self.folder / f'{new_id(50)}.json', 'wb') as f:
            f.truncate(100 * 1024 ** 3)
        self.assertRefused('not a request')
        self.write(new_id(51), json.dumps({**good, 'id': new_id(51)}).ljust(requests.SIZE))
        self.assertEqual(self.look()[0]['status'], 'running', '8 KB is not too much')

    def test_a_file_replaced_between_the_list_and_the_opening(self):
        """It was a plain file when it was listed. Then a link to a secret, a pipe or a folder has its name."""
        secret = self.tmp / 'secret'
        secret.write_text('{"version": 1}')
        real = requests.oldest
        for swap in (lambda path: path.symlink_to(secret), os.mkfifo, os.mkdir):
            good = self.ask()
            path = self.folder / f'{good["id"]}.json'

            def oldest(here):
                names = real(here)
                path.unlink()
                swap(path)
                return names
            with self.subTest(swap), mock.patch.object(requests, 'oldest', oldest):
                self.assertIn(requests.take(self.folder), ({good['id']: None}, {}))
        self.assertTrue(secret.exists())

    def test_a_file_that_cannot_be_removed_is_never_acted_on(self):
        self.ask()
        with mock.patch.object(requests.os, 'unlink', mock.Mock(side_effect=PermissionError)):
            self.look()
        self.assertEqual((self.launched, self.last()), ([], []))

    def test_the_file_leaves_before_anything_is_done(self):
        seen = []
        with mock.patch.object(requests, 'launch', lambda id: seen.append(list(self.folder.iterdir()))):
            self.ask()
            self.look()
        self.assertEqual(seen, [[]])

    def test_folders_never_take_the_place_of_requests(self):
        """Root cannot remove them without risk: they stay, and nothing waits behind them."""
        for n in range(100, 200):
            (self.folder / f'{new_id(n)}.json' / 'inside').mkdir(parents=True)
        self.ask()
        self.assertEqual([line['status'] for line in self.look()], ['running'])
        self.assertEqual(len(list(self.folder.iterdir())), 100)

    def test_other_names_are_not_read(self):
        good = json.dumps(self.request())
        names = [f'{new_id(1)}.tmp', f'{new_id(1)}.json.bak', f'{"A" * 32}.json', f'{"0" * 31}.json', '..json', f'{new_id(1)}.json\n', f'.{new_id(1)}.json']
        for name in names:
            (self.folder / name).write_text(good)
        self.assertEqual(self.look(), [])
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), sorted(names))

    def test_thousands_of_files(self):
        """A few at a time, the oldest first, and a run that ends."""
        for n in range(400):
            path = self.folder / f'{new_id(n)}.json'
            path.write_text('{}')
            os.utime(path, (n, n))
        self.assertEqual(list(requests.take(self.folder)), [new_id(n) for n in range(20)])
        self.assertEqual(len(self.look()), 20)
        self.assertEqual(len(list(self.folder.iterdir())), 400 - 20 - 20 * requests.PASSES)
        self.assertEqual(len(json.loads(self.config.requests_file.read_text())), 20)

    def test_a_folder_that_someone_fills(self):
        """The list itself has a limit: root never reads a million names."""
        seen, real = [], os.scandir

        @contextlib.contextmanager
        def scandir(here):
            with real(here) as entries:
                yield (seen.append(entry) or entry for entry in entries)
        for n in range(60):
            (self.folder / f'junk-{n}').touch()
        with mock.patch.object(requests, 'SEEN', 50), mock.patch.object(requests.os, 'scandir', scandir):
            requests.take(self.folder)
        self.assertEqual(len(seen), 50)

    def test_two_readers_at_once(self):
        """systemd and a person: each request is taken by one of them."""
        ids = [self.ask()['id'] for _ in range(20)]
        found, start = [], threading.Barrier(4)

        def reader():
            start.wait()
            requests.one_pass(self.tools)
        with mock.patch.object(requests, 'answer', lambda tools, id, data: found.append(id)):
            threads = [threading.Thread(target=reader) for _ in range(4)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(sorted(found), ids)


class Content(Asked):
    """What is written in the files."""

    def setUp(self):
        super().setUp()
        self.start()

    def assertWrong(self, why, data, id=None, now=None):
        """Read from bytes like a file, and refused before anything else is looked at. What it held is shown nowhere."""
        now = now or requests.now_ms()
        data = requests.parse(json.dumps(data).encode())
        id = id or new_id(self.count)
        said = requests.wrong(id, data, now)
        self.assertRegex(said or 'nothing is wrong', why)
        shown = json.dumps([said, requests.line_of(id, data, now)], ensure_ascii=False)
        self.assertNotRegex(shown, r'owned|[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]')

    def test_a_good_one(self):
        for data in (self.request(), self.request(by=None), self.request(by='me@example.com'), self.request('rollback', release='20260101T000000'), self.request('new', **BLOG)):
            self.assertIsNone(requests.wrong(data['id'], data, requests.now_ms()))

    def test_what_is_not_a_request(self):
        for n, raw in enumerate((b'', b'{', b'null', b'[]', b'"redeploy"', b'\xff\xfe', b'[' * 8000, b'{"a":' * 1600, b'{"at": ' + b'9' * 5000 + b'}', b'\x00' * 100), 100):
            with self.subTest(raw[:10]):
                self.assertEqual(requests.parse(raw), {})
        self.write(new_id(n), raw)
        self.assertRefused('not a request')

    def test_fields(self):
        """One wrong field is enough."""
        evil = '\x1b]0;owned\x07\x1b[2J<script>'
        for more, why in (
                ({'version': 2}, '"version"'), ({'version': True}, '"version"'), ({'version': 1.0}, '"version"'), ({'at': str(time.time())}, '"at"'),
                ({'at': 1e400}, '"at"'), ({'at': True}, '"at"'), ({'at': float('nan')}, '"at"'), ({'by': evil}, '"by"'), ({'by': '\ud800'}, '"by"'), ({'by': ['me']}, '"by"'),
                ({'by': 'x' * 61}, '"by"'), ({'kind': evil}, 'not a request'), ({'kind': ['new']}, 'not a request'), ({'kind': 'start'}, 'not a request'), ({'kind': 'env'}, 'not a request'),
                ({'project': '../../etc'}, 'a name is made of'), ({'project': 'shop\n'}, 'a name is made of'), ({'project': '-rf'}, 'a name is made of'), ({'project': evil}, 'a name is made of'),
                ({'project': None}, 'a name is made of'), ({evil: 1}, 'does not have the fields'), ({'force': True}, 'does not have the fields'), ({'release': '20260101T000000'}, 'does not have the fields'),
                ({'by': ...}, 'does not have the fields'), ({'project': ...}, 'does not have the fields')):
            with self.subTest(more):
                self.assertWrong(why, self.request(**more))
        self.ask(**{evil: evil}, by=evil)
        self.assertRefused('does not have the fields')
        for shown in (self.said, self.config.requests_file.read_text(), (self.config.deploys_folder / 'state.json').read_text()):
            self.assertNotRegex(shown, r'owned|[\x00-\x08\x0b-\x1f\x7f-\x9f]')

    def test_an_id_that_is_not_the_name_of_the_file(self):
        self.assertWrong('the name of its file', self.request(), id=new_id(77))
        self.assertWrong('the name of its file', self.request(id='../../x'))

    def test_too_old_or_from_the_future(self):
        for shift in (-11 * 60_000, 5 * 60_000, 10 ** 30, -10 ** 30):
            with self.subTest(shift):
                self.assertWrong('more than 10 minutes ago', self.request(at=requests.now_ms() + shift))
        self.ask(at=requests.now_ms() - 11 * 60_000)
        self.assertRefused('more than 10 minutes ago')

    def test_the_same_request_twice(self):
        good = self.ask()
        self.look()
        self.act()
        self.write(good['id'], json.dumps(good))
        self.assertEqual([line['status'] for line in self.look()], ['done'])
        self.assertEqual(len(self.launched), 1)

    def test_a_release_with_a_path(self):
        for release in ('../../../etc/passwd', '20260101T000000/..', '--force', '', None, 5, '２０２６０１０１T００００００'):
            with self.subTest(release):
                self.assertWrong('"release"', self.request('rollback', release=release))

    def test_words_of_a_new_site(self):
        for more, why in (({'domain': 'x.com`) || Host(`y.com'}, 'a domain is'), ({'domain': 'https://x.com'}, 'a domain is'), ({'domain': '../x.com'}, 'a domain is'), ({'aliases': 'x.com'}, 'a domain is'),
                          ({'aliases': [None]}, 'a domain is'), ({'branch': '--upload-pack=sh'}, 'not the name of a branch'), ({'branch': 'a/../b'}, 'not the name of a branch'),
                          ({'branch': 'a\x1b[2J'}, 'not the name of a branch'), ({'env': {'KEY': 'value'}}, 'does not have the fields'), ({'template': 'dockerfile'}, 'does not have the fields'),
                          ({'aliases': ...}, 'does not have the fields'), ({'repo': 'https://github.com/me/blog.git'}, 'written me/shop'), ({'repo': 'git@github.com:me/blog.git'}, 'written me/shop'),
                          ({'repo': 'me/blog --upload-pack=sh'}, 'written me/shop'), ({'repo': '../blog'}, 'written me/shop'), ({'repo': ['me/blog']}, 'written me/shop')):
            with self.subTest(more):
                self.assertWrong(why, self.request('new', **{**BLOG, **more}))


class Allowed(Asked):
    def test_off_by_default(self):
        """The folder is not even opened, and the dashboard shows no button."""
        self.use(Shop(self), allow=[])
        self.start()
        self.ask()
        self.assertEqual(self.look(), [])
        self.assertEqual(self.state(self.config)['requests'], {'allowed': [], 'last': []})
        self.assertEqual(len(list(self.folder.iterdir())), 1)
        self.assertEqual(settings.Config({}).requests_allow, [])

    def test_each_kind_by_its_name(self):
        self.use(Shop(self), allow=['rollback'])
        self.start()
        self.ask()
        self.assertRefused('does not allow "redeploy"')
        self.ask_new()
        self.assertRefused('does not allow "new"')
        self.assertEqual(self.state(self.config)['requests']['allowed'], ['rollback'])

    def test_a_typo_in_the_config(self):
        for allow, why in ((['deploy'], "'deploy' is not one of new, redeploy, rollback"), ('new', 'must be a list'), ([1], 'list of texts')):
            with self.subTest(allow), self.assertRaisesRegex(UserError, why):
                settings.Config({'requests': {'allow': allow}})

    def test_a_unit_that_is_stopped_is_said(self):
        """Only when it is useful: someone who allows nothing has nothing to turn on."""
        with mock.patch.object(cli.subprocess, 'run', lambda args, **kw: mock.Mock(returncode=3)):
            for allow, said in ((EVERY, True), ([], False)):
                self.use(Shop(self), allow=allow)
                with self.quiet() as out:
                    cli.main(['status'], self.tools)
                for unit in ('sites-requests.path', 'sites-requests.timer'):
                    self.assertEqual(f'{unit} is stopped: systemctl enable --now {unit}' in out.getvalue(), said)


class Deployments(Asked):
    """Redeploy and rollback."""

    def setUp(self):
        super().setUp()
        self.start()

    def test_redeploy(self):
        asked, before = self.ask(), self.shop.docker.running
        line = self.look()[0]
        self.assertEqual((line['id'], line['kind'], line['project'], line['by'], line['status'], line['message']), (asked['id'], 'redeploy', 'shop', 'me', 'running', None))
        self.assertEqual((self.launched, self.shop.docker.running), ([asked['id']], before), 'given to another process')
        self.assertEqual((self.act()['status'], len(self.shop.state.history())), ('done', 2))
        self.assertNotEqual(self.shop.docker.running, before)

    def test_rollback(self):
        first = self.shop.docker.running
        self.shop.deploy('c')
        self.ask('rollback', release=first)
        self.look()
        self.assertEqual(self.act()['status'], 'done')
        self.assertEqual((self.shop.docker.running, self.shop.last()['status']), (first, 'restored'))

    def test_a_release_that_does_not_exist(self):
        self.ask('rollback', release='20200101T000000')
        self.look()
        line = self.act()
        self.assertEqual((line['status'], line['message']), ('failed', '20200101T000000 never went live'))

    def test_what_the_dashboard_shows_when_it_fails(self):
        """The reason, without a value of the env files, in one line."""
        self.shop.site.runtime_env.write_text('API_KEY=my_live_51HxYzVerySecret\n')
        running = self.shop.docker.running
        for step in ('build', 'up'):
            self.shop.docker.broken, self.shop.docker.says = {step: True}, 'line 1:\n API_KEY=my_live_51HxYzVerySecret \x1b[31mis wrong'
            self.ask() if step == 'build' else self.ask('rollback', release=self.shop.state.history()[0]['id'])
            self.look()
            if step == 'up':
                self.shop.docker.running = '20300101T000000'
            line = self.act()
            self.assertEqual(line['status'], 'failed')
            self.assertNotRegex(line['message'], r'[\x00-\x1f]|sk_live')
            self.assertNotIn('sk_live', self.config.requests_file.read_text() + self.said)
            if step == 'build':
                self.assertEqual((line['message'], self.shop.docker.running), ('the build failed', running))

    def test_a_commit_that_is_refused(self):
        """What was refused before is still refused: a request approves nothing."""
        self.shop.docker.broken = {'build': True}
        self.shop.repo.commits += commits('c')
        self.shop.do(self.shop.branch.poll)
        self.shop.docker.broken = {}
        self.ask()
        self.look()
        with mock.patch('sites.branch.refusal', lambda *args: mock.Mock(commit='c' * 40, reason='not signed by GitHub')):
            line = self.act()
        self.assertEqual(line['status'], 'failed')
        self.assertIn('not signed by GitHub', line['message'])

    def test_a_site_that_is_not_ours_or_not_started(self):
        self.ask(project='nothing')
        self.assertRefused('there is no site named nothing')
        self.shop.state.update(trusted=None)
        self.ask()
        self.assertRefused('was never started: sites start shop')

    def test_requests_for_a_busy_site_do_not_pile_up(self):
        first = [self.ask() for _ in range(5)][0]
        for n, path in enumerate(sorted(self.folder.iterdir())):
            os.utime(path, (n, n))
        lines = self.look()
        self.assertEqual([line['status'] for line in lines], ['refused'] * 4 + ['running'])
        self.assertIn('something else was asked for shop', lines[0]['message'])
        self.assertEqual(self.launched, [first['id']])
        self.act()
        self.ask()
        self.assertEqual((self.look()[0]['status'], len(self.launched)), ('running', 2), 'once it ended, the next one is taken')

    def test_a_site_built_by_the_timer(self):
        with store.lock(self.shop.site):
            self.shop.state.set_building({'id': '20270101T000000', 'since': requests.now_ms(), 'commit': 'a' * 40, 'title': 'x', 'pr': 1})
            self.ask()
            self.assertRefused('already being deployed')
            self.assertEqual(self.project(self.config)['building']['id'], '20270101T000000')

    def test_the_timer_that_only_looks_at_github_is_not_a_build(self):
        """It holds the lock for a second or two: the request waits for it, like the commands."""
        first = self.shop.docker.running
        self.shop.deploy('c')
        running = self.shop.docker.running
        for kind, more in (('redeploy', {}), ('rollback', {'release': first})):
            self.ask(kind, **more)
            with self.subTest(kind), store.lock(self.shop.site):
                self.assertEqual(self.look()[0]['status'], 'running')
                with mock.patch.object(requests, 'lock', lambda site: store.lock(site, wait=0)):
                    line = self.act()
                self.assertEqual((line['status'], self.shop.docker.running), ('failed', running))
                self.assertIn('another deployment is running', line['message'])

    def test_a_long_build_blocks_nobody(self):
        """The first site builds. The next requests, for other sites, are read and start too, up to a limit."""
        data = json.loads(self.config.file.read_text())
        data['sites'].update({name: {**SHOP, 'domain': f'{name}.example.com', 'aliases': []} for name in ('b', 'c', 'd')})
        self.config.file.write_text(json.dumps(data))
        self.tools.config = self.shop.deployer.config = self.config = settings.load(self.config.file)
        for name in ('b', 'c', 'd'):
            store.State(self.config.site(name)).update(trusted='a' * 40)
            newsite.write_files(self.config.site(name), 'nextjs')
        building, end = threading.Event(), threading.Event()

        def build(*args, **kw):
            building.set()
            end.wait(30)
            return {'status': 'ready', 'reason': None}
        self.ask()
        self.look()
        with mock.patch.object(self.shop.branch, 'redeploy', build), self.quiet():
            thread = threading.Thread(target=requests.act, args=(self.tools, self.launched[0]))
            thread.start()
            building.wait(30)
            for name in ('b', 'c', 'd'):
                self.ask(project=name)
                requests.watch(self.tools)
            lines = self.last()
            with self.assertRaisesRegex(UserError, 'no request of this id'):
                requests.act(self.tools, self.launched[0])  # the same one, a second time
            end.set()
            thread.join()
        self.assertEqual([(line['project'], line['status']) for line in lines], [('d', 'refused'), ('c', 'running'), ('b', 'running'), ('shop', 'running')])
        self.assertIn('3 requests are already being done', lines[0]['message'])
        self.assertEqual(self.last()[-1]['status'], 'done')

    def test_a_request_is_done_once(self):
        self.ask()
        self.look()
        self.act()
        for id in (self.launched[0], new_id(999), '../../x'):
            with self.subTest(id), self.assertRaisesRegex(UserError, 'no request of this id'):
                requests.act(self.tools, id)

    def test_systemd_does_not_answer(self):
        self.ask()
        with mock.patch.object(requests, 'launch', mock.Mock(side_effect=CommandFailed(['systemctl', 'start'], 'Failed to connect to bus'))):
            line = self.look()[0]
        self.assertEqual((line['status'], line['message']), ('failed', 'it could not be started: systemctl failed: Failed to connect to bus'))

    def test_what_systemd_is_told(self):
        """The id only: nothing of the request is in a command line."""
        mock.patch.stopall()
        with mock.patch.object(requests, 'run') as run:
            requests.launch(new_id(1))
        self.assertEqual(run.call_args.args[0], ['systemctl', 'start', '--no-block', f'sites-requests@{new_id(1)}.service'])

    def test_a_shutdown_or_a_bug_is_written(self):
        """The next request is not refused for ever because of a line that says "running"."""
        for stop in (SystemExit(143), ZeroDivisionError()):
            self.ask()
            self.look()
            with self.subTest(stop), mock.patch.object(self.shop.branch, 'redeploy', mock.Mock(side_effect=stop)), self.assertRaises(type(stop)):
                self.act()
            self.assertEqual((self.last()[0]['status'], self.last()[0]['message']), ('failed', 'it was stopped before its end'))

    def test_a_power_cut(self):
        for started, why in ((None, 'could not be started'), (1, 'stopped before its end')):
            self.ask()
            self.look()
            with requests.ledger(self.config) as lines:
                lines[0]['started'] = started and requests.now_ms()
            self.assertEqual(self.look()[0]['status'], 'running', 'a process that starts takes a moment')
            with requests.ledger(self.config) as lines:
                lines[0].update(at=lines[0]['at'] - 120_000, started=started and lines[0]['at'] - 100_000)
            if started:
                with store.lock(self.shop.site):
                    self.assertEqual(self.look()[0]['status'], 'running', 'a build may last')
            line = self.look()[0]
            self.assertEqual(line['status'], 'failed')
            self.assertIn(why, line['message'])

    def test_a_flood_does_not_lose_what_runs(self):
        good = self.ask()
        self.look()
        for n in range(100, 160):
            self.write(new_id(n), '{}')
        self.look()
        self.assertEqual(len(self.last()), 20)
        self.act(good['id'])
        kept = json.loads(self.config.requests_file.read_text())
        self.assertNotIn('running', [line['status'] for line in kept])
        self.assertEqual(len(self.shop.state.history()), 2)

    def test_the_command(self):
        self.ask()
        with self.quiet():
            self.assertEqual(cli.main(['requests'], self.tools), 0)
            self.assertEqual(cli.main(['requests', self.launched[0]], self.tools), 0)
            self.assertEqual(cli.main(['requests', self.launched[0]], self.tools), 1)
        self.assertEqual(self.last()[0]['status'], 'done')


class New(Asked):
    def test_it_is_prepared_like_sites_new(self):
        asked = self.ask_new(aliases=['www.blog.example.com'])
        self.assertEqual((self.look()[0]['status'], self.launched), ('running', [asked['id']]), 'given to another process')
        self.assertNotIn('blog', settings.load(self.config.file).sites)
        line = self.act()
        self.assertEqual(line['status'], 'done')
        self.assertIn('Next.js', line['message'])
        config = settings.load(self.config.file)
        site = config.site('blog')
        self.assertEqual((site.repo, site.branch, site.domain, site.aliases), ('https://github.com/Me/Blog.git', 'main', 'blog.example.com', ['www.blog.example.com']))
        self.assertEqual(sorted(f.name for f in site.folder.iterdir()), ['Dockerfile', 'Dockerfile.dockerignore', 'build.env', 'compose.yml', 'runtime.env'])
        self.assertFalse((config.folder / 'keys').exists(), 'the app reads the repo: no key to add')
        project = self.project(self.config, 'blog')
        self.assertEqual((project['status'], project['current'], project['auto']), ('stopped', None, False))

    def test_it_cannot_open_a_folder_of_this_server_to_previews(self):
        """Root does it, with `sites previews <site> allow`. A request that says so is refused whole, and a site starts with none."""
        for more in ({'previews': {'contexts': ['/srv/articles']}}, {'contexts': ['/srv/articles']}):
            self.ask_new(**more)
            self.assertEqual(self.look()[0]['status'], 'refused')
        self.assertEqual(self.launched, [])
        self.ask_new()
        self.look()
        self.act()
        self.assertEqual(settings.load(self.config.file).site('blog').previews['contexts'], [])
        self.assertNotIn('contexts', self.config.file.read_text())

    def test_the_template_comes_from_the_repo(self):
        self.repo_files = {'package.json': '{"scripts": {"build": "vite build"}, "devDependencies": {"vite": "7.0.0"}}', 'package-lock.json': '', 'vite.config.js': ''}
        self.ask_new()
        self.look()
        self.assertEqual(self.act()['status'], 'done')
        folder = settings.load(self.config.file).site('blog').folder
        self.assertEqual(newsite.prepared_with(settings.load(self.config.file).site('blog')), 'static', sorted(f.name for f in folder.iterdir()))

    def test_a_repo_that_cannot_be_read(self):
        self.repo_files = CommandFailed(['git'], 'Repository not found')
        self.ask_new()
        self.look()
        line = self.act()
        self.assertEqual(line['status'], 'done')
        self.assertIn('could not be read (Repository not found), so a Next.js app is assumed', line['message'])

    def test_a_repo_that_is_not_a_site(self):
        self.repo_files = {'notes.txt': ''}
        self.ask_new()
        self.look()
        line = self.act()
        self.assertEqual(line['status'], 'refused')
        self.assertIn('The site was not added', line['message'])
        self.assertNotIn('blog', settings.load(self.config.file).sites)

    def test_it_never_starts(self):
        """Not by the request, not by the poll, not by a redeploy or a rollback asked next."""
        self.ask_new()
        self.look()
        self.act()
        self.launched.clear()
        for kind, more in (('redeploy', {}), ('rollback', {'release': '20260101T000000'})):
            self.ask(kind, 'blog', **more)
            self.assertIn('was never started: sites start blog', self.look()[0]['message'])
        mock.patch.stopall()
        with self.quiet():
            self.assertEqual(cli.main(['poll'], cli.Tools(settings.load(self.config.file), self.shop.docker)), 0)
        self.assertEqual((self.shop.docker.calls, self.shop.docker.running, self.launched, self.routes()), ([], None, [], {}))

    def test_what_is_left_of_an_old_site(self):
        """Its state says which commit is trusted: with it, the poll would start the new site. Its folder can hold secrets."""
        state, folder = self.config.state_folder / 'blog', self.config.sites_folder / 'blog'
        for left in (state / 'state.json', folder / 'runtime.env'):
            left.parent.mkdir()
            left.write_text('{}')
            self.ask_new()
            line = self.look()[0]
            self.assertEqual((line['status'], self.launched), ('refused', []))
            self.assertIn(f'{left.parent} is there from another time', line['message'])
            left.unlink()
            left.parent.rmdir()
        self.ask_new(project='deploys')
        self.assertRefused('is there from another time')

    def test_a_clone_that_is_left_is_harmless(self):
        """`sites new` on a repo it cannot use leaves one. The person can correct the request and ask again."""
        (self.config.state_folder / 'blog/repo.git').mkdir(parents=True)
        (self.config.state_folder / 'blog/lock').touch()
        self.ask_new()
        self.look()
        self.assertEqual(self.act()['status'], 'done')

    def test_a_name_that_is_taken(self):
        self.ask_new(project='shop', repo='me/shop')
        self.assertRefused('already a site named shop')

    def test_a_repo_out_of_the_list(self):
        for repo in ('me/secret', 'someone/public', 'me/..'):
            with self.subTest(repo):
                self.ask_new(repo=repo)
                self.assertRefused(f'does not read {repo}')
        (self.config.deploys_folder / 'repos.json').unlink()
        self.ask_new()
        self.assertRefused('does not read me/blog')

    def test_without_the_app(self):
        data = json.loads(self.config.file.read_text())
        self.config.file.write_text(json.dumps({**data, 'github': {}}))
        self.ask_new()
        self.assertRefused('no GitHub App')

    def test_a_domain_of_another_site(self):
        for more in ({'domain': 'www.example.com'}, {'domain': 'example.com'}, {'aliases': ['example.com']}):
            with self.subTest(more):
                self.ask_new(**more)
                self.assertRefused('example.com is already used by shop')

    def test_two_at_once_for_one_domain(self):
        """Both are read before one of them is done: each one looks again when its turn comes."""
        ids = [self.ask_new(project=name)['id'] for name in ('blog', 'blog-2')]
        self.assertEqual([line['status'] for line in self.look()], ['running'] * 2)
        self.assertEqual(self.act(ids[0])['status'], 'done')
        line = self.act(ids[1])
        self.assertEqual((line['status'], line['message']), ('refused', 'blog.example.com is already used by blog'))
        self.assertEqual(list(settings.load(self.config.file).sites), ['shop', 'blog'])
        self.assertFalse((self.config.sites_folder / 'blog-2').exists())

    def test_two_at_once_write_the_config(self):
        """Neither loses the site of the other."""
        ids = [self.ask_new(project=name, domain=f'{name}.example.com')['id'] for name in ('blog', 'blog-2')]
        self.look()
        first, write = threading.Event(), newsite.write_json

        def slowly(*args):
            first.set()
            time.sleep(0.2)
            write(*args)

        def one(id):
            tools = cli.Tools(settings.load(self.config.file), self.shop.docker)
            tools.deployer = mock.Mock()
            requests.act(tools, id)
        with mock.patch.object(newsite, 'write_json', slowly), self.quiet():
            threads = [threading.Thread(target=one, args=(id,)) for id in ids]
            threads[0].start()
            first.wait(30)
            threads[1].start()
            for thread in threads:
                thread.join()
        self.assertEqual(list(settings.load(self.config.file).sites), ['shop', 'blog', 'blog-2'])

    def test_a_domain_of_a_route_of_someone_else(self):
        """The dashboard itself, for instance."""
        (self.tmp / 'opt/proxy/routes/old.yml').write_text('rule: "Host(`Dash.example.com`) || Host(`old.example.com`)"\n')
        for more in ({'domain': 'dash.example.com'}, {'aliases': ['old.example.com']}):
            with self.subTest(more):
                self.ask_new(**more)
                self.assertRefused('already used by a route of the proxy')

    def test_what_the_config_refuses(self):
        before = self.config.file.read_text()
        self.ask_new(aliases=['blog.example.com'])
        self.look()
        line = self.act()
        self.assertEqual((line['status'], self.config.file.read_text()), ('refused', before))
        self.assertIn('cannot redirect to itself', line['message'])
        self.assertFalse((self.config.sites_folder / 'blog').exists())

    def test_the_config_is_not_filled_without_end(self):
        with mock.patch.object(requests, 'PREPARED', 3):
            for n in range(3):  # "shop" was not started either
                self.ask_new(project=f'blog-{n}', domain=f'blog-{n}.example.com')
            self.look()
            for id in list(self.launched):  # all three were read before the first one was done
                self.act(id)
            self.assertEqual(sorted(line['status'] for line in self.last()), ['done', 'done', 'refused'])
            self.ask_new(project='blog-3', domain='blog-3.example.com')
            self.assertIn('3 sites already wait for their first start', self.look()[0]['message'])
        self.assertEqual(len(self.launched), 3)

    def test_what_a_person_changed_meanwhile_stays(self):
        """The config is read again at the last moment, not when the process started."""
        self.ask_new()
        self.look()
        data = json.loads(self.config.file.read_text())
        data['server']['name'] = 'renamed'
        self.config.file.write_text(json.dumps(data))
        self.act()
        written = json.loads(self.config.file.read_text())
        self.assertEqual((written['server']['name'], list(written['sites'])), ('renamed', ['shop', 'blog']))

    def test_a_full_disk(self):
        self.ask_new()
        self.look()
        with mock.patch.object(newsite, 'write_files', mock.Mock(side_effect=OSError(28, 'No space left on device'))):
            line = self.act()
        self.assertEqual(line['status'], 'failed')
        self.assertIn('No space left', line['message'])

    def test_a_bug_in_one_check(self):
        """It is said, and the request read with it is still done: both files are out of the folder already."""
        self.start()
        self.ask_new()
        self.ask()
        with mock.patch.object(requests, 'refusal_of_new', mock.Mock(side_effect=ZeroDivisionError('x'))):
            lines = self.look()
        self.assertEqual({line['kind']: line['status'] for line in lines}, {'new': 'refused', 'redeploy': 'running'})

    def test_a_power_cut(self):
        """There is no lock of a site to look at yet: it gets ten minutes."""
        self.ask_new()
        self.look()
        for ago, status in ((300_000, 'running'), (700_000, 'failed')):
            with requests.ledger(self.config) as lines:
                lines[0]['started'] = requests.now_ms() - ago
            self.assertEqual(self.look()[0]['status'], status)


class Repos(Asked):
    """repos.json. What GitHub answers is tested in test_github.py."""
    LISTED = [{'name': 'me/Shop', 'branch': 'main', 'private': True}, {'name': 'me/blog', 'branch': None, 'private': None}]

    def setUp(self):
        super().setUp()
        self.file = self.config.deploys_folder / 'repos.json'
        self.file.unlink()
        self.config.app.about = mock.Mock(return_value={'html_url': 'https://github.com/apps/my-server'})
        self.config.app.listed = mock.Mock(return_value=self.LISTED)

    def read(self):
        found = json.loads(self.file.read_text())
        self.assertEqual(repos_errors(found), [])
        return found

    def test_the_list(self):
        dashboard.write_repos(self.config)
        found = self.read()
        self.assertEqual(found['repos'], [{'name': 'me/Shop', 'branch': 'main', 'private': True, 'project': 'shop'}, {'name': 'me/blog', 'branch': None, 'private': None, 'project': None}])
        self.assertEqual(found['install'], 'https://github.com/apps/my-server/installations/new')
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o644)

    def test_github_is_asked_every_ten_minutes(self):
        for _ in range(3):
            dashboard.write_repos(self.config)
        self.assertEqual(self.config.app.listed.call_count, 1)
        self.file.write_text(json.dumps({**self.read(), 'at': requests.now_ms() - 601_000}))
        dashboard.write_repos(self.config)
        self.assertEqual(self.config.app.listed.call_count, 2)

    def test_after_a_new_site(self):
        """Its project is in the list at once, without a question to GitHub: whoever writes requests cannot make us ask it."""
        dashboard.write_repos(self.config)
        self.ask_new()
        with mock.patch('sites.github.ask', mock.Mock(side_effect=AssertionError('GitHub was asked'))):
            self.look()
            self.assertEqual(self.act()['status'], 'done')
        self.assertEqual([r['project'] for r in self.read()['repos']], ['shop', 'blog'])

    def test_github_does_not_answer(self):
        """The old list stays, and the report of the minute ends well."""
        dashboard.write_repos(self.config)
        old = {**self.read(), 'at': requests.now_ms() - 601_000}
        self.file.write_text(json.dumps(old))
        self.config.app.listed.side_effect = CommandFailed(['GitHub', '/app'], 'no answer')
        with self.quiet() as out:
            self.assertEqual(cli.main(['report'], self.tools), 0)
        self.assertIn('the list of repos stays as it was', out.getvalue())
        self.assertEqual(self.read(), old)

    def test_the_names_of_private_repos_are_not_given_for_nothing(self):
        dashboard.write_repos(self.config)
        for change in ({'requests': {'allow': ['redeploy']}}, {'github': {}}):
            self.repos()
            data = json.loads(self.config.file.read_text())
            dashboard.write_repos(settings.Config({**data, **change}, self.config.file))
            self.assertFalse(self.file.exists())

    def test_an_address_that_is_not_github(self):
        self.config.app.about.return_value = {'html_url': 'javascript:alert(1)'}
        dashboard.write_repos(self.config)
        self.assertIsNone(self.read()['install'])


class Agreement(Case):
    """The document, the units and the code say the same thing."""
    DOCUMENT = (ENGINE.parent / 'docs/deploys.md').read_text(encoding='utf8')

    def test_the_examples_of_the_document(self):
        state, repos, request, log = (json.loads(block) for block in re.findall(r'```json\n(.*?)```', self.DOCUMENT, re.S))
        self.assertEqual((contract_errors(state), repos_errors(repos), app_log_errors(log)), ([], [], []))
        self.assertIsNone(requests.wrong(request['id'], request, request['at']))
        for kind in requests.MORE:
            self.assertIn(f'| `{kind}` |', self.DOCUMENT)
        self.assertEqual(tuple(requests.MORE), settings.REQUESTS)

    def test_the_checks_see_a_mistake(self):
        state = json.loads(re.search(r'```json\n(.*?)```', self.DOCUMENT, re.S)[1])
        for change in (lambda d: d.update(version=1), lambda d: d.pop('requests'), lambda d: d['requests']['last'][0].update(release='x'), lambda d: d['requests']['last'][0].update(status='waiting'),
                       lambda d: d['requests'].update(allowed=['env']), lambda d: d['requests']['last'].append(d['requests']['last'][0]), lambda d: d['projects'][0].update(building={'since': d['at']})):
            document = json.loads(json.dumps(state))
            change(document)
            self.assertNotEqual(contract_errors(document), [])

    def test_the_units(self):
        """The folder that systemd watches is the one of the config, and the one install.sh makes."""
        system, folder = ENGINE / 'system', str(settings.Config({}).requests_folder)
        self.assertIn(f'PathChanged={folder}\n', (system / 'sites-requests.path').read_text())
        self.assertIn(folder.removeprefix('/'), (ENGINE / 'install.sh').read_text())
        self.assertTrue((system / 'sites-requests.service').exists())
        self.assertIn('ExecStart=/usr/local/bin/sites requests\n', (system / 'sites-requests.service').read_text())
        self.assertIn('StartLimitIntervalSec=0', (system / 'sites-requests.service').read_text())
        one, poll = (system / 'sites-requests@.service').read_text(), (system / 'sites-poll.service').read_text()
        self.assertIn('ExecStart=/usr/local/bin/sites requests %i\n', one)
        for line in ('TimeoutStartSec=3600', 'TimeoutStopSec=300', 'KillMode=mixed'):
            self.assertIn(line, one)
            self.assertIn(line, poll)


if __name__ == '__main__':
    unittest.main()
