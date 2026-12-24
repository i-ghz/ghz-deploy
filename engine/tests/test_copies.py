"""Several copies of a site, and the switch between two versions that run side by side."""
import contextlib
import json
import os
import pathlib
import shutil
import signal
import subprocess
import tempfile
import unittest
from unittest import mock

from support import SHOP, Case, Shop
from sites import check, cli, deploy, proxy, store
from sites.errors import StepFailed, UserError

GROUP_A, GROUP_B = ['copy-shop-a1', 'copy-shop-a2'], ['copy-shop-b1', 'copy-shop-b2']

# What this engine wrote before a site could have copies. One byte more, and an update would write every route again.
ROUTE = '''# Written by `sites connect` from /etc/sites/config.json: change the config, not this file.
http:
  routers:
    shop:
      rule: "Host(`www.example.com`)"
      middlewares: [ratelimit@file, headers@file, compress@file, wait@file]
      service: shop
  services:
    shop:
      loadBalancer:
        servers: [{ url: "http://site-shop:3000" }]
'''


def cpus(count):
    return mock.patch('sites.config.os.cpu_count', lambda: count)


class Copies(Case):
    def setUp(self):
        super().setUp()
        patch = cpus(8)
        patch.start()
        self.addCleanup(patch.stop)

    def shop(self, copies=2):
        """A new server each time: a test may need several."""
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='sites-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        return Shop(self, settings={'copies': copies} if copies > 1 else {})

    def change(self, shop, **settings):
        """The person changes the config. Same server, same history."""
        data = json.loads(shop.config.file.read_text())
        data['sites']['shop'].update(settings)
        config = self.configure(data['sites'])
        shop.config = shop.deployer.config = shop.branch.config = config
        shop.site = shop.branch.site = config.site('shop')

    def serves(self, shop, names, release):
        """Visitors get this release, from exactly these containers, and nothing else runs."""
        self.assertEqual(proxy.serving(shop.site), names)
        self.assertEqual(shop.visitors.reached(shop.site), release)
        self.assertEqual((sorted(shop.docker.groups), shop.docker.running), ([], release) if names == ['site-shop'] else (names, None))
        self.assertIsNone(shop.state.get('beside'))
        self.assertIsNone(shop.state.get('switching'))
        self.assertIsNone(shop.docker.trial)


class OneCopy(Copies):
    """The default. A server in service must see no change when the engine is updated."""

    def test_the_route_is_the_same_to_the_byte(self):
        shop = self.shop(1).started()
        self.assertEqual(self.routes()['shop.yml'], ROUTE)
        self.assertIsNone(proxy.put(shop.config, shop.site), 'nothing to write')

    def test_the_same_steps(self):
        shop = self.shop(1).started()
        shop.docker.calls.clear()
        entry = shop.deploy('b')
        self.assertEqual([c for c in shop.docker.calls if c[0] != 'cache'], [('build', entry['id']), ('trial', entry['id']), ('up', entry['id'])])
        self.assertNotIn('beside', json.loads(shop.state.file.read_text()))
        self.serves(shop, ['site-shop'], entry['id'])


class Settings(Copies):
    def test_how_many(self):
        for count, most in ((1, 1), (2, 2), (4, 4), (64, 8), (None, 1)):
            with self.subTest(count), cpus(count):
                self.configure({'shop': {**SHOP, 'copies': most}})
                for wrong in (0, -1, most + 1):
                    with self.assertRaisesRegex(UserError, f'sites.shop.copies must be from 1 to {most}'):
                        self.configure({'shop': {**SHOP, 'copies': wrong}})
        with self.assertRaisesRegex(UserError, 'copies must be a number'):
            self.configure({'shop': {**SHOP, 'copies': True}})

    def test_names_never_meet_those_of_another_site(self):
        names = [(s.group(letter), *s.group_names(letter)) for s in self.configure({
            name: {**SHOP, 'domain': f'{name}.example.com', 'aliases': [], 'copies': 2} for name in ('shop', 'shop-a', 'shop-a1', 'shop-b')}).sites.values() for letter in 'ab']
        flat = [n for group in names for n in group]
        self.assertEqual(len(flat), len(set(flat)))
        with self.assertRaisesRegex(UserError, 'container copy-shop-a1 belongs to both'):
            self.configure({'shop': SHOP, 'blog': {**SHOP, 'domain': 'b.example.com', 'aliases': [], 'docker': {'container': 'copy-shop-a1'}}})

    def test_the_group_of_a_container(self):
        site = self.configure({'shop': SHOP}).site('shop')
        for name, letter in {'copy-shop-a1': 'a', 'copy-shop-b8': 'b', 'site-shop': '', 'copy-shop-a': '', 'copy-shop-a-b1': '', 'copy-shop-c1': '', 'xcopy-shop-a1': ''}.items():
            self.assertEqual(site.letter(name), letter, name)


