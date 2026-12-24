"""The config file (/etc/sites/config.json): default values, checks, and where each site keeps its files.

Only what differs from DEFAULTS needs to be in the file. An unknown setting is an error, so a typo is never silent.
"""
import copy
import json
import os
import pathlib
import re

from . import github
from .errors import UserError

FILE = '/etc/sites/config.json'

DEFAULTS = {
    'server': {'name': 'my server'},
    'paths': {
        'sites': '/opt/sites',               # one folder per site: compose.yml, Dockerfile, env files
        'state': '/var/lib/sites',           # history, git clones, locks
        'deploys': '/var/lib/sites/deploys', # what the dashboard reads
        'routes': '/opt/proxy/routes',       # where Traefik reads its routes, one file per site
        'requests': '/var/lib/sites-requests',  # where the dashboard leaves what it asks for. sites-requests.path watches it too
        'backups': '/var/backups/sites',     # the backups, encrypted. For root only
    },
    # tunnel: visitors come through a Cloudflare tunnel, no open port. direct: ports 80 and 443 are open.
    # existing: the server had its own Traefik before this engine, which only writes routes for it.
    # address: where that Traefik answers in plain HTTP on this server, for the page checks.
    # networks: of Docker, that the proxy joins too, for a container that is not a site. Its own route file is yours to write.
    'proxy': {'mode': 'tunnel', 'container': 'traefik', 'address': '127.0.0.1:8080', 'networks': []},
    # Ports of this server that containers may use, as ["5432"] for a database that runs outside Docker. Read by
    # bin/sites-firewall, in tunnel and direct modes: `systemctl restart sites-firewall` after a change.
    'firewall': {'hostPorts': []},
    'releases': {'keep': 5, 'keepFailedLogs': 3, 'buildCache': '6GB'},
    'github': {
        'signers': ['968479A1AFF927E37D1A566BB5690EEEBB952194'],  # what GitHub signs merges with (https://github.com/web-flow.gpg)
        'app': '',  # the GitHub App that reads your repos, written by `sites github connect`. Empty: one deploy key per repo
    },
    # What a person may ask for on the dashboard, by name: "new", "redeploy", "rollback", "logs". Empty: nothing, and what the
    # dashboard writes is not even read. What each one opens: engine/README.md, "Security".
    'requests': {'allow': []},
    # Where previews answer: "example.dev" gives https://pr-12-shop.example.dev. Every name under it must lead to this server. Take a
    # domain that no site of yours uses: a page may share its cookies with the other names of its domain.
    'previews': {'domain': ''},
    # Copies of what this server would lose, encrypted for a key whose private half is not here (backup.py). `sites backup key` comes first.
    'backups': {
        'auto': False,  # one every night (sites-backup.timer)
        'keep': 7,      # how many stay on this server
        'also': [],     # other files and folders to put in: ["/var/lib/docker/volumes/dashboard_data/_data"]
        'without': [],  # what to leave out: the name of a volume, or a path. ["shop_cache"]
    },
    'sites': {},
}

SITE = {
    'repo': '',
    'branch': 'main',
    'domain': '',         # the one domain that shows the site
    'aliases': [],        # domains that redirect to it
    'port': 3000,         # the port the app listens on in its container
    'subdir': '.',        # folder of the repo to build, for a monorepo
    'copies': 1,          # how many of the app run at once, behind the proxy: one Node process keeps one CPU busy, no more
    'sideBySide': False,  # with one copy too, start a new version next to the old one, as a site with several copies always does
    'ignore': [],         # ["docs", "apps/admin", "*.md"]: a merge that only changes these builds nothing. A folder holds all that is in it
    'auto': True,         # deploy merged pull requests by itself. false: they wait for `sites redeploy`
    'middlewares': ['ratelimit@file', 'headers@file', 'compress@file', 'wait@file'],
    # Names in Docker. Empty: made from the site's name. Only needed for a site that ran here before this engine
    # (`sites adopt`), to go on with its container, its network and its images.
    'docker': {
        'project': '',    # compose project. Empty: the name of the container
        'service': 'site',
        'container': '',  # empty: site-<name>
        'network': '',    # empty: site-<name>
        'image': '',      # empty: sites/<name>. The tag is the release
    },
    'check': {
        'pages': ['/'],
        'sitemap': None,  # "/sitemap.xml": its pages are checked too
        'maxPages': 60,   # of the sitemap, spread over the whole list
        'headers': [],    # headers the home page must send
        'logErrors': 'Failed to update prerender cache|EROFS|ENOSPC|EACCES|Cannot find module',
    },
    # Versions that are not in production, behind a password (previews.py). Off by default: with them, whoever can push a branch to the
    # repo runs code on this server.
    'previews': {
        'pullRequests': False,  # one for each open pull request made from a branch of the repo. Never for a fork
        'branches': [],         # ["dev"]: a branch that always has one, at the same address
        'most': 3,              # pull requests that have one at the same time: those with the newest commits
        'contexts': [],         # folders of this server, outside of the repo, that they may read. `sites previews <site> allow` writes it (outside.py)
    },
}

