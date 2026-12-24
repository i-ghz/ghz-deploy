"""Previews: the versions of a site that are not in production, each at an address of its own, behind a password.

Which ones: the tip of every branch that the config names, and of every open pull request, up to `previews.most`. Only a commit that is
the tip of a branch of the repo itself is ever built, so nothing comes from a fork: whoever made it could already push there. Their rule is
not the one of production (merges.py), and nothing here can put a commit in production.

A preview is a site of its own for the rest of the engine (config.Preview): it is built, tried, checked and put back by deploy.py. This file
decides which ones exist, makes their compose file and their variables, and removes them. It has its own timer, so production never waits.
"""
import base64
import json
import re
import secrets
import shutil
import time
from typing import NamedTuple, Optional

from . import envfiles, outside, proxy
from .config import KEY, OF_PULL_REQUEST, Config, Place, Preview, key_of, load
from .docker import reads
from .errors import StepFailed, UserError
from .shell import CommandFailed, printable, run
from .source import Repo
from .store import State, alone, lock, write_json, write_text

USER = 'preview'
HASH = re.compile(r'\$apr1\$[./0-9A-Za-z]{1,8}\$[./0-9A-Za-z]{22}')
OPEN = re.compile(r'refs/pull/([1-9][0-9]{0,8})/merge')  # GitHub has it while a pull request is open and has no conflict
LEAST_ROOM = 4 * 1024 ** 3  # free disk space that the commits of previews never take: a build of production needs 3 GB to start
PATIENCE = 60 * 60_000  # a conflict, or a push that GitHub is still reading, hides a pull request for a while
HEAD = '''# {when} NAME=value, one per line. A value with a $ goes between single quotes.
# For previews only. Whoever can push a branch to the repo can read these values: never write one of production here.
# A line like "# NAME=" waits for a value. Delete those that previews do not need.
'''


class Version(NamedTuple):
    key: str                # pr-12, or the name of a branch as an address takes it
    branch: str
    pull_request: Optional[int]
    commit: str


class Access(NamedTuple):
    """What opens the previews of a site. The proxy only gets the hash."""
    password: str
    hash: str

    @property
    def line(self):
        return f'{USER}:{self.hash}'

    @property
    def header(self):
        return 'Basic ' + base64.b64encode(f'{USER}:{self.password}'.encode()).decode()


# Which ones. Everything here takes values and returns values.

def candidates(refs, site):
    """(versions of the branches of the config, versions of the open pull requests, the last one opened first), from every ref of the repo.
    Two pull requests of one commit have one preview, at the address of the first: a stranger who opens another one moves nothing."""
    tips = {ref.removeprefix('refs/heads/'): commit for ref, commit in refs.items() if ref.startswith('refs/heads/')}
    named = [Version(key_of(branch), branch, None, tips[branch]) for branch in site.previews['branches'] if branch in tips]
    if not site.previews['pullRequests']:
        return named, []
    own = {site.branch, *site.previews['branches']}
    branches = {commit: printable(branch)[:200] for branch, commit in sorted(tips.items(), reverse=True) if branch not in own}
    seen, pulls = {tips.get(branch) for branch in own}, []  # the same commit is online already
    for number in sorted((int(found[1]) for found in map(OPEN.fullmatch, refs) if found)):
        commit = refs.get(f'refs/pull/{number}/head')
        if commit in branches and commit not in seen:  # else a fork, or a branch that was deleted
            seen.add(commit)
            pulls.append(Version(f'pr-{number}', branches[commit], number, commit))
    return named, pulls[::-1]


def leaving(here, wanted, pulls, left, most, now):
    """The previews of `here` to remove. `wanted` are the names of those to keep, `pulls` of every open pull request, `left` says since when
    each of the others is not open any more."""
    out, taken = [], sum(OF_PULL_REQUEST.fullmatch(key) is not None for key in wanted)
    for key in here:
        if key in wanted:
            continue
        waits = OF_PULL_REQUEST.fullmatch(key) and key not in pulls and now - left.get(key, now) < PATIENCE and taken < most
        taken += bool(waits)
        if not waits:
            out.append(key)
    return out


# What exists on this server.

def keys(shared):
    """The names of the previews of a site, from their folders: the branches, then the pull requests, the last one first."""
    found = [f.name for f in shared.state.iterdir() if f.is_dir() and KEY.fullmatch(f.name)] if shared.state.is_dir() else []
    number = lambda key: int(key[3:]) if OF_PULL_REQUEST.fullmatch(key) else 0  # noqa: E731
    return sorted(found, key=lambda key: (number(key) > 0, -number(key), key))


def access(site):
    """The password of the previews of this site, made the first time. The proxy checks it with a hash, and never says it to the app."""
    state = State(site.shared)
    return Access(**state.get('access')) if state.get('access') else new_password(site)


