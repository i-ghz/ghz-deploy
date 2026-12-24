"""Which commits may be deployed, on real git repos with real signatures."""
import unittest

from support import Case, GitHub, Keys
from sites.merges import refusal
from sites.shell import CommandFailed
from sites.source import Repo


def setUpModule():
    global keys
    keys = Keys()
    unittest.addModuleCleanup(keys.close)


class Merges(Case):
    def setUp(self):
        super().setUp()
        self.github = GitHub(self.tmp, keys)
        self.repo = Repo(self.tmp / 'repo.git', self.github.url, 'main', gnupg=keys.server, signers=[keys.ids['github']])
        self.trusted = self.repo.fetch()

    def refused(self):
        """(commit, reason) of the first commit refused, or None."""
        return refusal(self.repo, self.trusted, self.repo.fetch())

    def assertRefused(self, commit, reason):
        found = self.refused()
        self.assertIsNotNone(found, 'accepted')
        self.assertEqual(found.commit, commit)
        self.assertIn(reason, found.reason)

    # Accepted.

    def test_squash_merge(self):
        self.github.merge(self.github.pull_request({'page.txt': 'two\n'}))
        self.assertIsNone(self.refused())

    def test_merge_commit(self):
        self.github.merge(self.github.pull_request({'page.txt': 'two\n'}), how='merge')
        self.assertIsNone(self.refused())

    def test_the_name_of_a_branch_cannot_block_the_merges(self):
        """Whoever opens a pull request chooses the name of its branch and its title. Another number in it decides nothing."""
        self.github.pull_request({'notes.txt': 'z\n'})  # 1, still open
        self.github.merge(self.github.pull_request({'page.txt': 'two\n'}), how='merge', title='Merge pull request #2 from me/fix(#1)')
        self.github.merge(self.github.pull_request({'page.txt': 'three\n'}), title='Merge pull request #1 from me/change (#3)')
        self.github.merge(self.github.pull_request({'page.txt': 'four\n'}), how='merge', title='Merge pull request #1 from me/change (#4)')
        self.assertIsNone(self.refused())

    def test_two_numbers_do_not_let_something_else_in(self):
        self.github.pull_request({'notes.txt': 'z\n'})
        commit = self.github.merge(self.github.pull_request({'page.txt': 'two\n'}), how='merge', title='Merge pull request #2 from me/fix(#1)', extra={'back-door.txt': 'x\n'})
        self.assertRefused(commit, 'its content is not the one of pull request #2')

    def test_several_merges_at_once(self):
        """The second pull request started before the first was merged: git merges them as GitHub did."""
        first = self.github.pull_request({'notes.txt': 'A\nb\nc\nd\ne\nf\ng\n'})
        second = self.github.pull_request({'notes.txt': 'a\nb\nc\nd\ne\nf\nG\n'})
        self.github.merge(first)
        self.github.merge(second)
        self.github.merge(self.github.pull_request({'new.txt': 'x\n'}), how='merge')
        self.assertIsNone(self.refused())
        self.repo.export(self.github.head, self.tmp / 'out')
        self.assertEqual((self.tmp / 'out/notes.txt').read_text(), 'A\nb\nc\nd\ne\nf\nG\n')

    def test_nothing_new(self):
        self.assertIsNone(self.refused())

    # Refused.

    def test_direct_push(self):
        self.assertRefused(self.github.push({'page.txt': 'x\n'}), 'not signed by GitHub')

    def test_direct_push_with_the_title_of_a_merge(self):
        self.github.pull_request({'page.txt': 'two\n'})
        self.assertRefused(self.github.push({'page.txt': 'x\n'}, title='A change (#1)'), 'not signed by GitHub')

    def test_signed_by_someone_else(self):
        """The key is in the keyring and the signature is good, but it is not GitHub's."""
        commit = self.github.merge(self.github.pull_request({'page.txt': 'two\n'}), signer='stranger')
        self.assertRefused(commit, 'not signed by GitHub')

    def test_file_edited_on_github(self):
        """GitHub signs these too. There is no pull request behind it."""
        self.assertRefused(self.github.push({'page.txt': 'x\n'}, title='Update page.txt', signer='github'), 'no pull request number')

    def test_file_edited_on_github_with_a_borrowed_number(self):
        self.github.pull_request({'page.txt': 'two\n'})
        self.assertRefused(self.github.push({'page.txt': 'x\n'}, title='Update page.txt (#1)', signer='github'), 'its content is not the one of pull request #1')

    def test_something_slipped_in_the_merge(self):
        commit = self.github.merge(self.github.pull_request({'page.txt': 'two\n'}), extra={'back-door.txt': 'x\n'})
        self.assertRefused(commit, 'its content is not the one of pull request #1')

    def test_a_number_nobody_has(self):
        self.assertRefused(self.github.push({'page.txt': 'x\n'}, title='A change (#99)', signer='github'), '#99 was not found')

    def test_a_pull_request_that_conflicts(self):
        number = self.github.pull_request({'page.txt': 'two\n'})
        self.github.merge(self.github.pull_request({'page.txt': 'three\n'}))
        self.assertRefused(self.github.push({'page.txt': 'x\n'}, title=f'A change (#{number})', signer='github'), 'does not merge cleanly')

    def test_a_good_merge_does_not_hide_the_push_before_it(self):
        pushed = self.github.push({'page.txt': 'x\n'})
        self.github.merge(self.github.pull_request({'notes.txt': 'z\n'}))
        self.assertRefused(pushed, 'not signed by GitHub')

    def test_rewritten_history(self):
        self.github.merge(self.github.pull_request({'page.txt': 'two\n'}))
        self.trusted = self.repo.fetch()
        self.github.git('update-ref', 'refs/heads/main', f'{self.trusted}^')
        self.github.head = self.github.git('rev-parse', 'main')
        self.assertRefused(self.github.merge(self.github.pull_request({'new.txt': 'x\n'})), 'was rewritten')

    # GitHub does not answer: that says nothing about the merge.

    def test_github_goes_silent_before_the_pull_request_is_read(self):
        self.github.merge(self.github.pull_request({'page.txt': 'two\n'}))
        head = self.repo.fetch()
        self.repo.url = str(self.tmp / 'nowhere.git')
        with self.assertRaises(CommandFailed):
            refusal(self.repo, self.trusted, head)

    def test_signature_verdicts(self):
        """Only a good signature of a trusted key. Expired (X, Y), revoked (R), bad (B), unknown (E) and none (N) are not."""
        key = keys.ids['github']
        verdict = ''
        self.repo.git = lambda *args, **kw: verdict
        for letter, good in dict(G=True, U=True, X=False, Y=False, R=False, B=False, E=False, N=False).items():
            verdict = f'{letter}:{key}'
            self.assertEqual(self.repo.signed_by_github('c'), good, letter)
        verdict = 'G:' + '0' * 40
        self.assertFalse(self.repo.signed_by_github('c'))

    def test_the_key_shipped_with_the_engine_is_the_one_trusted_by_default(self):
        import subprocess
        from support import ENGINE
        from sites.config import DEFAULTS
        out = subprocess.run(['gpg', '--homedir', str(keys.private), '--batch', '--with-colons', '--show-keys', str(ENGINE / 'github/web-flow.gpg')],
                             capture_output=True, text=True, check=True).stdout
        shipped = [line.split(':')[9] for line in out.splitlines() if line.startswith('fpr:')]
        for signer in DEFAULTS['github']['signers']:
            self.assertIn(signer, shipped)


if __name__ == '__main__':
    unittest.main()