REQUESTS = ('new', 'redeploy', 'rollback', 'logs')
MOST_COPIES = 8  # and never more than the CPUs of the server
MOST_PREVIEWS = 10
NAME = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?')
DOMAIN = re.compile(r'(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]')
REPO = re.compile(r'(?:git@github\.com:|https://github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?')
# What Docker accepts, and never something that starts with a dash: these names end up in its arguments.
DOCKER = {
    'project': re.compile(r'[a-z0-9][a-z0-9_-]{0,62}'),
    **{k: re.compile(r'[A-Za-z0-9][\w.-]{0,62}', re.A) for k in ('service', 'container', 'network')},
    'image': re.compile(r'(?=.{1,128}$)[a-z0-9]+(?:[._/-]{1,2}[a-z0-9]+)*'),
    'volume': re.compile(r'[A-Za-z0-9][\w.-]{0,199}', re.A),
}
NO_FILES = ('dev', 'proc', 'run', 'sys')  # what the system shows as files there is not on a disk
IGNORE = re.compile(r'(?!/)(?=.*\w)[^\x00-\x1f]+')  # a path of the repo, * allowed. Never only "*" or ".": nothing would be built any more
BRANCH = re.compile(r'(?!.*(?:\.\.|//|@\{))[A-Za-z0-9][\w./-]{0,199}')
KEY = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,60}[a-z0-9])?')  # the name of a preview: pr-12, or a branch
OF_PULL_REQUEST = re.compile(r'pr-[0-9]+')


def merge(defaults, given, where):
    """The defaults with the given values on top. Refuses unknown settings and wrong types."""
    if not isinstance(given, dict):
        raise UserError(f'{where or "config"} must be an object')
    out = copy.deepcopy(defaults)
    for key, value in given.items():
        name = f'{where}.{key}' if where else key
        if key not in defaults:
            raise UserError(f'unknown setting: {name}')
        default = defaults[key]
        if isinstance(default, dict) and key != 'sites':
            value = merge(default, value, name)
        elif default is None:
            if value is not None and not isinstance(value, str):
                raise UserError(f'{name} must be text or null')
        elif type(value) is not type(default):
            raise UserError(f'{name} must be {dict(bool="true or false", int="a number", str="text", list="a list", dict="an object")[type(default).__name__]}')
        elif isinstance(value, list) and not all(isinstance(v, str) for v in value):
            raise UserError(f'{name} must be a list of texts')
        out[key] = value
    return out


class Place:
    """Every name and path made from the name of a site, or of a preview: `shop__pr-12`. There is no "_" in the name of a site, so no site
    and no preview can take a name of another one. This alone is enough to remove a preview whose site has left the config."""

    def __init__(self, config, name, docker=None):
        self.name, (site, _, key) = name, name.partition('__')
        d = {**SITE['docker'], **(docker or {})}
        # Files.
        self.folder = config.sites_folder / name
        self.state = config.state_folder / site / 'previews' / key if key else config.state_folder / name
        self.logs = config.deploys_folder / 'logs' / name
        self.route = config.routes_folder / f'{name}.yml'
        # Docker names. By default a site and a trial never share a prefix: no site can collide with another's trial.
        self.container, self.network = d['container'] or f'site-{name}', d['network'] or f'site-{name}'
        self.project, self.service = d['project'] or self.container, d['service']
        self.images, self.trial = d['image'] or f'sites/{name}', f'trial-{name}'

    def image(self, release):
        return f'{self.images}:{release}'