class Route(Copies):
    def test_content(self):
        site = self.configure({'shop': {**SHOP, 'copies': 2, 'check': {'pages': ['/en é"', '/']}}}).site('shop')
        text = proxy.routes(site, GROUP_B)['shop.yml']
        self.assertTrue(text.startswith(proxy.OURS))
        self.assertNotIn('{{', text)
        self.assertIn('servers: [{ url: "http://copy-shop-b1:3000" }, { url: "http://copy-shop-b2:3000" }]', text)
        self.assertIn('rule: "Host(`www.example.com`) && Path(`/.sites/copy-shop-b`)"', text)
        self.assertIn('healthCheck: { path: "/en%20%C3%A9%22", ', text)
        self.assertNotIn('healthCheck', proxy.routes(site, GROUP_B[:1])['shop.yml'], 'a copy alone: a request waits for it instead of getting a 503')
        self.assertEqual(proxy.routes(site)['shop.yml'], ROUTE)

    @unittest.skipUnless(shutil.which('ruby'), 'needs a YAML reader (ruby)')
    def test_yaml(self):
        site = self.configure({'shop': {**SHOP, 'copies': 2}}).site('shop')
        for names in (GROUP_A, GROUP_A[:1]):
            done = subprocess.run(['ruby', '-ryaml', '-rjson', '-e', 'puts JSON.dump(YAML.load(STDIN.read))'], input=proxy.routes(site, names)['shop.yml'],
                                  capture_output=True, text=True, env={**os.environ, 'LANG': 'en_US.UTF-8'})
            http = json.loads(done.stdout)['http']
            self.assertEqual([s['url'] for s in http['services']['shop']['loadBalancer']['servers']], [f'http://{n}:3000' for n in names])
            self.assertEqual(http['routers']['shop_group']['service'], 'noop@internal')

    def test_what_the_proxy_says(self):
        site = self.configure({'shop': SHOP}).site('shop')
        for letter in ('a', 'b', ''):
            visitor = mock.Mock(get=lambda host, path, tries: check.Answer(418 if letter and path == f'/.sites/copy-shop-{letter}' else 404, {}, b''))
            self.assertEqual(check.group(visitor, site), letter)

    def test_connect_keeps_the_copies_in_service(self):
        """`sites connect` writes the route from the config, but the config does not say which group serves."""
        shop = self.shop().started()
        before = self.routes()
        self.assertIsNone(proxy.put(shop.config, shop.site))
        self.change(shop, port=8080, copies=1)
        proxy.put(shop.config, shop.site)
        self.assertEqual(proxy.serving(shop.site), GROUP_A)
        self.assertEqual(self.routes()['shop.yml'], before['shop.yml'].replace(':3000', ':8080'))

    def test_connect_in_the_middle_of_a_switch(self):
        shop = self.shop().started()
        start, seen = shop.docker.start_beside, []

        def meanwhile(*args, **kw):
            start(*args, **kw)
            proxy.put(shop.config, shop.site)
            seen.append(proxy.serving(shop.site))
        shop.docker.start_beside = meanwhile
        entry = shop.deploy('b')
        self.assertEqual(seen, [GROUP_A])
        self.serves(shop, GROUP_B, entry['id'])


