"""What the tests share: a config in a temporary folder, a Docker that only remembers, visitors that find what a test
tells them to find, a GitHub made of a real git repo with really signed merges, and the contract of docs/deploys.md.
"""
import contextlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ENGINE = pathlib.Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ENGINE))

from sites import config as settings, deploy, newsite, outside, proxy, store  # noqa: E402
from sites.branch import Branch  # noqa: E402
from sites.errors import StepFailed  # noqa: E402
from sites.shell import CommandFailed  # noqa: E402

deploy.SETTLE = deploy.RELOAD = deploy.DRAIN = 0  # nothing to wait for: the app and the proxy are fake
os.umask(0o022)  # the one of root, whoever runs the tests: a user of Ubuntu has 0o002

SHOP = {'repo': 'https://github.com/me/shop.git', 'domain': 'www.example.com', 'aliases': ['example.com']}


class Case(unittest.TestCase):
    """A test with its own temporary folder and a config in it."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='sites-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def configure(self, sites=None, **more):
        """A config file and the folders install.sh makes. Paths point inside the temporary folder."""
        for folder in ('etc', 'opt/sites', 'opt/proxy/routes', 'state/deploys'):
            (self.tmp / folder).mkdir(parents=True, exist_ok=True)
        data = {'server': {'name': 'test server'}, 'paths': {
            'sites': str(self.tmp / 'opt/sites'), 'state': str(self.tmp / 'state'),
            'deploys': str(self.tmp / 'state/deploys'), 'routes': str(self.tmp / 'opt/proxy/routes'), 'backups': str(self.tmp / 'backups')}, 'sites': sites or {}, **more}
        (self.tmp / 'etc/config.json').write_text(json.dumps(data))
        shutil.copy(ENGINE / 'proxy/tunnel/_shared.yml', self.tmp / 'opt/proxy/routes')
        config = settings.load(self.tmp / 'etc/config.json')
        for site in config.sites.values():
            newsite.write_files(site, 'nextjs')
        return config

    def routes(self):
        """{name: content} of the proxy's folder, without what install.sh puts there."""
        return {f.name: f.read_text() for f in (self.tmp / 'opt/proxy/routes').iterdir() if f.name != '_shared.yml'}

    def state(self, config):
        """state.json as the dashboard reads it, checked against the contract."""
        document = json.loads((config.deploys_folder / 'state.json').read_text())
        self.assertEqual(contract_errors(document, config.deploys_folder), [])
        return document

    def project(self, config, name='shop'):
        return next(p for p in self.state(config)['projects'] if p['name'] == name)

    @contextlib.contextmanager
    def quiet(self):
        """Keeps what the engine prints, to look at it instead of showing it."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            yield out


# Docker and the visitors.

class FakeDocker:
    """Remembers images and what is in service. `broken` maps a step (build, trial, up) to the releases that fail in it,
    or to True for all of them."""

    def __init__(self):
        self.images, self.running, self.trial = [], None, None
        self.broken, self.calls, self.env = {}, [], None
        self.status, self.can_try, self.proxy_runs = 'online', True, True
        self.says = ''  # what a step that breaks writes
        self.log, self.not_ours = '', None
        self.variables = []  # what its containers were started with, besides the env files
        self.free = 1 << 62
        self.groups, self.dead = {}, set()  # copies: {container: (release, runtime.env)}, and the names of those that do not work
        self.memory = True
        self.networks = set()  # those the proxy is in

    def _step(self, step, release, log=None):
        self.calls.append((step, release))
        if log:
            log.write(f'fake {step} of {release}\n')
        broken = self.broken.get(step, ())
        if broken is True or release in broken:
            raise CommandFailed(['docker', step], self.says or f'fake failure of {step}')

    def container(self, site):
        if proxy.letter(site):
            found = {name: self.groups[name][0] for name in proxy.serving(site) if name in self.groups}
            return {'release': next(iter(found.values())), 'status': 'online' if set(found) - self.dead else 'down'} if found else None
        return {'release': self.running, 'status': self.status} if self.running else None

    def address(self, name):
        return name

    def room(self):
        return self.free

    def build(self, site, release, source, log, revision='', changed=False, clone=None):
        self.built_with, self.folders = (revision, changed), (source, clone)
        self.source = {str(f.relative_to(source)): f.read_text() for f in pathlib.Path(source).rglob('*') if f.is_file()}
        log.write(f'env given to the build: {site.build_env.read_text()}\n')
        self._step('build', release, log)
        self.images.append(release)

    def start_trial(self, site, release, log):
        if not self.can_try:
            return False
        self._step('trial', release, log)
        self.trial = release
        return True

    def stop_trial(self, site, log=None):
        self.trial = None

    def up(self, site, release, log=None, first=False, recreate=False):
        self.running, self.env = release, site.runtime_env.read_text()  # compose replaces the container before it fails
        self._step('up', release, log)

    def down(self, site, log=None):
        self.running = None

    def beside(self, site, release):
        now = proxy.letter(site)
        if site.side_by_side and self.can_try:
            return site.group_names('b' if now == 'a' else 'a')
        return [site.container] if now else None

    def fits(self, site, names, release):
        if not self.memory:
            raise StepFailed('not enough memory')

    def start_beside(self, site, names, release, log=None):
        if names == [site.container]:
            return self.up(site, release, log)
        for name in names:  # compose makes the containers before it fails
            self.groups[name] = (release, site.runtime_env.read_text())
        self._step('beside', release, log)

    def leave(self, site, log=None):
        self._step('leave', self.container(site) and self.container(site)['release'], log)
        now = proxy.letter(site)
        self.groups = {name: made for name, made in self.groups.items() if site.letter(name) in ('', now)}
        if now:
            self.running = None

    def copies(self, site):
        return {name: 'online' if name not in self.dead and (name in self.groups or self.running and name == site.container) else 'down'
                for name in proxy.serving(site)}

    def take_down(self, site):
        self._step('take_down', site.name)
        self.running, self.trial, self.groups = None, None, {}
        return [f'site-{site.name}_data']

    def remove_images(self, site):
        self.images = []
        return []

    def remove(self, place):
        self.calls.append(('remove', place.name))

    def remove_network(self, name, proxy):
        self.calls.append(('network', name))

    def follow_logs(self, site, follow):
        print(f'the logs of {", ".join(proxy.serving(site))}')

    def why_not_ours(self, site):
        return self.not_ours

    def name_running_image(self, site, release):
        self.images.append(release)
        self.running = release

    def releases(self, site):
        return list(self.images)

    def remove_image(self, site, release):
        self.images.remove(release)

    def cap_build_cache(self, size):
        self.calls.append(('cache', size))

    def allowed(self, site):
        return outside.Allowed(site.previews['contexts'])

    def logs(self, name, lines=200, since=None):
        return self.log

    def look(self, names):
        return {name: {'Config': {'Env': self.variables}} for name in names}

    def joined(self, proxy):
        return self.networks

    def join(self, site, proxy):
        self.calls.append(('join', site.name))
        return self.proxy_runs


class FakeVisitors:
    """`finds(where, release)` is what is wrong: where is "aside" or "in service"."""

    def __init__(self, docker, finds=lambda where, release: None):
        self.docker, self.finds, self.seen = docker, finds, []
        self.reads, self.route = True, ''  # false: the proxy keeps the last route it read, as Traefik does when a file is wrong

    def group(self, visitor, site):
        self.route = proxy.letter(site) if self.reads else self.route
        return self.route

    def reached(self, site):
        """The release visitors get, from the containers the proxy knows."""
        group = self.group(None, site)
        return next((made[0] for name, made in self.docker.groups.items() if site.letter(name) == group), None) if group else self.docker.running

    def problems_of(self, visitor, site, redirects=True):
        name = visitor.address.split(':')[0]
        where = 'in service' if name == '127.0.0.1' else 'aside'
        release = self.reached(site) if where == 'in service' else self.docker.trial if name == site.trial else \
            self.docker.running if name == site.container else self.docker.groups[name][0]
        self.seen.append((where, release, redirects))
        found = self.finds(where, release)
        return [found] if found else [], {'pages': 1, 'files': 0, 'redirects': 0}

    def log_errors(self, docker, site, name, since):
        return []


class FakeRepo:
    """Commits in a list, for tests that are not about git. Each is the merge of a pull request."""

    def __init__(self, *commits):
        self.commits, self.branch = list(commits), 'main'
        self.touches = {}  # the files a commit changes, when they are not the ones of the site

    def fetch(self):
        return self.commits[-1]

    def title(self, commit):
        return f'Change {commit[:4]} (#7)'

    def author(self, commit):
        return 'ann'

    def is_merge(self, commit):
        return False

    def contains(self, old, new):
        return self.commits.index(old) <= self.commits.index(new)

    def differ(self, old, new, ignore):
        between = self.commits[self.commits.index(old) + 1:self.commits.index(new) + 1]
        return any(f not in ignore for c in between for f in self.touches.get(c, ['page.txt']))

    def commit(self, name):
        found = [c for c in self.commits if c.startswith(name)]
        if not found:
            raise CommandFailed(['git', 'rev-parse'], 'unknown revision')
        return found[0]

    def export(self, commit, folder, ignore=()):
        pathlib.Path(folder).mkdir(parents=True)
        (pathlib.Path(folder) / 'page.txt').write_text(commit)


def commits(letters):
    return [letter * 40 for letter in letters]


class Shop:
    """One site with a fake Docker, fake visitors and a fake repo, and the real rest: what most tests start from."""

    def __init__(self, case, letters='a', repo=None, settings=None, **more):
        self.config = case.configure({'shop': {**SHOP, **(settings or {})}}, **more)
        self.site, self.docker = self.config.site('shop'), FakeDocker()
        self.visitors = FakeVisitors(self.docker)
        self.deployer = deploy.Deployer(self.config, self.docker, self.visitors)
        self.repo = repo or FakeRepo(*commits(letters))
        self.branch = Branch(self.config, self.deployer, self.site, self.repo)
        self.state = self.branch.state

    def do(self, what, *args, **kw):
        """Something the command does, with the lock it holds."""
        with store.lock(self.site, wait=0):
            return what(*args, **kw)

    def started(self):
        assert self.do(self.branch.start)['status'] == 'ready'
        return self

    def deploy(self, letter):
        """One more commit, put in service (or not)."""
        self.repo.commits += commits(letter)
        return self.do(self.deployer.release, self.site, self.repo, self.repo.fetch())

    def last(self):
        return self.state.history()[-1]

    def log(self, entry):
        return (self.site.logs / f'{entry["id"]}.log').read_text()


# GitHub.

class Keys:
    """Two signing keys, "github" and "stranger", and the keyring of the server, which knows both but trusts the first."""

    def __init__(self):
        if not shutil.which('gpg'):
            raise RuntimeError('these tests need gpg, like the engine')
        self.folder = pathlib.Path(tempfile.mkdtemp(prefix='keys-')).resolve()
        self.private, self.server = self.folder / 'a', self.folder / 'b'
        for home in (self.private, self.server):
            home.mkdir(mode=0o700)
        self.ids = {name: self._make(name) for name in ('github', 'stranger')}
        self._gpg(self.server, '--import', input=self._gpg(self.private, '--export'))

    def _gpg(self, home, *args, input=None):
        return subprocess.run(['gpg', '--homedir', str(home), '--batch', '-q', *args], input=input, check=True, capture_output=True).stdout

    def _make(self, name):
        self._gpg(self.private, '--pinentry-mode', 'loopback', '--passphrase', '', '--quick-gen-key', f'{name} <{name}@example.com>', 'ed25519', 'sign', 'never')
        out = self._gpg(self.private, '--with-colons', '--list-keys', f'{name}@example.com').decode()
        return next(line.split(':')[9] for line in out.splitlines() if line.startswith('fpr:'))

    def close(self):
        for home in (self.private, self.server):
            subprocess.run(['gpgconf', '--homedir', str(home), '--kill', 'all'], capture_output=True)
        shutil.rmtree(self.folder, ignore_errors=True)


class Link(str):
    """Instead of the content of a file: a symbolic link to this path."""


class GitHub:
    """A bare repo that behaves like github.com: a branch, pull requests kept under refs/pull, merges signed by it."""

    def __init__(self, folder, keys):
        self.url, self.keys, self.number = pathlib.Path(folder) / 'origin.git', keys, 0
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_SYSTEM='/dev/null', GNUPGHOME=str(keys.private),
                        GIT_INDEX_FILE=str(pathlib.Path(folder) / 'origin.index'),
                        **{f'GIT_{who}_{what}': value for who in ('AUTHOR', 'COMMITTER') for what, value in (('NAME', 'me'), ('EMAIL', 'me@example.com'))})
        subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(self.url)], check=True, env=self.env)
        self.head = self._commit(self._tree(None, {'page.txt': 'one\n', 'notes.txt': 'a\nb\nc\nd\ne\nf\ng\n'}), [], 'First version')
        self.git('update-ref', 'refs/heads/main', self.head)

    def git(self, *args, input=None):
        return subprocess.run(['git', '--git-dir', str(self.url), *args], input=input, check=True, capture_output=True, text=True, env=self.env).stdout.strip()

    def _tree(self, base, files):
        """The tree of `base` with these files changed."""
        self.git('read-tree', base) if base else self.git('read-tree', '--empty')
        for name, content in files.items():
            blob = self.git('hash-object', '-w', '--stdin', input=content)
            self.git('update-index', '--add', '--cacheinfo', f'{120000 if isinstance(content, Link) else 100644},{blob},{name}')
        return self.git('write-tree')

    def _commit(self, tree, parents, title, signer=None):
        sign = [f'-S{self.keys.ids[signer]}'] if signer else []
        return self.git('commit-tree', tree, *(a for p in parents for a in ('-p', p)), *sign, '-m', title)

    def _advance(self, commit):
        self.head = commit
        self.git('update-ref', 'refs/heads/main', commit)
        return commit

    def pull_request(self, files, base=None):
        """Opens a pull request from `base` (the branch as it is now) and returns its number."""
        base, self.number = base or self.head, self.number + 1
        head = self._commit(self._tree(base, files), [base], 'work in progress')
        self.git('update-ref', f'refs/pull/{self.number}/head', head)
        return self.number

    def merge(self, number, how='squash', title=None, signer='github', extra=None):
        """Merges it as github.com does. `extra` slips other files in the merge."""
        head = self.git('rev-parse', f'refs/pull/{number}/head')
        tree = self.git('merge-tree', '--write-tree', self.head, head).split('\n')[0]
        if extra:
            tree = self._tree(tree, extra)
        title = title or (f'A change (#{number})' if how == 'squash' else f'Merge pull request #{number} from me/change')
        return self._advance(self._commit(tree, [self.head] + ([head] if how == 'merge' else []), title, signer))

    def push(self, files, title='Quick fix', signer=None):
        """A commit made without a pull request."""
        return self._advance(self._commit(self._tree(self.head, files), [self.head], title, signer))


# The contract, docs/deploys.md, written as checks.

def contract_errors(document, folder=None):
    """What is wrong in a state.json. The names of the fields are fixed: one more or one less is an error."""
    errors = []

    def fields(where, value, wanted):
        if not isinstance(value, dict) or set(value) != set(wanted):
            errors.append(f'{where} has the wrong fields: {value}')
            return False
        for name, kind in wanted.items():
            if not kind(value[name]):
                errors.append(f'{where}.{name} is wrong: {value[name]!r}')
        return True

    text, whole = (lambda v: isinstance(v, str) and v), (lambda v: type(v) is int)
    number, flag = (lambda v: type(v) in (int, float)), (lambda v: type(v) is bool)
    maybe = lambda kind: lambda v: v is None or kind(v)  # noqa: E731
    commit = maybe(lambda v: isinstance(v, str) and len(v) == 7)
    share = maybe(lambda v: number(v) and 0 <= v <= 1)
    ms = lambda v: whole(v) and v > 1_600_000_000_000  # noqa: E731 - not seconds
    names = lambda v: isinstance(v, list) and all(isinstance(n, str) and '=' not in n for n in v)  # noqa: E731

    many = lambda v: isinstance(v, list)  # noqa: E731
    key = lambda v: isinstance(v, str) and re.fullmatch('[a-z0-9]([a-z0-9-]*[a-z0-9])?', v)  # noqa: E731
    RELEASE = {'id': text, 'at': ms, 'status': lambda v: v in ('ready', 'failed', 'restored'), 'seconds': maybe(number), 'environment': lambda v: v in ('production', 'preview'),
               'commit': commit, 'title': maybe(text), 'pr': maybe(whole), 'branch': maybe(text), 'author': maybe(text), 'log': flag}

    def versions(where, p, logs, environment):
        """What a project and a preview have in common."""
        if p['building']:
            fields('building', p['building'], {'id': maybe(text), 'since': ms, 'commit': commit, 'title': maybe(text), 'pr': maybe(whole), 'branch': maybe(text), 'author': maybe(text)})
        for r in p['releases']:
            fields('release', r, {**RELEASE, 'environment': lambda v: v == environment})
            log = folder and folder / 'logs' / logs / f'{r["id"]}.log'
            if log and r['log'] != log.exists():
                errors.append(f'{r["id"]}: log is {r["log"]}, the file says otherwise')
        ids = [r['id'] for r in p['releases']]
        if len(ids) != len(set(ids)):
            errors.append(f'two releases of {where} have the same id: {ids}')
        if ids != sorted(ids, reverse=True):
            errors.append(f'the newest release is not first: {ids}')
        if p['current'] and p['current'] not in ids:
            errors.append(f'current {p["current"]} is not in the list')

    if not fields('state', document, {'version': lambda v: v == 2, 'at': ms, 'server': bool, 'projects': lambda v: isinstance(v, list), 'requests': bool}):
        return errors
    fields('server', document['server'], {'name': text, 'disk': share, 'memory': share, 'load': maybe(number), 'cpus': maybe(whole)})
    for p in document['projects']:
        if not fields('project', p, {
            'name': text, 'domain': text, 'status': lambda v: v in ('online', 'down', 'stopped'), 'repo': lambda v: v.count('/') == 1,
            'branch': text, 'auto': flag, 'blocked': maybe(bool), 'current': maybe(text), 'building': maybe(bool), 'alert': maybe(bool), 'env': bool,
            'releases': lambda v: isinstance(v, list), 'previews': maybe(bool)}):
            continue
        fields('env', p['env'], {'runtime': names, 'build': names})
        versions('project', p, p['name'], 'production')
        if p['alert']:
            fields('alert', p['alert'], {'kind': lambda v: v in ('failed', 'refused'), 'commit': commit, 'reason': text, 'broken': flag})
        if p['blocked']:
            fields('blocked', p['blocked'], {'since': ms, 'reason': text})
        if not p['previews'] or not fields('previews', p['previews'], {'missing': names, 'problem': maybe(text), 'list': many, 'past': many}):
            continue
        for one in p['previews']['list']:
            if fields('preview', one, {'name': key, 'domain': lambda v: re.fullmatch(r'[a-z0-9.-]+', v), 'branch': maybe(text), 'pr': maybe(whole), 'status': lambda v: v in ('online', 'down', 'stopped'),
                                       'current': maybe(text), 'building': maybe(bool), 'alert': maybe(bool), 'releases': many}):
                versions('preview', one, f'{p["name"]}__{one["name"]}', 'preview')
                if one['alert']:
                    fields('alert', one['alert'], {'kind': lambda v: v == 'failed', 'commit': commit, 'reason': text, 'broken': flag})
        for r in p['previews']['past']:
            fields('past', r, {'name': key, **RELEASE, 'log': lambda v: v is False})
    kinds, asked = ('new', 'redeploy', 'rollback'), document['requests']  # "logs" is never one of the last requests
    if fields('requests', asked, {'allowed': lambda v: isinstance(v, list) and set(v) <= {*kinds, 'logs'}, 'last': lambda v: isinstance(v, list) and len(v) <= 20}):
        for r in asked['last']:
            fields('request', r, {'id': lambda v: isinstance(v, str) and re.fullmatch('[0-9a-f]{32}', v), 'kind': maybe(lambda v: v in kinds), 'project': maybe(text),
                                  'at': ms, 'by': maybe(text), 'status': lambda v: v in ('running', 'done', 'failed', 'refused'), 'message': maybe(text)})
        if len({r['id'] for r in asked['last']}) != len(asked['last']):
            errors.append('two requests have the same id')
        if [r['at'] for r in asked['last']] != sorted((r['at'] for r in asked['last']), reverse=True):
            errors.append('the newest request is not first')
    return errors


def app_log_errors(document):
    """What is wrong in a file of app-logs/."""
    if set(document) != {'version', 'project', 'preview', 'until', 'status', 'message', 'copies', 'cut', 'lines'} or document['version'] != 1:
        return [f'wrong fields: {document}']
    states = ('running', 'restarting', 'stopped', 'unknown', 'absent')
    errors = [f'wrong copy: {c}' for c in document['copies'] if set(c) != {'name', 'status'} or not re.fullmatch('[ab][1-8]', c['name']) or c['status'] not in states]
    errors += [f'wrong line: {line}' for line in document['lines'] if set(line) != {'at', 'copy', 'text'} or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{9}Z', line['at'])
               or line['copy'] not in (None, *(c['name'] for c in document['copies'])) or not isinstance(line['text'], str) or '\n' in line['text']]
    if [line['at'] for line in document['lines']] != sorted(line['at'] for line in document['lines']):
        errors.append('the lines are not in the order of time')
    if document['status'] not in states or type(document['cut']) is not bool or not (document['message'] is None or document['message']):
        errors.append(f'wrong status, cut or message: {document}')
    if not document['until'] > 1_600_000_000_000 or len(document['lines']) > 500:
        errors.append('wrong time, or too many lines')
    return errors


def repos_errors(document):
    """What is wrong in a repos.json."""
    if set(document) != {'version', 'at', 'repos', 'install'} or document['version'] != 1 or not document['at'] > 1_600_000_000_000:
        return [f'wrong fields: {document}']
    errors = [f'wrong repo: {r}' for r in document['repos'] if set(r) != {'name', 'branch', 'private', 'project'} or r['name'].count('/') != 1
              or not isinstance(r['branch'], (str, type(None))) or not isinstance(r['private'], (bool, type(None))) or not isinstance(r['project'], (str, type(None)))]
    return errors + ([] if document['install'] is None or document['install'].startswith('https://github.com/') else ['wrong address'])