class Shared:
    """What the previews of a site have in common, and never share with production: variables, password, network, a clone of the repo and the
    packages kept between builds."""

    def __init__(self, config, site):
        self.name = site.name
        self.folder, self.state = site.folder / 'previews', site.state / 'previews'
        self.runtime_env, self.build_env = self.folder / 'runtime.env', self.folder / 'build.env'
        self.env_files = (self.runtime_env, self.build_env)
        self.network, self.cache = f'site-{site.name}__previews', f'sites:{site.name}__previews'


class Site(Place):
    """One site: its settings, and every name and path made from them."""
    called = NAME
    pull_request = access = None  # only a preview has them
    keep = None                   # releases whose image stays. None: `releases.keep`
    build_slice = 'sitesbuild.slice'
    mark = ''                     # in front of the mark of build.env (envfiles.build_revision)

    def __init__(self, config, name, settings):
        where = f'sites.{name}'
        if not self.called.fullmatch(name):
            raise UserError(f'{where}: a name is made of small letters, digits and dashes inside (40 at most)')
        s = merge(SITE, settings, where)
        super().__init__(config, name, s['docker'])
        self.settings = s
        self.repo, self.branch, self.subdir = s['repo'], s['branch'], s['subdir']
        self.domain, self.aliases = s['domain'], s['aliases']
        self.port, self.auto, self.check, self.middlewares = s['port'], s['auto'], s['check'], s['middlewares']
        found = REPO.fullmatch(self.repo)
        if not found:
            raise UserError(f'{where}.repo must look like git@github.com:me/my-site.git')
        self.repo_name = found[1]
        if not BRANCH.fullmatch(self.branch):
            raise UserError(f'{where}.branch is not a branch name')
        for domain in [self.domain, *self.aliases]:
            if not isinstance(domain, str) or not DOMAIN.fullmatch(domain):
                raise UserError(f'{where}: {domain!r} is not a domain (small letters, no https://, no path)')
        if self.domain in self.aliases:
            raise UserError(f'{where}: {self.domain} cannot redirect to itself')
        if pathlib.PurePosixPath(self.subdir).is_absolute() or '..' in pathlib.PurePosixPath(self.subdir).parts:
            raise UserError(f'{where}.subdir must stay inside the repo')
        self.ignore = s['ignore']
        for path in self.ignore:
            if not IGNORE.fullmatch(path) or '..' in pathlib.PurePosixPath(path).parts:
                raise UserError(f'{where}.ignore: {path!r} is not a path of the repo, like docs or *.md')
            if pathlib.PurePosixPath(self.subdir).is_relative_to(path):
                raise UserError(f'{where}.ignore: {path} holds the folder that is built ({self.subdir}): no merge would be deployed')
        if not 0 < self.port < 65536:
            raise UserError(f'{where}.port is not a port')
        for page in [*self.check['pages'], self.check['sitemap'] or '/']:
            if not page.startswith('/'):
                raise UserError(f'{where}.check: {page!r} must start with /')
        self.copies, self.side_by_side = s['copies'], s['sideBySide'] or s['copies'] > 1
        most = max(1, min(MOST_COPIES, os.cpu_count() or 1))
        if not 1 <= self.copies <= most:
            raise UserError(f'{where}.copies must be from 1 to {most} on this server ({os.cpu_count()} CPUs)')
        self.runtime_env, self.build_env = self.folder / 'runtime.env', self.folder / 'build.env'
        self.env_files = (self.runtime_env, self.build_env)
        self.key = config.folder / 'keys' / name
        self.cache = self.images.replace('/', ':')
        self.marks = self  # whose state keeps the key of those marks
        self.previews, self.previews_domain, self.shared = s['previews'], config.previews_domain, Shared(config, self)
        for path in self.previews['contexts']:
            if not path.startswith('/') or os.path.normpath(path) != path or not path.isprintable():
                raise UserError(f'{where}.previews.contexts: {path!r} is not the path of a folder, like /srv/articles')
        self.own_folders = config.own_folders
        for key, value in dict(container=self.container, project=self.project, service=self.service, network=self.network, image=self.images).items():
            if not DOCKER[key].fullmatch(value):
                raise UserError(f'{where}.docker.{key}: {value!r} is not a name Docker accepts')

    @property
    def has_previews(self):
        return bool(self.previews['pullRequests'] or self.previews['branches'])

    def preview_domain(self, key):
        """One name in front of the domain, never two: a free certificate for "*.example.dev" covers no more."""
        return f'{key}-{self.name}.{self.previews_domain}'

    # The copies of one release are a group, "a" or "b": a new release starts in the one that is free. Both are here because
    # the same release can be in the two, when only its variables changed. A letter and a number after the last dash: no
    # name of a site can give the same names.

    def group(self, letter):
        """The compose project of a group."""
        return f'copy-{self.name}-{letter}'

    def group_names(self, letter):
        return [f'{self.group(letter)}{n}' for n in range(1, self.copies + 1)]

    def letter(self, container):
        """The group this container is in, or an empty text."""
        found = re.fullmatch(f'copy-{self.name}-([ab])[0-9]', container)
        return found[1] if found else ''