class Switch(Copies):
    def test_first_start(self):
        shop = self.shop().started()
        entry = shop.last()
        self.serves(shop, GROUP_A, entry['id'])
        self.assertEqual(shop.visitors.seen, [('aside', entry['id'], False)] * 2 + [('in service', entry['id'], True)], 'each copy, then the proxy')
        project = self.project(shop.config)
        self.assertEqual((project['status'], project['current']), ('online', entry['id']))

    def test_one_group_then_the_other(self):
        shop = self.shop().started()
        for letter, names in (('b', GROUP_B), ('c', GROUP_A), ('d', GROUP_B)):
            entry = shop.deploy(letter)
            self.assertEqual(entry['status'], 'ready', entry['reason'])
            self.serves(shop, names, entry['id'])
            self.assertEqual(self.project(shop.config)['current'], entry['id'])

    def test_the_version_before_runs_until_the_end(self):
        """Visitors are on the new one, the proxy said so, it was checked: only then is the old one stopped."""
        shop = self.shop().started()
        first, seen = shop.last()['id'], []
        shop.visitors.finds = lambda where, release: seen.append((where, proxy.letter(shop.site), sorted(shop.docker.groups)))
        leave = shop.docker.leave

        def last(*args):
            seen.append(('leave', shop.visitors.group(None, shop.site), self.project(shop.config)['current'], shop.last()['status']))
            leave(*args)
        shop.docker.leave = last
        entry = shop.deploy('b')
        both = GROUP_A + GROUP_B
        self.assertEqual(seen, [('aside', 'a', both), ('aside', 'a', both), ('in service', 'b', both), ('leave', 'b', entry['id'], 'ready')])
        self.assertNotEqual(first, entry['id'])

    def test_requests_in_progress_have_time_to_end(self):
        shop = self.shop().started()
        slept = []
        with mock.patch.object(deploy, 'DRAIN', 30), mock.patch('sites.deploy.time.sleep', lambda s: slept.append((s, 'leave' in [c[0] for c in shop.docker.calls]))), self.quiet() as out:
            shop.docker.calls.clear()
            shop.deploy('b')
        self.assertIn((30, False), slept)
        self.assertIn('ends its requests', out.getvalue())
        with mock.patch.object(deploy, 'DRAIN', 30), mock.patch('sites.deploy.time.sleep', slept.append):
            slept.clear()
            self.shop().started()
        self.assertNotIn(30, slept, 'nobody to wait for at a first start')

    def test_from_one_to_several_and_back(self):
        shop = self.shop(1).started()
        self.serves(shop, ['site-shop'], shop.last()['id'])
        for settings, names in (({'copies': 2}, GROUP_A), ({'copies': 3}, ['copy-shop-b1', 'copy-shop-b2', 'copy-shop-b3']), ({'copies': 1}, ['site-shop']),
                                ({'sideBySide': True}, ['copy-shop-a1']), ({'sideBySide': False}, ['site-shop'])):
            with self.subTest(settings):
                self.change(shop, **settings)
                before = shop.last()['id']
                self.assertEqual(shop.visitors.reached(shop.site), before, 'the config alone changes nothing')
                shop.visitors.finds = lambda where, release: '/ answered 500' if where == 'in service' and release != before else None
                self.assertEqual(shop.deploy('x')['status'], 'failed')
                self.assertEqual(shop.visitors.reached(shop.site), before)
                self.assertEqual(self.project(shop.config)['current'], before)
                shop.visitors.finds = lambda where, release: None
                entry = shop.deploy('y')
                self.assertEqual(entry['status'], 'ready', entry['reason'])
                self.serves(shop, names, entry['id'])
        self.assertEqual(self.routes()['shop.yml'], ROUTE)

    def test_a_site_that_cannot_run_twice(self):
        """It writes in a volume, or has several services: replaced in place, as it always was, and said."""
        shop = self.shop()
        shop.docker.can_try = False
        shop.started()
        entry = shop.deploy('b')
        self.serves(shop, ['site-shop'], entry['id'])
        self.assertIn('one container, replaced in place', shop.log(entry))
        self.assertEqual([c[0] for c in shop.docker.calls if c[0] in ('up', 'beside', 'leave')], ['up', 'up'])


