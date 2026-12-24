"""From a merge on GitHub to a deployment: what the timer does every minute, and what a person can do about it."""
import shutil
import time
import unittest
from unittest import mock

from support import Case, GitHub, Keys, Shop, commits
from sites import branch as branch_module, dashboard, status
from sites.errors import UserError
from sites.merges import Refusal
from sites.shell import CommandFailed
from sites.source import Repo

A, B, C = commits('abc')


class Poll(Case):
    """`refused` maps a commit to why it is refused: the rule itself has its own tests, on real git repos."""

    def setUp(self):
        super().setUp()
        self.refused = {}

        def refusal(repo, trusted, head):
            new = repo.commits[repo.commits.index(trusted) + 1:repo.commits.index(head) + 1]
            return next((Refusal(c, self.refused[c]) for c in new if c in self.refused), None)
        patch = mock.patch.object(branch_module, 'refusal', refusal)
        patch.start()
        self.addCleanup(patch.stop)

    def poll(self, shop, *new):
        shop.repo.commits += new
        return shop.do(shop.branch.poll)

    def test_a_site_that_was_never_started(self):
        shop = Shop(self)
        self.assertIsNone(self.poll(shop, B))
        self.assertEqual(shop.docker.calls, [])

    def test_a_merge_is_deployed_once(self):
        shop = Shop(self).started()
        self.assertIsNone(self.poll(shop))
        self.assertEqual(self.poll(shop, B)['commit'], B)
        self.assertIsNone(self.poll(shop))
        self.assertEqual(shop.state.get('trusted'), B)

    def test_a_refused_commit_holds_the_next_merges_until_accepted(self):
        shop = Shop(self).started()
        self.refused[B] = 'pushed directly'
        self.assertIsNone(self.poll(shop, B))
        self.assertEqual(self.project(shop.config)['alert'], {'kind': 'refused', 'commit': 'bbbbbbb', 'reason': 'pushed directly', 'broken': False})
        self.assertIsNone(self.poll(shop, C))
        self.assertEqual(len(shop.state.history()), 1)
        self.assertEqual(shop.do(shop.branch.accept, B[:7]), B)
        self.assertIsNone(self.project(shop.config)['alert'])
        self.assertEqual(self.poll(shop)['commit'], C)

    def test_accept_only_what_makes_sense(self):
        shop = Shop(self).started()
        for wanted, reason in {'main': 'not a commit id', '--force': 'not a commit id', 'fffffff': 'is not a commit of me/shop', A: 'needs no approval'}.items():
            with self.subTest(wanted), self.assertRaisesRegex(UserError, reason):
                shop.do(shop.branch.accept, wanted)

    def test_a_failed_merge_is_not_built_every_minute(self):
        shop = Shop(self).started()
        shop.docker.broken = {'build': True}
        self.assertEqual(self.poll(shop, B)['status'], 'failed')
        self.assertIsNone(self.poll(shop))
        self.assertEqual(self.project(shop.config)['alert'], {'kind': 'failed', 'commit': 'bbbbbbb', 'reason': 'the build failed', 'broken': False})
        shop.docker.broken = {}
        self.assertEqual(shop.do(shop.branch.redeploy)['commit'], B)
        self.assertIsNone(self.project(shop.config)['alert'])

    def test_the_next_merge_replaces_a_failed_one(self):
        shop = Shop(self).started()
        shop.docker.broken = {'build': True}
        self.poll(shop, B)
        shop.docker.broken = {}
        self.assertEqual(self.poll(shop, C)['status'], 'ready')
        self.assertIsNone(shop.state.get('alert'))

    def test_redeploy_builds_the_trusted_version_again(self):
        shop = Shop(self).started()
        self.assertEqual(shop.do(shop.branch.redeploy)['commit'], A)

    def test_a_rebuild_does_not_hide_a_refused_commit(self):
        shop = Shop(self).started()
        self.refused[B] = 'pushed directly'
        self.poll(shop, B)
        self.assertEqual(shop.do(shop.branch.redeploy)['commit'], A)
        self.assertEqual(shop.state.get('alert')['kind'], 'refused')

    def test_auto_false(self):
        """The merges wait for a person."""
        shop = Shop(self, settings={'auto': False}).started()
        shop.repo.commits.append(B)
        self.assertFalse(self.project(shop.config)['auto'])
        self.assertEqual(shop.do(shop.branch.redeploy)['commit'], B)

    def test_started_only_once(self):
        shop = Shop(self).started()
        with self.assertRaisesRegex(UserError, 'already started'):
            shop.do(shop.branch.start)

    def test_a_start_cut_by_a_power_cut_can_be_done_again(self):
        shop = Shop(self)
        shop.docker.running = '20260101T000000'
        shop.started()

    # Merges that change nothing of the site.

    def docs(self, *letters, **settings):
        """A started site that ignores `docs`, where these commits only touch it."""
        shop = Shop(self, settings={'ignore': ['docs'], **settings}).started()
        shop.repo.touches = {c: ['docs'] for c in commits(letters)}
        return shop

    def built(self, shop):
        return [h['commit'] for h in shop.state.history()]

    def test_a_merge_of_docs_builds_nothing(self):
        shop = self.docs('b')
        live = shop.docker.running
        with self.quiet() as said:
            self.assertIsNone(self.poll(shop, B))
        self.assertIn('shop: bbbbbbb needs no build', said.getvalue())
        self.assertEqual((self.built(shop), shop.docker.running), ([A], live))
        self.assertEqual((shop.state.get('trusted'), shop.state.get('handled')), (B, B))
        project = self.project(shop.config)
        self.assertEqual((project['alert'], project['building'], project['current'], project['auto']), (None, None, live, True))
        with self.quiet() as said:
            self.assertIsNone(self.poll(shop))
        self.assertEqual(said.getvalue(), '', 'said once')
        self.assertEqual(self.poll(shop, C)['commit'], C, 'the next change of the site is built')

    def test_a_merge_of_docs_with_several_copies(self):
        """The version in service is then known by its copies: site-shop does not exist."""
        with mock.patch('sites.config.os.cpu_count', lambda: 8):
            shop = self.docs('b', copies=2)
            live = shop.docker.copies(shop.site)
            self.assertEqual(len(live), 2)
            with self.quiet():
                self.assertIsNone(self.poll(shop, B))
            self.assertEqual((self.built(shop), shop.docker.copies(shop.site)), ([A], live))
            self.assertEqual(self.poll(shop, C)['commit'], C)

    def test_without_the_setting_every_merge_is_built(self):
        self.assertEqual(self.poll(self.docs('b', ignore=[]), B)['commit'], B)

    def test_the_rule_comes_first(self):
        """A commit that is not a merge is refused, whatever it touches."""
        shop = self.docs('b')
        self.refused[B] = 'pushed directly'
        self.assertIsNone(self.poll(shop, B))
        self.assertEqual((shop.state.get('trusted'), shop.state.get('alert')['kind']), (A, 'refused'))

    def test_docs_after_a_failed_merge(self):
        """The branch holds a change that never went live: it is tried again, as before."""
        shop = self.docs('c')
        shop.docker.broken = {'build': True}
        self.poll(shop, B)
        shop.docker.broken = {}
        self.assertEqual(self.poll(shop, C)['commit'], C)

    def test_an_accepted_commit_is_still_built(self):
        """It is trusted before anything is built: comparing with the trusted commit would forget it."""
        shop = self.docs('c')
        self.refused[B] = 'pushed directly'
        self.poll(shop, B, C)
        shop.do(shop.branch.accept, C[:7])
        self.assertEqual(self.poll(shop)['commit'], C)

    def test_docs_after_a_rollback(self):
        """The next merge puts the site back on the latest version, as the command said."""
        shop = self.docs('c')
        self.poll(shop, B)
        shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual(self.poll(shop, C)['commit'], C)

    def test_when_in_doubt_it_is_built(self):
        def down(shop): shop.docker.status = 'down'
        def broken(shop): shop.state.update(broken={'commit': A, 'reason': '/ answered 500'})
        def unknown(shop): shop.state.replace_history([{**shop.last(), 'commit': None}])
        def git(shop): shop.repo.differ = mock.Mock(side_effect=CommandFailed(['git'], 'bad object'))
        for doubt in (down, broken, unknown, git):
            with self.subTest(doubt.__name__):
                shop = self.docs('b')
                doubt(shop)
                self.assertEqual(self.poll(shop, B)['commit'], B)
                shutil.rmtree(shop.site.state)

    def test_by_hand_it_is_always_built(self):
        shop = self.docs('bc')
        self.poll(shop, B)
        self.assertEqual(shop.do(shop.branch.redeploy)['commit'], B, 'the trusted version, docs included')
        shutil.rmtree(shop.site.state)
        shop = self.docs('b', auto=False)
        shop.repo.commits.append(B)
        self.assertEqual(shop.do(shop.branch.redeploy)['commit'], B)

    def test_a_rollback_after_docs(self):
        shop = self.docs('c')
        first = shop.docker.running
        self.poll(shop, B)
        self.poll(shop, C)
        shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual(shop.docker.running, first)

    # Another tool on the same site.

    def test_two_tools_do_not_fight(self):
        shop = Shop(self).started()
        shop.docker.running = '20991231T000000'
        calls = len(shop.docker.calls)
        with self.assertRaisesRegex(UserError, 'something else deploys this site too'):
            self.poll(shop, B)
        self.assertEqual(len(shop.docker.calls), calls)
        self.assertIn('something else deploys', shop.state.get('blocked')['reason'])
        shop.do(shop.branch.redeploy)  # a person decides
        self.assertEqual(self.poll(shop)['commit'], B)

    # GitHub does not answer.

    def test_a_silent_github_is_reported_after_ten_minutes(self):
        shop = Shop(self).started()
        fetch = shop.repo.fetch

        def silent():
            raise CommandFailed(['git', 'fetch'], 'ERROR: Repository not found.\nfatal: Could not read from remote repository.')
        shop.repo.fetch = silent
        for _ in range(2):
            with self.assertRaises(CommandFailed):
                self.poll(shop)
        blocked = shop.state.get('blocked')
        self.assertIn('does not let this server read the repo: ERROR: Repository not found', blocked['reason'])
        self.assertTrue(self.project(shop.config)['auto'], 'a cut of one minute is not worth a word')

        now = blocked['since'] + dashboard.PATIENCE + 1000
        self.assertIsNone(dashboard.stuck(blocked, now - 2000))
        with mock.patch.object(time, 'time', lambda: now / 1000):
            document = dashboard.gather(shop.config, shop.docker)
            self.assertFalse(document['projects'][0]['auto'])
            lines = status.attention(document['projects'][0], dashboard.stuck(blocked, document['at']))
            said = status.overview(document, lines)
        self.assertIn('merged pull requests no longer arrive, it started 10 min ago', said)
        self.assertNotIn('Nothing to report', said)

        shop.repo.fetch = fetch
        self.poll(shop)
        self.assertIsNone(shop.state.get('blocked'))

    def test_the_time_of_the_first_failure_is_kept(self):
        shop = Shop(self).started()
        shop.state.update(blocked={'since': 1_700_000_000_000, 'reason': 'x'})
        shop.repo.fetch = mock.Mock(side_effect=CommandFailed(['git'], 'no route to host'))
        with self.assertRaises(CommandFailed):
            self.poll(shop)
        self.assertEqual(shop.state.get('blocked')['since'], 1_700_000_000_000)