def key_of(branch):
    """The name of the preview of a branch, for its address and its files."""
    return re.sub(r'[^a-z0-9]+', '-', branch.lower()).strip('-')


class Preview(Site):
    """One version of a site that is not in production. It has the settings of its site, and nothing that production holds: the container, the
    images, the network, the variables, the address and the folders are its own. Its compose file is made by docker.preview_config()."""
    called = re.compile(rf'(?:{NAME.pattern})__(?:{KEY.pattern})')
    keep = 1
    build_slice = 'sitesbuild-previews.slice'
    mark = 'preview'

    def __init__(self, config, site, key, branch, pull_request=None, access=None):
        super().__init__(config, f'{site.name}__{key}', {
            **site.settings, 'domain': site.preview_domain(key), 'aliases': [], 'copies': 1, 'sideBySide': False, 'docker': {}, 'previews': {},
            'check': {**site.check, 'sitemap': None, 'headers': []}})  # its sitemap names the domain of production
        self.of, self.key_name, self.branch = site, key, branch  # any name GitHub accepts: it is only shown
        self.pull_request, self.access = pull_request, access
        self.shared = self.marks = site.shared
        self.folder, self.network, self.cache = self.state, site.shared.network, site.shared.cache
        self.runtime_env, self.build_env = site.shared.env_files
        self.env_files = (*site.shared.env_files, *site.env_files)  # those of production too, only to hide them if they ever come out
        self.images_here = {one.images for one in config.sites.values()}  # names of images it must never read