class Failure(Copies):
    """At every step, visitors keep the release they had, from containers that never stopped."""

    def fails(self, shop, reason, letter='b'):
        was, names, routes, made = shop.visitors.reached(shop.site), proxy.serving(shop.site), self.routes(), dict(shop.docker.groups)
        entry = shop.deploy(letter)
        self.assertEqual(entry['status'], 'failed')
        self.assertIn(reason, entry['reason'])
        shop.visitors.reads = True
        self.serves(shop, names, was)
        self.assertEqual((self.routes(), shop.docker.groups), (routes, made))
        project = self.project(shop.config)
        self.assertEqual((project['current'], project['status']), (was, 'online'))
        self.assertIn('FAILED', shop.log(entry))
        return entry

    def both(self):
        """A site that already has copies, and one that goes from one container to copies."""
        yield self.shop().started()
        shop = self.shop(1).started()
        self.change(shop, copies=2)
        yield shop

    def test_each_step(self):
        def step(name):
            return lambda shop: shop.docker.broken.update({name: True})

        def page(where):
            def broken(shop):
                was = shop.visitors.reached(shop.site)
                shop.visitors.finds = lambda at, release: '/about answered 500' if at == where and release != was else None
            return broken

        def hook(shop):
            (shop.site.folder / 'before-switch').write_text('#!/bin/sh\nexit 1\n')
            (shop.site.folder / 'before-switch').chmod(0o700)

        def deaf(shop):
            shop.visitors.group(None, shop.site)
            shop.visitors.reads = False

        def full(shop):
            shop.docker.memory = False

        for name, breaks, reason in (('memory', full, 'not enough memory'), ('build', step('build'), 'the build failed'), ('start', step('beside'), 'the new version did not start'),
                                     ('page aside', page('aside'), 'checked aside: /about answered 500'), ('hook', hook, 'the before-switch script failed'),
                                     ('proxy', deaf, 'the proxy did not read'), ('page in service', page('in service'), 'checked in service: /about answered 500')):
            for shop in self.both():
                with self.subTest(name, now=proxy.letter(shop.site)):
                    breaks(shop)
                    self.fails(shop, reason)

    def test_the_second_copy_only(self):
        shop = self.shop().started()
        check_one = shop.visitors.problems_of
        shop.visitors.problems_of = lambda visitor, *a, **kw: (['/ answered 500'], check_one(visitor, *a, **kw)[1]) if visitor.address.startswith('copy-shop-b2') else check_one(visitor, *a, **kw)
        shop.docker.logs = lambda name, **kw: f'words of {name}'
        entry = self.fails(shop, 'checked aside: / answered 500')
        self.assertIn('words of copy-shop-b2', shop.log(entry))

    def test_errors_in_the_log_of_any_copy(self):
        shop = self.shop().started()
        shop.visitors.log_errors = lambda docker, site, name, since: [f'EROFS in {name}'] if name == 'copy-shop-b2' and proxy.letter(site) == 'b' else []
        self.fails(shop, 'checked in service: EROFS in copy-shop-b2')

    def test_the_proxy_keeps_its_old_routes_in_silence(self):
        """The pages answer well, from the old copies. Without asking the proxy, these would then be stopped."""
        shop = self.shop().started()
        shop.visitors.group(None, shop.site)
        shop.visitors.reads = False
        entry = shop.deploy('b')
        self.assertIn('the proxy did not read', entry['reason'])
        self.assertIn('docker logs traefik', entry['reason'])
        self.assertTrue(set(GROUP_A) <= set(shop.docker.groups))

    def test_the_route_cannot_be_written(self):
        shop = self.shop().started()
        write = store.write_text

        def refuse(path, text, *args, **kw):
            if path == shop.site.route and 'copy-shop-b1' in text:
                raise OSError(28, 'No space left on device')
            write(path, text, *args, **kw)
        with mock.patch.object(proxy, 'write_text', refuse):
            self.fails(shop, 'stopped before the end (OSError)')

    def test_the_old_containers_do_not_stop(self):
        """The new version is in service and works: this is not a failure. It is tried again at the next look."""
        shop = self.shop().started()
        shop.docker.broken = {'leave': True}
        with self.quiet() as out:
            entry = shop.deploy('b')
        self.assertIn('could not be stopped yet', out.getvalue())
        self.assertEqual((entry['status'], shop.visitors.reached(shop.site)), ('ready', entry['id']))
        self.assertEqual(sorted(shop.docker.groups), GROUP_A + GROUP_B)
        shop.docker.broken = {}
        shop.do(shop.deployer.settle, shop.site)
        self.serves(shop, GROUP_B, entry['id'])

    def test_the_way_back_cannot_be_written(self):
        """The disk is full at the worst moment. The version that failed never stays because it looks better later."""
        shop = self.shop().started()
        first, write = shop.last()['id'], store.write_text

        def refuse(path, text, *args, **kw):
            if path == shop.site.route and 'copy-shop-a1' in text:
                raise OSError(28, 'No space left on device')
            write(path, text, *args, **kw)
        shop.visitors.finds = lambda where, release: '/ answered 500' if where == 'in service' and release != first else None
        with mock.patch.object(proxy, 'write_text', refuse):
            entry = shop.deploy('b')
        self.assertIn('THE VERSION BEFORE COULD NOT BE PUT BACK', entry['reason'])
        self.assertTrue(set(GROUP_A) <= set(shop.docker.groups), 'the old copies are still there')
        shop.visitors.finds = lambda where, release: None
        with self.quiet():
            shop.do(shop.deployer.settle, shop.site)
        self.serves(shop, GROUP_A, first)

    def test_first_start(self):
        shop = self.shop()
        for where in ('aside', 'in service'):
            shop.visitors.finds = lambda at, release: '/ answered 500' if at == where else None
            self.assertEqual(shop.do(shop.branch.start)['status'], 'failed')
            self.assertEqual((shop.docker.groups, self.routes(), shop.state.get('beside')), ({}, {}, None))
            self.assertEqual(self.project(shop.config)['status'], 'stopped')
        shop.visitors.finds = lambda where, release: None
        shop.started()

    def test_take_over(self):
        """The routes of the tool before come back to the byte when the copies do not work."""
        shop = self.shop()
        theirs = 'http:\n  routers:\n    old:\n      rule: "Host(`www.example.com`)"\n'
        (self.tmp / 'opt/proxy/routes/shop.yml').write_text(theirs)
        shop.visitors.finds = lambda where, release: '/ answered 500' if where == 'in service' else None
        self.assertEqual(shop.do(shop.branch.start, True)['status'], 'failed')
        self.assertEqual((self.routes(), shop.docker.groups), ({'shop.yml': theirs}, {}))

    def test_ctrl_c_at_each_step(self):
        for at in ('beside', 'read', 'in service'):
            for shop in self.both():
                with self.subTest(at, now=proxy.letter(shop.site)):
                    was, names, once = shop.visitors.reached(shop.site), proxy.serving(shop.site), []

                    def stop():
                        if not once:
                            once.append(1)
                            os.kill(os.getpid(), signal.SIGINT)
                    if at == 'beside':
                        start = shop.docker.start_beside
                        shop.docker.start_beside = lambda *a, **kw: (start(*a, **kw), stop())
                    elif at == 'read':
                        read = shop.deployer._read
                        shop.deployer._read = lambda site: (stop(), read(site))
                    else:
                        shop.visitors.finds = lambda where, release: stop() if where == at else None
                    with self.assertRaises(KeyboardInterrupt), self.quiet():
                        shop.deploy('b')
                    self.serves(shop, names, was)
                    self.assertEqual(shop.last()['status'], 'failed')

    def test_ctrl_c_while_the_old_ones_end(self):
        """Too late to stop: the new version is in service, and the engine must not believe otherwise."""
        shop = self.shop().started()
        leave = shop.docker.leave
        shop.docker.leave = lambda *args: (os.kill(os.getpid(), signal.SIGINT), leave(*args))
        with mock.patch('sites.branch.refusal', lambda *args: None):
            shop.repo.commits.append('b' * 40)
            entry = shop.do(shop.branch.poll)
        self.serves(shop, GROUP_B, entry['id'])
        self.assertEqual(shop.state.get('trusted'), 'b' * 40)


