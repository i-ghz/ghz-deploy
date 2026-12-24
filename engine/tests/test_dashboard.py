"""state.json against the contract, docs/deploys.md."""
import json
import os
import pathlib
import re
import stat
import unittest
from unittest import mock

from support import ENGINE, SHOP, Case, Shop, contract_errors
from sites import dashboard, status
from sites.config import Config

# The contract is part of the project. DEPLOYS_CONTRACT points to another copy of it.
CONTRACT = pathlib.Path(os.environ.get('DEPLOYS_CONTRACT') or ENGINE.parent / 'docs/deploys.md')


class Contract(Case):
    def test_the_example_of_the_contract_passes_our_checks(self):
        """So the checks of these tests and the document cannot drift apart."""
        if not CONTRACT.exists():
            self.skipTest(f'{CONTRACT} is not in this branch yet')
        example = json.loads(re.search(r'```json\n(.*?)```', CONTRACT.read_text(), re.S)[1])
        self.assertEqual(contract_errors(example), [])

    def test_the_checks_see_a_mistake(self):
        shop = Shop(self).started()
        good = self.state(shop.config)
        for change in (lambda d: d['projects'][0].pop('alert'), lambda d: d['projects'][0].update(waiting=None), lambda d: d.update(at=1797937000),
                       lambda d: d['projects'][0]['releases'][0].update(commit='a' * 40), lambda d: d['projects'][0].update(current='20260101T000000'),
                       lambda d: d['projects'][0]['env'].update(runtime=['KEY=value'])):
            document = json.loads(json.dumps(good))
            change(document)
            self.assertNotEqual(contract_errors(document), [])

    def test_a_site_that_was_never_started(self):
        config = self.configure({'shop': SHOP})
        dashboard.write(config, Shop(self).docker)
        project = self.project(config)
        self.assertEqual((project['status'], project['current'], project['auto'], project['releases']), ('stopped', None, False, []))

    def test_no_site(self):
        config = self.configure({})
        dashboard.write(config, None)
        self.assertEqual(self.state(config)['projects'], [])

    def test_down(self):
        shop = Shop(self).started()
        shop.docker.status = 'down'
        dashboard.write(shop.config, shop.docker)
        project = self.project(shop.config)
        self.assertEqual(project['status'], 'down')
        self.assertIn('sites logs shop', status.attention(project)[0])

    def test_only_the_names_of_the_variables(self):
        shop = Shop(self)
        shop.site.runtime_env.write_text('API_KEY=abc123secret\nB="x\ny"\n')
        shop.site.build_env.write_text('NEXT_PUBLIC_API=https://api.example.com\n')
        shop.started()
        self.assertEqual(self.project(shop.config)['env'], {'runtime': ['API_KEY', 'B'], 'build': ['NEXT_PUBLIC_API']})
        self.assertNotIn('abc123secret', (shop.config.deploys_folder / 'state.json').read_text())

    def test_the_dashboard_can_read_it_and_nothing_else(self):
        """It runs in a container, as another user."""
        shop = Shop(self).started()
        modes = {path: stat.S_IMODE(path.stat().st_mode) for path in [
            shop.config.deploys_folder, shop.config.deploys_folder / 'state.json', shop.site.logs, next(shop.site.logs.glob('*.log')), shop.site.state]}
        self.assertEqual(list(modes.values()), [0o755, 0o644, 0o755, 0o644, 0o700])

    def test_fifty_releases_at_most(self):
        shop = Shop(self).started()
        line = shop.last()
        shop.state.replace_history([dict(line, id=f'20200101T{n:06}', at=1_600_000_001_000 + n) for n in range(80)] + [line])
        dashboard.write(shop.config, shop.docker)
        self.assertEqual(len(self.project(shop.config)['releases']), dashboard.SHOWN)

    def test_docker_does_not_answer(self):
        """The last good file stays: its time says that it is old."""
        shop = Shop(self).started()
        before = (shop.config.deploys_folder / 'state.json').read_text()
        shop.docker.container = mock.Mock(side_effect=RuntimeError('no Docker'))
        shop.deployer.report()
        self.assertEqual((shop.config.deploys_folder / 'state.json').read_text(), before)
        self.assertEqual({f.name for f in shop.config.deploys_folder.iterdir()} - {'logs'}, {'state.json'})


class Status(Case):
    def test_overview(self):
        shop = Shop(self).started()
        text = status.overview(self.state(shop.config))
        self.assertRegex(text, r'shop +online +www\.example\.com +just now +aaaaaaa Change aaaa \(#7\)')
        self.assertIn('Nothing to report.', text)

    def test_overview_before_the_first_start(self):
        shop = Shop(self)
        document = dashboard.gather(shop.config, shop.docker)
        self.assertRegex(status.overview(document), r'shop +not started +www')
        self.assertIn('sites new shop me/shop www.example.com', status.overview({**document, 'projects': []}))

    def test_releases(self):
        shop = Shop(self).started()
        shop.deploy('b')
        shop.do(shop.deployer.put_back, shop.site)
        lines = status.releases(self.project(shop.config)).splitlines()
        self.assertEqual([('in service' in line, line.split()[3 if 'now' in line else 4]) for line in lines], [(True, 'restored'), (False, 'ready'), (False, 'ready')])

    def test_alerts_say_what_to_type(self):
        project = {'name': 'shop', 'status': 'online', 'alert': {'kind': 'refused', 'commit': 'bbbbbbb', 'reason': 'x'}}
        self.assertIn('sites accept shop bbbbbbb', status.attention(project)[0])
        project['alert']['kind'] = 'failed'
        self.assertIn('sites redeploy shop', status.attention(project)[0])

    def test_unknown_figures(self):
        document = {'at': 1, 'projects': [], 'server': {'name': 'x', 'disk': None, 'memory': None, 'load': 1, 'cpus': 2}}
        self.assertIn('memory unknown', status.overview(document))


class DefaultFolder(unittest.TestCase):
    def test_paths(self):
        config = Config({})
        self.assertEqual((str(config.deploys_folder), str(config.routes_folder)), ('/var/lib/sites/deploys', '/opt/proxy/routes'))


if __name__ == '__main__':
    unittest.main()
