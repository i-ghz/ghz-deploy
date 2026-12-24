"""The server's own clone of a site's repo: fetch, read a commit, copy its files out. It never runs code of the repo."""
import os
import pathlib
import re
import shlex
import stat
import tempfile
import time

from .errors import StepFailed
from .shell import CommandFailed, printable, run, run_watched

POINTER = b'version https://git-lfs.github.com/spec/'  # what git gives instead of a file that is kept in Git LFS
REF = re.compile(r'([0-9a-f]{40,64})\t(refs/\S+)')


class Repo:
    """A bare clone in /var/lib/sites/<site>/repo.git. GitHub is only read: with the deploy key of the repo for a git@ address, else
    with the GitHub App, whose `login` gives what git needs each time it asks GitHub something."""

    def __init__(self, path, url, branch, *, key=None, known_hosts=None, login=None, gnupg=None, signers=()):
        self.path, self.url, self.branch, self.signers = pathlib.Path(path), str(url), branch, set(signers)
        self.login = login or dict
        # Nothing from the machine's git settings, no question asked, GitHub's host keys only.
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_SYSTEM='/dev/null', GIT_TERMINAL_PROMPT='0')
        if gnupg:
            self.env['GNUPGHOME'] = str(gnupg)
        if key:
            self.env['GIT_SSH_COMMAND'] = (
                f'ssh -i {shlex.quote(str(key))} -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 -o StrictHostKeyChecking=yes '
                f'-o UserKnownHostsFile={shlex.quote(str(known_hosts))}')

    @classmethod
    def of(cls, config, site, folder=None):
        """`folder`: another place than the state of the site, for a clone of its own."""
        ssh = site.repo.startswith('git@')
        return cls((folder or site.state) / 'repo.git', site.repo, site.branch, key=site.key if ssh else None, known_hosts=config.folder / 'known_hosts',
                   login=(lambda: config.app.git_env(site.repo_name)) if config.app and not ssh else None,
                   gnupg=config.folder / 'gnupg', signers=config.signers)

    def git(self, *args, timeout=120, env=None):
        return run(['git', '--git-dir', str(self.path), *args], timeout=timeout, env={**self.env, **(env or {})}).strip('\n')

    def ask_github(self, *args, timeout=120):
        """The git commands that talk to GitHub, and the only ones that get the token."""
        return self.git(*args, timeout=timeout, env=self.login())

    def _made(self):
        if not self.path.exists():
            run(['git', 'init', '-q', '--bare', str(self.path)], env=self.env)

    def _copy(self, ref):
        """Git keeps the part it had received when a copy is cut, and never looks at it again: the next one starts from zero, and a poll that
        fails every minute would fill the disk. Before too, for what a power cut left. One copy at a time: the caller has the lock of the site."""
        self._sweep()
        try:
            self.ask_github('fetch', '-q', '--no-tags', self.url, f'+{ref}:{ref}', timeout=600)
        except BaseException:
            self._sweep()
            raise

    def _sweep(self):
        for kind in ('pack/tmp_*', '??/tmp_obj_*'):
            for left in (self.path / 'objects').glob(kind):
                left.unlink(missing_ok=True)

    def fetch(self):
        """Last commit of the branch on GitHub."""
        self._made()
        self._copy(f'refs/heads/{self.branch}')
        return self.git('rev-parse', f'refs/heads/{self.branch}')

    def fetch_pull_request(self, number):
        """The last commit of a pull request, as a name git understands, or None if GitHub has no such pull request.
        GitHub keeps it after the merge. When GitHub does not answer this raises: it says nothing about the merge."""
        ref = f'refs/pull/{number}/head'
        if not self.ask_github('ls-remote', self.url, ref):
            return None
        self._copy(ref)
        return ref

    def refs(self):
        """{name: commit} of every branch and pull request, as GitHub has them now. Nothing is copied. Only a "\\n" ends a line: git allows in the
        name of a branch the other characters that Python cuts at, and "dev" would be the commit of whoever pushed "dev<one of them>x"."""
        self._made()
        said = self.ask_github('ls-remote', self.url, 'refs/heads/*', 'refs/pull/*')
        return {ref: commit for commit, ref in (found.groups() for found in map(REF.fullmatch, said.split('\n')) if found)}

    def bring(self, commits, watch):
        """The files of these commits, without the history before them. Those of the times before leave the disk first. `watch` looks at
        the room left, before and during the copy: nobody has read these commits, and they can hold anything."""
        names = {commit: f'refs/previews/{commit}' for commit in commits}
        here = set(self.git('for-each-ref', '--format=%(refname)', 'refs/previews').split())
        missing, past = [f'+{commit}:{name}' for commit, name in names.items() if name not in here], here - set(names.values())
        for name in past:
            self.git('update-ref', '-d', name)
        if past:
            self.git('gc', '-q', '--prune=now', timeout=600)
        if missing:
            watch()
            args = ['git', '--git-dir', str(self.path), 'fetch', '-q', '--no-tags', '--depth', '1', self.url, *missing]
            with tempfile.TemporaryFile('w+', errors='replace') as said:
                try:
                    run_watched(args, watch, log=said, timeout=600, env={**self.env, **self.login()})
                except BaseException as e:
                    self.git('prune', '--expire=now')  # git leaves what it had copied when it is stopped
                    if not isinstance(e, CommandFailed):
                        raise
                    said.seek(0)
                    raise CommandFailed(args, said.read() or e.output) from None

    def time_of(self, commit):
        """Seconds since 1970, as the person who made the commit has them. 0 for a date that cannot be right: it would come first for ever."""
        when = self.git('log', '-1', '--format=%ct', commit)
        return int(when) if when.isdecimal() and int(when) < time.time() + 86400 else 0

    def commit(self, name):
        """The full id of a commit given by its first characters."""
        return self.git('rev-parse', '--verify', f'{name}^{{commit}}')

    def contains(self, old, new):
        """True when `old` is `new` or one of the commits before it."""
        try:
            self.git('merge-base', '--is-ancestor', old, new)
            return True
        except CommandFailed:
            return False

    def differ(self, old, new, ignore):
        """True when these two commits do not have the same files outside of `ignore`. A folder holds all that is in it, and `*.md`
        is every such file of the repo. A file that moved counts on both sides."""
        return bool(self.git('diff-tree', '-r', '-z', '--no-renames', '--name-only', old, new, '--', *(f':(exclude){path}' for path in ignore)))

    def title(self, commit):
        return printable(self.git('log', '-1', '--format=%s', commit))

    def is_merge(self, commit):
        """Two parents or more: "Create a merge commit" on GitHub, and not "Squash and merge"."""
        return len(self.git('rev-list', '--parents', '-n', '1', commit).split()) > 2

    def author(self, commit):
        return printable(self.git('log', '-1', '--format=%an', commit))

    def signed_by_github(self, commit):
        """True only for a good signature, not expired nor revoked, made with one of the trusted keys."""
        try:
            verdict, fingerprint = self.git('log', '-1', '--format=%G?:%GF', commit).split(':', 1)
        except CommandFailed:
            return False
        # G and U are good signatures. U: GitHub's key was imported in this keyring, nobody certified it here.
        return verdict in ('G', 'U') and fingerprint in self.signers

    def export(self, commit, folder, ignore=()):
        """The files of one commit, nothing else, in a new folder. Refused when some are not in the repo itself, except in `ignore`: the
        site would go live without them, and no check would notice."""
        folder = pathlib.Path(folder)
        folder.mkdir(parents=True)
        index = {'GIT_INDEX_FILE': str(folder.parent / 'index')}
        self.git('--work-tree', str(folder), 'checkout', '-f', commit, '--', '.', timeout=600, env=index)
        stay_inside(folder)
        listed = self.git('--work-tree', str(folder), 'ls-files', '-s', '-z', '--', '.', *(f':(exclude){path}' for path in ignore), env=index)
        for line in filter(None, listed.split('\0')):
            about, path = line.split('\t', 1)
            what = 'is a submodule' if about.startswith('160000 ') else 'is kept in Git LFS' if is_pointer(folder / path) else None
            if what:
                raise StepFailed(f'{printable(path)} {what}, which this engine does not read. If the site does not need it, add it to "ignore" in its config')


def is_pointer(path):
    try:
        found = os.lstat(path)
        if not stat.S_ISREG(found.st_mode) or not len(POINTER) < found.st_size < 1024:
            return False
        with open(path, 'rb') as f:
            return f.read(len(POINTER)) == POINTER
    except OSError:  # a name that is not UTF-8
        return False


def stay_inside(folder):
    """Refuses a link that leaves the repo. Docker reads some files of it on the server itself (Dockerfile, .dockerignore):
    through such a link, a pull request could show a file of the server in the build log."""
    root = os.path.realpath(folder)
    for here, folders, files in os.walk(root):
        for name in folders + files:
            path = os.path.join(here, name)
            if os.path.islink(path) and os.path.commonpath([root, os.path.realpath(path)]) != root:
                raise StepFailed(f'the repo has a link that leaves it: {printable(os.path.relpath(path, root))}')