class PowerCut(BaseException):
    pass


class Cut(Copies):
    """The power goes at some moment: nothing after it is done. Then Docker starts every container again, of both versions."""

    @contextlib.contextmanager
    def cut(self, shop, at):
        gone = []

        def off(real):
            def call(*args, **kw):
                if gone:
                    raise PowerCut
                return real(*args, **kw)
            return call

        def then_off(real):
            def call(*args, **kw):
                real(*args, **kw)
                gone.append(1)
                raise PowerCut
            return call
        with contextlib.ExitStack() as patches:
            for owner, name in ((store.State, 'update'), (store.State, 'add'), (shop.docker, 'leave'), (shop.docker, 'up'), (proxy, 'put'), (proxy, 'put_back')):
                patches.enter_context(mock.patch.object(owner, name, off(getattr(owner, name))))
            patches.enter_context(mock.patch.object(shop.deployer, '_back', lambda *a, **kw: ''))
            owner, name = {'starting': (shop.docker, 'start_beside'), 'checked aside': (shop.deployer, '_beside'), 'route': (proxy, 'put'), 'leaving': (shop.docker, 'leave')}[at]
            patches.enter_context(mock.patch.object(owner, name, then_off(getattr(owner, name))))
            with self.assertRaises(PowerCut), self.quiet():
                yield
        self.assertTrue(gone)

    def settle(self, shop):
        with self.quiet() as out:
            shop.do(shop.deployer.settle, shop.site)
        shop.deployer.report()
        return out.getvalue()

    def test_before_the_route(self):
        """Visitors never left the old one, and the dashboard says so before anything is repaired."""
        for at in ('starting', 'checked aside'):
            with self.subTest(at):
                shop = self.shop().started()
                first = shop.last()['id']
                with self.cut(shop, at):
                    shop.deploy('b')
                self.assertEqual(sorted(shop.docker.groups), GROUP_A + GROUP_B)
                shop.deployer.report()
                self.assertEqual(self.project(shop.config)['current'], first)
                self.settle(shop)
                self.serves(shop, GROUP_A, first)

    def test_after_the_route(self):
        """Visitors are on the new one. It stays if it works, or the old one, still there, comes back."""
        for works in (True, False):
            with self.subTest(works=works):
                shop = self.shop().started()
                first = shop.last()['id']
                with self.cut(shop, 'route'):
                    shop.deploy('b')
                new = shop.visitors.reached(shop.site)
                self.assertNotEqual(new, first)
                self.assertEqual(shop.docker.container(shop.site)['release'], new)
                shop.visitors.finds = lambda where, release: None if works or release != new else '/ answered 500'
                started = len([c for c in shop.docker.calls if c[0] == 'beside'])
                self.settle(shop)
                self.serves(shop, GROUP_B if works else GROUP_A, new if works else first)
                self.assertEqual((shop.last()['id'], shop.last()['status']), (new, 'ready' if works else 'failed'))
                self.assertEqual(len([c for c in shop.docker.calls if c[0] == 'beside']), started, 'nothing had to start again')
                self.assertEqual(self.project(shop.config)['current'], new if works else first)

    def test_after_a_route_the_proxy_did_not_read(self):
        """The file names the new group, and visitors are still on the old one: it is not stopped, however often the engine looks."""
        shop = self.shop().started()
        shop.visitors.group(None, shop.site)
        with self.cut(shop, 'route'):
            shop.deploy('b')
        shop.visitors.reads = False
        for _ in range(2):
            self.assertIn('could not be stopped yet', self.settle(shop))
            self.assertIsNotNone(shop.visitors.reached(shop.site))
        shop.visitors.reads = True
        self.settle(shop)
        self.serves(shop, GROUP_B, shop.last()['id'])

    def test_while_the_old_ones_leave(self):
        shop = self.shop().started()
        with self.cut(shop, 'leaving'):
            shop.deploy('b')
        self.assertEqual(shop.last()['status'], 'ready')
        self.settle(shop)
        self.serves(shop, GROUP_B, shop.last()['id'])
        self.assertEqual([h['status'] for h in shop.state.history()], ['ready', 'ready'])

    def test_first_start(self):
        for at in ('starting', 'route'):
            for works in (True, False):
                with self.subTest(at, works=works):
                    shop = self.shop()
                    with self.cut(shop, at):
                        shop.do(shop.branch.start)
                    shop.visitors.finds = lambda where, release: None if works else '/ answered 500'
                    self.settle(shop)
                    if at == 'route' and works:
                        self.serves(shop, GROUP_A, shop.last()['id'])
                    else:
                        self.assertEqual((shop.docker.groups, proxy.read(shop.site), shop.state.get('beside')), ({}, '', None))
                    shop.visitors.finds = lambda where, release: None
                    shop.started()

    def test_rollback(self):
        for works in (True, False):
            with self.subTest(works=works):
                shop = self.shop().started()
                shop.deploy('b')
                old, live = [h['id'] for h in shop.state.history()]
                with self.cut(shop, 'route'), mock.patch.object(shop.deployer, '_undo', side_effect=PowerCut):
                    shop.do(shop.deployer.put_back, shop.site)
                self.assertEqual(shop.docker.container(shop.site)['release'], old)
                shop.visitors.finds = lambda where, release: None if works or release != old else '/ answered 500'
                self.settle(shop)
                self.serves(shop, GROUP_A if works else GROUP_B, old if works else live)
                self.assertEqual(self.project(shop.config)['current'], old if works else live)

    def test_the_next_look_repairs_it(self):
        """Without anyone typing anything: the timer comes every minute."""
        shop = self.shop().started()
        with self.cut(shop, 'route'):
            shop.deploy('b')
        with mock.patch('sites.branch.refusal', lambda *args: None), self.quiet():
            shop.do(shop.branch.poll)
        self.serves(shop, GROUP_A, shop.last()['id'])
        self.assertEqual([h['status'] for h in shop.state.history()], ['ready'] * 3)