class WithGitHub(Case):
    """The whole way, on real git repos with real signatures. Only Docker and the visitors are fake."""

    @classmethod
    def setUpClass(cls):
        cls.keys = Keys()
        cls.addClassCleanup(cls.keys.close)

    def test_from_the_first_start_to_an_accepted_push(self):
        github = GitHub(self.tmp, self.keys)
        repo = Repo(self.tmp / 'repo.git', github.url, 'main', gnupg=self.keys.server, signers=[self.keys.ids['github']])
        shop = Shop(self, repo=repo).started()
        self.assertEqual(shop.docker.source['page.txt'], 'one\n')

        merged = github.merge(github.pull_request({'page.txt': 'two\n'}))
        entry = shop.do(shop.branch.poll)
        self.assertEqual((entry['status'], entry['commit'], entry['pr']), ('ready', merged, 1))
        self.assertEqual(shop.docker.source['page.txt'], 'two\n')

        pushed = github.push({'page.txt': 'three\n'})
        later = github.merge(github.pull_request({'new.txt': 'x\n'}))
        self.assertIsNone(shop.do(shop.branch.poll))
        alert = self.project(shop.config)['alert']
        self.assertEqual((alert['kind'], alert['commit']), ('refused', pushed[:7]))
        self.assertIn('not signed by GitHub', alert['reason'])
        self.assertEqual(shop.docker.source['page.txt'], 'two\n')

        shop.do(shop.branch.accept, pushed[:7])
        self.assertEqual(shop.do(shop.branch.poll)['commit'], later)
        self.assertEqual(shop.docker.source, {'page.txt': 'three\n', 'new.txt': 'x\n', 'notes.txt': 'a\nb\nc\nd\ne\nf\ng\n'})


    def test_what_ignore_means(self):
        """git decides, on real files."""
        github = GitHub(self.tmp, self.keys)
        repo = Repo(self.tmp / 'repo.git', github.url, 'main')
        repo.fetch()

        def differ(files, *ignore):
            old, new = github.head, github.push(files)
            repo.fetch()
            return repo.differ(old, new, ignore)
        self.assertFalse(differ({'docs/a/b.txt': '1\n'}, 'docs'))
        self.assertFalse(differ({'docs/a/b.txt': '2\n'}, 'docs/'))
        self.assertFalse(differ({'docs/a/b.txt': '3\n', 'apps/admin/x.js': '1\n'}, 'docs', 'apps/admin'))
        self.assertFalse(differ({'README.md': '1\n', 'lib/README.md': '1\n'}, '*.md'))
        self.assertTrue(differ({'docs/a/b.txt': '4\n', 'page.txt': 'x\n'}, 'docs'))
        self.assertTrue(differ({'docs2/a.txt': '1\n'}, 'docs'), 'another folder that starts the same')
        self.assertTrue(differ({'lib/docs/a.txt': '1\n'}, 'docs'), 'paths start at the root of the repo')
        self.assertTrue(differ({' ': '1\n'}, 'docs'), 'a name made of a space')
        self.assertTrue(differ({'page.txt': 'y\n'}))
        # A file that leaves an ignored folder is a new file of the site.
        old = github.head
        tree = github._tree(old, {'app/b.txt': '4\n'})
        github.git('update-index', '--index-info', input=f'0 {"0" * 40}\tdocs/a/b.txt\n')
        new = github._advance(github._commit(github.git('write-tree'), [old], 'Move'))
        self.assertNotEqual(tree, new)
        repo.fetch()
        self.assertTrue(repo.differ(old, new, ['docs']))


if __name__ == '__main__':
    unittest.main()