def new_password(site):
    """144 random bits: nobody guesses them, so the quick hash that Traefik knows (apr1) is enough."""
    password = secrets.token_urlsafe(18)
    made = run(['openssl', 'passwd', '-apr1', '-stdin'], stdin=f'{password}\n', timeout=20).strip()
    if not HASH.fullmatch(made):
        raise UserError('openssl did not make the hash of a password')
    State(site.shared).update(access={'password': password, 'hash': made})
    return Access(password, made)


def existing(config, site):
    """Every preview of this site, as it was last built."""
    out = []
    for key in keys(site.shared):
        preview = Preview(config, site, key, '', access=access(site))
        about = State(preview).get('version') or {}
        preview.branch, preview.pull_request = about.get('branch') or '', about.get('pull_request')
        out.append(preview)
    return out


# Their variables.

def files_of(site):
    """(file of the previews, the same one of production, when it is read)."""
    return ((site.shared.runtime_env, site.runtime_env, 'Read when a preview starts.'), (site.shared.build_env, site.build_env, 'Read while a preview is built.'))


def offer(site):
    """Writes the two files, and in them the name of each variable of production that was never offered. Never its value."""
    site.shared.folder.mkdir(mode=0o755, parents=True, exist_ok=True)
    state = State(site.shared)
    offered = state.get('offered') or {}
    for file, production, when in files_of(site):
        text = envfiles.read(file) or HEAD.format(when=when)
        known = {*offered.get(file.name, ()), *envfiles.names(file), *envfiles.waiting(file)}
        new = [name for name in dict.fromkeys([*envfiles.names(production), *envfiles.waiting(production)]) if name not in known]
        if new or not file.exists():
            write_text(file, text.rstrip('\n') + '\n' + ''.join(f'# {name}=\n' for name in new))
        if new:
            offered = {**offered, file.name: sorted({*offered.get(file.name, ()), *new})}
            state.update(offered=offered)


def missing(site):
    """Names of the variables that production has, and that previews wait for."""
    return list(dict.fromkeys(name for file, _, _ in files_of(site) for name in envfiles.waiting(file)))


SECRET = re.compile(r'SECRET|TOKEN|PASSW|PRIVATE|KEY|CREDENTIAL|DATABASE|_URL$|_URI$|_DSN$')
PUBLIC = re.compile(r'(?:NEXT_PUBLIC|VITE|PUBLIC|REACT_APP|VUE_APP|GATSBY)_')


def copied(site):
    """Names that look like the one of a secret, and have in previews the value of production."""
    def values(files):
        return {(name, envfiles.bare(value)) for file in files for name, value in envfiles.entries(envfiles.read(file)) if name}
    same = values(site.shared.env_files) & values(site.env_files)
    return sorted({name for name, value in same if value and SECRET.search(name.upper()) and not PUBLIC.match(name)})


# What they may read outside of the repo.

def set_folders(config, name, change):
    """Writes `previews.contexts` of a site: what change(the list of now) returns. Gives back the config with it."""
    with alone(config.state_folder / 'new.lock'):
        data = load(config.file).data  # as it is now: a person or the dashboard may have changed it meanwhile
        if name not in data['sites']:
            raise UserError(f'{name} has left the config')
        entry = data['sites'][name]
        given = entry.get('previews') or {}
        entry = {**entry, 'previews': {**given, 'contexts': change(list(given.get('contexts') or []))}}
        config = Config({**data, 'sites': {**data['sites'], name: entry}}, config.file)
        write_json(config.file, config.data, 0o600)
    return config