class Rollback(Copies):
    def shops(self):
        shop = self.shop().started()
        self.assertEqual(shop.deploy('b')['status'], 'ready')
        return shop, [h['id'] for h in shop.state.history()]

    def test_it_works(self):
        shop, (old, _) = self.shops()
        shop.docker.calls.clear()
        entry = shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual([c[0] for c in shop.docker.calls], ['beside', 'leave'])
        self.serves(shop, GROUP_A, old)
        self.assertEqual(self.project(shop.config)['current'], entry['id'])

    def test_it_does_not_work(self):
        """The one in service never stopped."""
        for where in ('aside', 'in service'):
            with self.subTest(where):
                shop, (old, live) = self.shops()
                made = dict(shop.docker.groups)
                shop.visitors.finds = lambda at, release: '/ answered 500' if release == old and at == where else None
                with self.assertRaisesRegex(UserError, f'/ answered 500.*{live} is back in service.*--force'):
                    shop.do(shop.deployer.put_back, shop.site)
                self.serves(shop, GROUP_B, live)
                self.assertEqual(shop.docker.groups, made)
                shop.deployer.report()
                self.assertIsNone(self.project(shop.config)['alert'])
                shop.do(shop.deployer.put_back, shop.site, None, True)
                self.serves(shop, GROUP_A, old)

    def test_no_memory(self):
        shop, (_, live) = self.shops()
        shop.docker.calls.clear()
        shop.docker.memory = False
        with self.assertRaisesRegex(StepFailed, '^not enough memory'):
            shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual(shop.docker.calls, [])
        self.serves(shop, GROUP_B, live)

    def test_the_proxy_does_not_read_the_route(self):
        shop, (_, live) = self.shops()
        shop.visitors.group(None, shop.site)
        shop.visitors.reads = False
        with self.assertRaisesRegex(UserError, f'the proxy did not read.*{live} is back in service'):
            shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual(shop.visitors.reached(shop.site), live)
        self.serves(shop, GROUP_B, live)

    def test_nothing_starts_next_to_a_group_that_never_stopped(self):
        """The memory went away between the first look and the start."""
        shop, (_, live) = self.shops()
        room = shop.deployer._room
        shop.deployer._room = lambda *args: (setattr(shop.docker, 'memory', False), shop.docker.beside(*args))[1] if shop.docker.memory else room(*args)
        with self.assertRaisesRegex(UserError, 'not enough memory'):
            shop.do(shop.deployer.put_back, shop.site)
        self.serves(shop, GROUP_B, live)

    def test_cleaning_keeps_the_release_in_service(self):
        shop = self.shop().started()
        for letter in 'bcde':
            shop.deploy(letter)
        first = shop.state.history()[0]['id']
        shop.do(shop.deployer.put_back, shop.site, first)
        shop.config.keep = 2
        shop.docker.broken = {'build': True}
        shop.deploy('f')
        self.assertEqual(shop.docker.images, [first, *[h['id'] for h in shop.state.history() if h['status'] == 'ready'][-2:]])