class Config:
    def __init__(self, data, file=FILE):
        self.file = pathlib.Path(file)
        self.folder = self.file.parent
        self.data = data
        c = merge(DEFAULTS, data, '')
        self.server_name = c['server']['name']
        paths = {k: pathlib.Path(v) for k, v in c['paths'].items()}
        self.sites_folder, self.state_folder = paths['sites'], paths['state']
        self.deploys_folder, self.routes_folder = paths['deploys'], paths['routes']
        self.own_folders = [self.folder, *paths.values()]
        self.proxy_container, self.proxy_address = c['proxy']['container'], c['proxy']['address']
        self.keep, self.keep_failed_logs = c['releases']['keep'], c['releases']['keepFailedLogs']
        self.build_cache = c['releases']['buildCache']
        self.previews_domain = c['previews']['domain']
        if self.previews_domain and not DOMAIN.fullmatch(self.previews_domain):
            raise UserError(f'previews.domain: {self.previews_domain!r} is not a domain (small letters, no https://, no "*")')
        self.signers, app = c['github']['signers'], c['github']['app']
        if app and not github.ID.fullmatch(app):
            raise UserError(f'github.app: {app!r} is not the id of an app')
        self.app = github.App(app, self.folder / github.KEY) if app else None
        self.requests_folder, self.requests_file = paths['requests'], self.state_folder / 'requests.json'
        self.requests_allow = [kind for kind in REQUESTS if kind in c['requests']['allow']]
        for kind in c['requests']['allow']:
            if kind not in REQUESTS:
                raise UserError(f'requests.allow: {kind!r} is not one of {", ".join(REQUESTS)}')
        self.proxy_networks = c['proxy']['networks']
        for name in self.proxy_networks:
            if not DOCKER['network'].fullmatch(name):
                raise UserError(f'proxy.networks: {name!r} is not the name of a network')
        if c['proxy']['mode'] not in ('tunnel', 'direct', 'existing'):
            raise UserError('proxy.mode must be tunnel, direct or existing')
        for port in c['firewall']['hostPorts']:
            if not (port.isascii() and port.isdigit() and 0 < int(port) < 65536):
                raise UserError(f'firewall.hostPorts: {port!r} is not a port')
        self.backups, self.backups_folder = c['backups'], paths['backups']
        self.backup_key, self.after_backup, self.backup_file = self.folder / 'backup-key.asc', self.folder / 'after-backup', self.state_folder / 'backup.json'
        if self.backups['keep'] < 1:
            raise UserError('backups.keep must be 1 or more')
        for path in [*self.backups['also'], *(w for w in self.backups['without'] if not DOCKER['volume'].fullmatch(w))]:
            parts = pathlib.PurePosixPath(path).parts
            if len(parts) < 2 or parts[0] != '/' or '..' in parts or parts[1] in NO_FILES:
                raise UserError(f'backups: {path!r} is not the path of a file or a folder to copy, like /srv/data')
        if self.keep < 2:
            raise UserError('releases.keep must be 2 or more: a rollback needs the release before')
        if self.keep_failed_logs < 0:
            raise UserError('releases.keepFailedLogs must be 0 or more')
        self.sites = {name: Site(self, name, s) for name, s in c['sites'].items()}
        owner = {}
        for site in self.sites.values():
            for domain in [site.domain, *site.aliases]:
                if owner.setdefault(domain, site) is not site:
                    raise UserError(f'{domain} belongs to both {owner[domain].name} and {site.name}')
            # One container, one project and one set of images per site, or one would replace or clean up the other's.
            for what in (f'container {site.container}', f'container {site.trial}', f'project {site.project}', f'project {site.trial}', f'image {site.images}'):
                if owner.setdefault(what, site) is not site:
                    raise UserError(f'the {what} belongs to both {owner[what].name} and {site.name}')
            for letter in 'ab':
                for what in (f'project {site.group(letter)}', *(f'container {name}' for name in site.group_names(letter))):
                    if owner.setdefault(what, site) is not site:
                        raise UserError(f'the {what} belongs to both {owner[what].name} and {site.name}')
            if site.state == self.deploys_folder:  # `sites remove` would take the logs of every site away
                raise UserError(f'{site.name} is a folder of the engine: give the site another name')
            if site.container == self.proxy_container:
                raise UserError(f'{site.name}: {site.container} is the proxy')
        self._check_previews({name: found for name, found in owner.items() if ' ' not in name})

    def _check_previews(self, domains):
        """Every address a preview could ever have must be free. `domains`: {domain: site} of those that are taken."""
        on = [site for site in self.sites.values() if site.has_previews]
        for site in on:
            where = f'sites.{site.name}.previews'
            if not self.previews_domain:
                raise UserError(f'{where}: name the domain they answer under, in previews.domain')
            if not 1 <= site.previews['most'] <= MOST_PREVIEWS:
                raise UserError(f'{where}.most must be from 1 to {MOST_PREVIEWS}')
            for branch in site.previews['branches']:
                key = key_of(branch)
                if not BRANCH.fullmatch(branch) or not KEY.fullmatch(key) or OF_PULL_REQUEST.fullmatch(key):
                    raise UserError(f'{where}.branches: {branch!r} cannot have a preview: its name does not make an address')
                if branch == site.branch:
                    raise UserError(f'{where}.branches: {branch} is the branch of production')
                domain = site.preview_domain(key)
                if not DOMAIN.fullmatch(domain):
                    raise UserError(f'{where}.branches: {domain} is too long for an address')
                if domain in domains:
                    raise UserError(f'{domain}, the preview of {branch} of {site.name}, is already used by {domains[domain].name}')
                domains[domain] = site
        for site in on if self.previews_domain else []:
            future = re.compile(rf'pr-[0-9]+-{site.name}\.{re.escape(self.previews_domain)}')
            for domain in domains if site.previews['pullRequests'] else []:
                if future.fullmatch(domain):
                    raise UserError(f'{domain}, used by {domains[domain].name}, could be the preview of a pull request of {site.name}')

    def site(self, name):
        if name not in self.sites:
            raise UserError(f'no site named {name}. Sites: {", ".join(self.sites) or "none yet (sites new)"}')
        return self.sites[name]


def load(file=None):
    file = pathlib.Path(file or os.environ.get('SITES_CONFIG') or FILE)
    try:
        return Config(json.loads(file.read_text()), file)
    except FileNotFoundError:
        raise UserError(f'{file} does not exist: run engine/install.sh first') from None
    except json.JSONDecodeError as e:
        raise UserError(f'{file} is not valid JSON: {e}') from None