class Previews:
    """The previews of one site. Every method that changes something is called with lock(site.shared) held."""

    def __init__(self, config, deployer, site, repo=None):
        self.config, self.deployer, self.docker, self.site = config, deployer, deployer.docker, site
        self.repo = repo or Repo.of(config, site, site.shared.state)
        self.state = State(site.shared)

    def poll(self):
        """Makes the previews match what is open on GitHub. When GitHub does not answer, the error goes up: nothing is made, nothing leaves."""
        here = keys(self.site.shared)
        if not self.site.has_previews or not State(self.site).get('trusted'):
            return self.remove(here)
        here = self.leave_closed(here)
        named, pulls = candidates(self.repo.refs(), self.site)
        production = State(self.site).get('trusted')
        ignore, most = self.site.ignore, self.site.previews['most'] if self.site.previews['pullRequests'] else 0
        try:
            self.repo.bring([v.commit for v in (*named, *pulls)] + ([production] if ignore else []), self._watch)
        except StepFailed:  # no room for the new ones: those that are closed leave all the same, and make some
            still = {v.key for v in (*named, *pulls)}
            self.remove(leaving(here, still, still, self._left(here, still), most, now()))
            raise
        if ignore:  # a pull request that only changes what the site is not made of
            pulls = [v for v in pulls if self.repo.differ(production, v.commit, ignore)]
        newest = sorted(pulls, key=lambda v: (self.repo.time_of(v.commit), v.pull_request), reverse=True)[:self.site.previews['most']]
        wanted = {v.key: v for v in (*named, *newest)}
        self.remove(leaving(here, wanted, {v.key for v in pulls}, self._left(here, wanted), most, now()))
        offer(self.site)
        problems = []
        for version in wanted.values():
            try:
                self._follow(version)
            except (CommandFailed, OSError) as e:  # the next one may do better
                problems.append(e)
        if problems:
            raise problems[0]

    def leave_closed(self, here):
        """Takes away the previews that read a folder of this server which they may not read any more: its owner said so, or something came in it.
        It is in their image and in front of them, so nothing less closes it. Returns the others. The next minute makes them again, if they can be."""
        allowed, gone = self.docker.allowed(self.site), []
        for key in here:
            try:
                file = Place(self.config, f'{self.site.name}__{key}').state / 'compose.yml'
                for path in reads(json.loads(file.read_text(encoding='utf8'))):
                    allowed.look(path)
            except FileNotFoundError:  # it was never built
                pass
            except outside.Closed as e:
                print(f'{self.site.name}: the preview {key} reads a folder that is closed to previews ({e})', flush=True)
                gone.append(key)
        self.remove(gone)
        return [key for key in here if key not in gone]

    def _watch(self):
        if shutil.disk_usage(self.site.shared.state).free < LEAST_ROOM:
            raise StepFailed(f'less than {LEAST_ROOM // 1024 ** 3} GB free on the disk: the new commits of the previews wait')

    def _left(self, here, wanted):
        """{name: since when} of the previews that are not wanted any more."""
        before = self.state.get('left') or {}
        left = {key: before.get(key, now()) for key in here if key not in wanted}
        if left != before:
            self.state.update(left=left)
        return left

    def _follow(self, version):
        """Builds this version if it is not the one of its preview. A commit that failed is not tried again: the next one is."""
        preview = Preview(self.config, self.site, version.key, version.branch, version.pull_request, access(self.site))
        with lock(preview, wait=5):
            state = State(preview)
            state.update(version={'branch': version.branch, 'pull_request': version.pull_request})
            if state.get('handled') == version.commit:
                if self.docker.container(preview):
                    proxy.put(self.config, preview)  # the domain, the password or the middlewares may have changed
                return
            try:
                write_text(preview.folder / 'compose.yml', self.docker.preview(self.site, preview))
            except UserError as e:
                self.state.update(problem=str(e))
                raise
            if self.state.get('problem'):
                self.state.update(problem=None)
            if not self.docker.join(preview, self.config.proxy_container):
                raise UserError(f'the proxy ({self.config.proxy_container}) does not run')
            entry = self.deployer.release(preview, self.repo, version.commit)
            state.update(handled=version.commit, alert=None if entry['status'] == 'ready' else {'kind': 'failed', 'commit': version.commit, 'reason': entry['reason']})
        self.deployer.report()

    def connect(self):
        """Writes the routes again, for instance after a new password."""
        for preview in existing(self.config, self.site):
            if self.docker.container(preview):
                proxy.put(self.config, preview)

    def again(self, key=None):
        """The timer builds this preview once more, or all of them."""
        for preview in existing(self.config, self.site):
            if key in (None, preview.key_name):
                State(preview).update(handled=None)

    def remove(self, gone):
        for key in gone:
            remove(self.config, self.docker, self.site.shared, key)
        if gone:
            if not keys(self.site.shared):
                self.docker.remove_network(self.site.shared.network, self.config.proxy_container)
            self.deployer.report()


def remove(config, docker, shared, key):
    """Its address first, its folder last: cut before the end, the next minute starts again."""
    place = Place(config, f'{shared.name}__{key}')
    with lock(place, wait=5):
        proxy.remove(config, place)
        docker.remove(place)
        past = State(shared)
        known = {(line['name'], line['id']) for line in past.history()}
        lines = [{**entry, 'name': key} for entry in State(place).history() if (key, entry['id']) not in known]
        if lines:
            past.replace_history(sorted([*past.history(), *lines], key=lambda line: line['at']))
        shutil.rmtree(place.logs, ignore_errors=True)
        shutil.rmtree(place.state)
    print(f'{shared.name}: the preview {key} is gone', flush=True)


def orphans(config):
    """[(site, name)] of the previews whose site has left the config."""
    folders = [f for f in config.state_folder.glob('*/previews') if f.parent.name not in config.sites]
    return [(f.parent.name, key.name) for f in folders for key in f.iterdir() if key.is_dir() and KEY.fullmatch(key.name)]


def now():
    return int(time.time() * 1000)