class Command(Copies):
    def run_it(self, shop, *args, code=0):
        tools = cli.Tools(shop.config, shop.docker)
        tools.deployer = shop.deployer
        with mock.patch('sites.cli.Branch', lambda *args: shop.branch), self.quiet() as out:
            self.assertEqual(cli.main(args, tools), code, out.getvalue())
        return out.getvalue()

    def edit(self, shop, code=0):
        editor = self.tmp / 'editor'
        editor.write_text('#!/bin/sh\ncase "$1" in *runtime.env) echo "KEY=new" > "$1";; esac\n')
        editor.chmod(0o755)
        with mock.patch.dict(os.environ, {'EDITOR': str(editor)}):
            return self.run_it(shop, 'env', 'shop', 'edit', code=code)

    def env_of(self, shop):
        return {env for _, env in shop.docker.groups.values()} or {shop.docker.env}

    def with_values(self):
        for copies in (2, 1):
            shop = self.shop(copies)
            shop.site.runtime_env.write_text('KEY=old\n')
            shop.started()
            self.change(shop, copies=2)
            with self.subTest(now=proxy.letter(shop.site)):
                yield shop

    def test_env(self):
        for shop in self.with_values():
            release, was = shop.last()['id'], proxy.letter(shop.site)
            self.assertIn('The new values are in service', self.edit(shop))
            self.assertEqual(self.env_of(shop), {'KEY=new\n'})
            self.serves(shop, GROUP_B if was == 'a' else GROUP_A, release)

    def test_env_that_breaks_the_site(self):
        """The copies in service never stopped, and never saw the new values: nothing is started a second time."""
        for shop in self.with_values():
            names, release = proxy.serving(shop.site), shop.last()['id']
            shop.docker.calls.clear()
            shop.visitors.finds = lambda where, _: '/ answered 500' if where == 'aside' else None
            self.assertIn('the old ones are back', self.edit(shop, code=1))
            self.assertEqual([c[0] for c in shop.docker.calls], ['beside', 'leave'])
            self.assertEqual((self.env_of(shop), shop.site.runtime_env.read_text()), ({'KEY=old\n'}, 'KEY=old\n'))
            self.serves(shop, names, release)
            shop.deployer.report()
            self.assertIsNone(self.project(shop.config)['alert'])

    def test_env_when_the_proxy_does_not_read_the_route(self):
        """The same release is in both groups: only the route says which one has the values of the file."""
        for shop in self.with_values():
            names, release = proxy.serving(shop.site), shop.last()['id']
            shop.visitors.group(None, shop.site)
            shop.visitors.reads = False
            self.assertIn('the proxy did not read', self.edit(shop, code=1))
            self.assertEqual((self.env_of(shop), shop.site.runtime_env.read_text()), ({'KEY=old\n'}, 'KEY=old\n'))
            self.serves(shop, names, release)

    def test_env_without_memory(self):
        for shop in self.with_values():
            names, release = proxy.serving(shop.site), shop.last()['id']
            shop.docker.memory = False
            said = self.edit(shop, code=1)
            self.assertIn('not enough memory', said)
            self.assertNotIn('DOES NOT WORK', said)
            self.assertEqual((self.env_of(shop), shop.site.runtime_env.read_text()), ({'KEY=old\n'}, 'KEY=old\n'))
            self.serves(shop, names, release)

    def test_ctrl_c_once_the_new_values_are_in_service(self):
        """The file must say what the containers have."""
        for shop in self.with_values():
            leave = shop.docker.leave
            shop.docker.leave = lambda *args: (os.kill(os.getpid(), signal.SIGINT), leave(*args))
            self.assertIn('The new values are in service', self.edit(shop))
            self.assertEqual((self.env_of(shop), shop.site.runtime_env.read_text()), ({'KEY=new\n'}, 'KEY=new\n'))

    def test_one_dead_copy(self):
        """Visitors get the site: it is online. The person still has something to do."""
        shop = self.shop().started()
        timers = mock.patch.object(cli.subprocess, 'run', lambda args, **kw: mock.Mock(returncode=0))
        with timers:
            self.assertIn('Nothing to report', self.run_it(shop, 'status'))
            shop.docker.dead = {'copy-shop-a2'}
            said = self.run_it(shop, 'status')
            self.assertRegex(said, r'shop +online')
            self.assertIn('1 of its 2 copies does not work (copy-shop-a2), the others answer', said)
            self.assertIn('docker restart copy-shop-a2', said)
            shop.docker.dead = set(GROUP_A)
            said = self.run_it(shop, 'status')
            self.assertRegex(said, r'shop +down')
            self.assertNotIn('of its 2 copies', said)
            shop.docker.dead = set()
            self.change(shop, copies=3)
            self.assertIn('2 in service, the config asks for 3 copies. To apply it: sites redeploy shop', self.run_it(shop, 'status'))
            self.change(shop, copies=1)
            self.assertIn('2 in service, the config asks for 1', self.run_it(shop, 'status'))

    def test_a_site_that_is_not_started(self):
        with mock.patch.object(cli.subprocess, 'run', lambda args, **kw: mock.Mock(returncode=0)):
            self.assertIn('Nothing to report', self.run_it(self.shop(), 'status'))

    def test_logs(self):
        self.assertIn('copy-shop-a1, copy-shop-a2', self.run_it(self.shop().started(), 'logs', 'shop'))


if __name__ == '__main__':
    unittest.main()
