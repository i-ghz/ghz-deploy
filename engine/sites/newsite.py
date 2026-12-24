"""A new site: what its repo is, its folder made from a template, its place in the config and, without the GitHub App, its deploy key.

prepare() does all of it for `sites new`. detect() only recognises the repo, from the names and the content of a few files.
A template is a folder in engine/templates/ with a site.json (the settings it needs) and the files to copy. In the files,
{{folder}}, {{service}}, {{container}}, {{network}} and {{port}} are replaced. Nothing that exists is ever overwritten, so `sites new` can be run again.
"""
import json
import pathlib
import re
from typing import NamedTuple, Optional

from . import envfiles
from .config import DOMAIN, REPO, Config, load
from .errors import UserError
from .shell import CommandFailed, run
from .source import Repo
from .store import lock, read_json, write_json, write_text

TEMPLATES = pathlib.Path(__file__).resolve().parent.parent / 'templates'
SHORT = re.compile(r'[A-Za-z0-9][\w-]*/[\w.-]+', re.A)  # a repo as people say it: me/shop
ENV = {
    'runtime.env': '# Read when the app starts. NAME=value, one per line. A value with a $ goes between single quotes.\n',
    'build.env': '# Read while the app is built. What the browser receives (NEXT_PUBLIC_...) goes here. Never a secret in those.\n',
}


# What a repo is.

class Found(NamedTuple):
    template: Optional[str]  # None: nothing here that this engine can start by itself
    settings: dict           # what to change in the settings of the template: port, check, subdir
    why: list                # sentences for the person: what was seen, then what to correct in the repo


# A package.json that depends on one of these. The first one wins: a site made with Astro also depends on Vite.
SERVERS = {'nuxt': 'Nuxt', '@astrojs/node': 'Astro with its Node server', '@sveltejs/adapter-node': 'SvelteKit with its Node server', '@nestjs/core': 'NestJS',
           '@react-router/serve': 'React Router with its server', '@remix-run/serve': 'Remix'}
BUILDS = {'astro': 'Astro', '@sveltejs/adapter-static': 'SvelteKit, built into files', '@docusaurus/core': 'Docusaurus', 'vitepress': 'VitePress', 'gatsby': 'Gatsby',
          '@11ty/eleventy': 'Eleventy', '@angular/core': 'Angular', 'react-scripts': 'Create React App', '@vue/cli-service': 'Vue CLI', 'parcel': 'Parcel', 'vite': 'Vite'}
ELSEWHERE = {'@astrojs/': '@astrojs/node', '@sveltejs/adapter-': '@sveltejs/adapter-node'}  # adapters made for another host, and the one to take here
NODE = re.compile(r'(?:^|[\s;&/])(?:node|tsx|ts-node)\s')  # a start script that runs a server
PREVIEW = re.compile(r'\b(?:serve|http-server|live-server|webpack(?:-dev-server)?|browser-sync|vite|dev)\b')  # one that only shows files on a computer
LOCKS = ('package-lock.json', 'pnpm-lock.yaml', 'yarn.lock')
NO_LOCK = 'there is no lock file, and the build will refuse to go on: run npm install, then commit package-lock.json'
SITEMAP = re.compile(r'(?:src/)?app/(?:\([^/]+\)/)*sitemap(?:\.xml/route)?\.(?:xml|[jt]sx?)|(?:src/)?pages/sitemap\.xml\.[jt]sx?|(?:(?:public|static|src)/)?sitemap\.xml')
OTHERS = {'requirements.txt': 'Python', 'pyproject.toml': 'Python', 'go.mod': 'Go', 'Gemfile': 'Ruby', 'composer.json': 'PHP', 'Cargo.toml': 'Rust', 'pom.xml': 'Java', 'hugo.toml': 'Hugo', '_config.yml': 'Jekyll'}
FOLDER = re.compile(r'[A-Za-z0-9][\w.-]*', re.A)


def detect(files):
    """What a repo is, from {path: content}. The names of all its files are welcome, only the content of those of READ matters: the others
    may be empty. Looks at the root, then in the folders of the root. Touches nothing, and never fails on what a repo holds."""
    folders = {}
    for path, content in files.items():
        folder, _, rest = path.partition('/')
        if rest and FOLDER.fullmatch(folder) and folder != 'node_modules':
            folders.setdefault(folder, {})[rest] = content
    here = at_root(files)
    if here.template or language(files):
        return here
    inside = {folder: found for folder, found in ((f, at_root(folders[f])) for f in sorted(folders)) if found.template}
    if len(inside) == 1:
        (folder, found), = inside.items()
        return Found(found.template, {**found.settings, 'subdir': folder}, [f'in the folder {folder}, {found.why[0]}', *found.why[1:]])
    if inside:
        return Found(None, {}, [f'several folders hold an app ({", ".join(inside)}). Name the one to put online: --subdir {next(iter(inside))}'])
    return here


def at_root(files):
    package, docker = read_package(files.get('package.json')), files.get('Dockerfile')
    tools = {**package['devDependencies'], **package['dependencies']}
    also = ['it also has a Dockerfile. To use that one: --template dockerfile'] if docker is not None else []
    if 'next' in tools and not exported(files):
        return node_app(files, tools, 'nextjs', 'Next.js (package.json depends on next)', also)
    if docker is not None:  # the person says how the app runs: better than any guess
        port = re.findall(r'^[ \t]*EXPOSE[ \t]+(\d{1,5})\b', docker, re.M | re.I)
        port = int(port[-1]) if port and 0 < int(port[-1]) < 65536 else None
        why = f'a Dockerfile, for an app that listens on port {port} (EXPOSE)' if port else 'a Dockerfile. It does not say its port (EXPOSE): 8080 is assumed, --port names another'
        return Found('dockerfile', {**({'port': port} if port else {}), 'check': pages(files, tools)}, [why])
    if 'next' in tools:
        return node_app(files, tools, 'static', "Next.js, built into files (output: 'export')")
    return javascript(files, package, tools) if 'package.json' in files else plain(files)


def javascript(files, package, tools):
    scripts, start = package['scripts'], package['scripts'].get('start:prod') or package['scripts'].get('start', '')
    server = next((name for tool, name in SERVERS.items() if tool in tools), None)
    build = next((name for tool, name in BUILDS.items() if tool in tools), None)
    if server == 'Nuxt' and 'nuxt generate' in scripts.get('build', ''):
        return node_app(files, tools, 'static', 'Nuxt, built into files (nuxt generate)')
    if server:
        started = start or 'Nuxt' in server or 'Astro' in server  # the template knows where these two put their server
        return node_app(files, tools, 'node', server, [] if started else ['package.json has no "start" script: add one that starts the server, for instance "node build"'])
    for prefix, wanted in ELSEWHERE.items():
        if any(tool.startswith(prefix) and tool.removeprefix(prefix) in ('auto', 'vercel', 'netlify', 'cloudflare') for tool in tools):
            return node_app(files, tools, 'node', f'{"Astro" if "astro" in prefix else "SvelteKit"}, with an adapter made for another host',
                            [f'in the repo, replace that adapter by {wanted} before the first start'])
    if NODE.search(start) or start and not build and not PREVIEW.search(start):
        return node_app(files, tools, 'node', 'a Node server: package.json has a start script')
    if build or scripts.get('build') and not monorepo(files, package):
        return node_app(files, tools, 'static', f'{build}: its build makes files, which are then served' if build else 'package.json has a build script and starts no server: it makes files, which are then served',
                        [] if scripts.get('build') else ['package.json has no "build" script: add one'])
    if 'server.js' in files and not start:  # what `npm start` runs by itself
        return node_app(files, tools, 'node', 'a Node server: server.js')
    if monorepo(files, package):
        return Found(None, {}, ['several packages in one repo, installed together from its root: write a Dockerfile there that builds the one to put online'])
    return plain(files)


def inside_a_workspace(found, files):
    """An app of a repo that installs all its packages together, from its root: a build that only sees the folder of the app cannot find them, and
    a lock file made there would not help."""
    if NO_LOCK not in found.why or not monorepo(files, read_package(files.get('package.json'))):
        return found
    return found._replace(why=[why for why in found.why if why != NO_LOCK] + [
        'the packages of this repo are installed together from its root, and this build only sees the folder of the app: write a Dockerfile at the root that builds it, '
        'then add the site again without --subdir'])


def node_app(files, tools, template, what, more=()):
    """Everything npm installs needs a lock file: said now, not by a build that fails."""
    missing = [] if any(lock in files for lock in LOCKS) else [NO_LOCK]
    return Found(template, {'check': pages(files, tools)}, [what, *more, *missing])


def plain(files):
    other = language(files)
    if 'index.html' in files and not other:
        return Found('html', {'check': pages(files, {})}, ['an index.html and nothing to build: the files of the repo are served as they are, all of them'])
    return Found(None, {}, [f'{f"a {other} app, and this engine has no template for it" if other else "no Dockerfile, no index.html, and no package.json with a build or a start script"}. '
                            'Add a Dockerfile at the root of the repo'])


def language(files):
    return next((name for f, name in OTHERS.items() if f in files), None)


def pages(files, tools):
    """What to check on each version: the home page, and the sitemap when there is one."""
    if '@astrojs/sitemap' in tools:
        return {'pages': ['/'], 'sitemap': '/sitemap-index.xml'}
    return {'pages': ['/'], 'sitemap': '/sitemap.xml' if 'next-sitemap' in tools or any(SITEMAP.fullmatch(f) for f in files) else None}


def monorepo(files, package):
    return bool(package['workspaces']) or any(f in files for f in ('pnpm-workspace.yaml', 'turbo.json', 'nx.json', 'lerna.json'))


def exported(files):
    """next.config says that the build makes files, with no server."""
    text = ' '.join(content for path, content in files.items() if re.fullmatch(r'next\.config\.\w+', path))
    return re.search(r'\boutput\s*:\s*[\'"`]export[\'"`]', re.sub(r'/\*.*?(?:\*/|\Z)|(?m:^[ \t]*//[^\n]*$)', '', text, flags=re.S)) is not None


def read_package(text):
    """package.json with the fields used here, each of the right type whatever the repo wrote."""
    try:
        given = json.loads(text or '')
    except (ValueError, RecursionError):
        given = {}
    given = given if isinstance(given, dict) else {}
    fields = {k: given.get(k) if isinstance(given.get(k), dict) else {} for k in ('dependencies', 'devDependencies', 'scripts')}
    fields['scripts'] = {k: v for k, v in fields['scripts'].items() if isinstance(v, str)}
    return {**fields, 'workspaces': given.get('workspaces')}


# Reading it on GitHub.

READ = re.compile(r'(?:[^/]+/)?(?:package\.json|Dockerfile|next\.config\.\w+|\.env\.example)')
LARGEST = 500_000  # bytes. A larger one is not written by a person
MOST = 200  # files. A repo of 35 KB may hold one large file under thousands of names


def look(config, site):
    """{path: content} for detect(): every name of the last commit of the branch, and the content of the files of READ. CommandFailed when this
    server may not read the repo. What is fetched stays: it is the clone that the first start needs."""
    out, repo, read = {}, Repo.of(config, site), 0
    with lock(site):
        head = repo.fetch()
        for line in filter(None, repo.git('ls-tree', '-r', '-l', '-z', head).split('\0')):
            (mode, _, blob, size), path = line.split('\t', 1)[0].split(), line.split('\t', 1)[1]
            wanted = READ.fullmatch(path) or READ.fullmatch(path.removeprefix(f'{site.subdir}/'))
            readable = wanted and mode.startswith('100') and int(size) <= LARGEST and read < MOST  # a link is not followed
            read += bool(readable)
            out[path] = repo.git('cat-file', 'blob', blob) if readable else ''
    return out


def main_branch(repo):
    """The branch GitHub shows first."""
    said = run(['git', 'ls-remote', '--symref', repo.url, 'HEAD'], env={**repo.env, **repo.login()}, timeout=60)
    found = re.match(r'ref: refs/heads/(\S+)\tHEAD', said)
    return found[1] if found else 'main'


def address(config, name, repo):
    """me/shop as git wants it: with the app, or when the repo is public, over https. Else with a deploy key."""
    if not SHORT.fullmatch(repo):
        return repo
    known = config.sites.get(name)
    if known and known.repo_name.lower() == repo.lower():
        return known.repo
    https = f'https://github.com/{repo}.git'
    if config.app:
        return https
    try:
        main_branch(Repo('/', https, 'main'))
        return https
    except CommandFailed as e:
        if 'unable to access' in e.output or 'no answer after' in e.output:  # says nothing about the repo, and the address is kept for good
            raise UserError(f'GitHub does not answer: {" ".join(e.output.split())[:200]}. Nothing was changed, try again') from None
        return f'git@github.com:{repo}.git'


def variables(files, subdir='.'):
    """The names in the .env.example of the repo. Its values are examples: they are not kept."""
    text = files.get('.env.example' if subdir == '.' else f'{subdir}/.env.example') or files.get('.env.example') or ''
    return list(dict.fromkeys(name for name, _ in envfiles.entries(text) if name))


# Its folder and its place in the config.

def templates():
    return sorted(f.parent.name for f in TEMPLATES.glob('*/site.json'))


def settings(template, repo, branch, domains, port=None, more=None):
    """The site's entry in config.json. `more` is what detect() found, on top of the template."""
    if template not in templates():
        raise UserError(f'no template named {template}. Templates: {", ".join(templates())}')
    given = {'repo': repo, 'branch': branch, 'domain': domains[0]}
    if domains[1:]:
        given['aliases'] = list(domains[1:])
    out = {**given, **json.loads((TEMPLATES / template / 'site.json').read_text()), **(more or {})}
    if port:
        out['port'] = port
    return out


BUILT = re.compile(r'(?:NEXT_PUBLIC|VITE|PUBLIC|REACT_APP|VUE_APP|GATSBY)_')  # variables that a tool writes in the pages while it builds them


def env_files(template, names):
    """The two env files of a new site. A variable that waits for its value is a line like "# NAME=" (envfiles.waiting)."""
    out = dict(ENV)
    for name in names:
        out['build.env' if template in ('static', 'html') or BUILT.match(name) else 'runtime.env'] += f'# {name}=\n'
    return out


def files(site, template, names=()):
    """{file name: content} of the site's folder."""
    values = dict(folder=str(site.folder), service=site.service, container=site.container, network=site.network, port=str(site.port))
    out = {}
    for f in sorted((TEMPLATES / template).iterdir()):
        if f.name != 'site.json':
            out[f.name] = f.read_text(encoding='utf8')
            for key, value in values.items():
                out[f.name] = out[f.name].replace('{{' + key + '}}', value)
    return {**out, **env_files(template, names)}


def write_files(site, template, names=()):
    """Writes what is missing. Returns the names of the files it wrote."""
    site.folder.mkdir(mode=0o755, parents=True, exist_ok=True)
    written = []
    for name, content in files(site, template, names).items():
        if not (site.folder / name).exists():
            write_text(site.folder / name, content, 0o600 if name in ENV else 0o644)
            written.append(name)
    return written


def add(config, name, template, repo, branch, domains, port=None, more=None, names=()):
    """Prepares a site without starting it. Returns (new config, site, files written)."""
    config = load(config.file)  # as it is now: reading the repo took a while, and what a person saved meanwhile must stay
    data, first = dict(config.data), None
    known = data.get('sites', {})
    if name not in known:
        data['sites'] = {**known, name: settings(template, repo, branch, domains, port, more)}
    elif known[name].get('repo') != repo:
        raise UserError(f'{name} exists with another repo. Edit {config.file} to change it')
    else:
        first = replaceable(config.site(name), template)
        if first:
            data['sites'] = {**known, name: exchanged(known[name], settings(first, repo, branch, domains), settings(template, repo, branch, domains, port, more))}
    if data != config.data:
        old, config = config, Config(data, config.file)  # refuses a bad name, domain or repo before anything is written
        if first:
            for file in set(files(old.site(name), first)) - set(ENV):
                (config.site(name).folder / file).unlink()
        write_json(config.file, data, 0o600)
    site = config.site(name)
    return config, site, write_files(site, template, names)


def prepared_with(site):
    """The template of the files in the site's folder, when nobody changed them. Else None."""
    def same(name, content):
        return name in ENV or (site.folder / name).is_file() and (site.folder / name).read_text(encoding='utf8', errors='replace') == content
    return next((t for t in templates() if all(same(*f) for f in files(site, t).items())), None)


def started(site):
    return bool(read_json(site.state / 'state.json', {}).get('trusted'))


def replaceable(site, template):
    """The template this site was prepared with, when it can still make room for this one: the site was never started, and nobody
    changed its files. It happens when the repo could not be read the first time. Else None."""
    first = None if started(site) else prepared_with(site)
    return first if first != template else None


def exchanged(given, first, wanted):
    """The settings of the new template, and what a person changed in those of the first one."""
    return {**wanted, **{k: v for k, v in given.items() if first.get(k) != v}}


class Prepared(NamedTuple):
    config: Config
    site: object
    written: list           # names of the files
    key: Optional[str]      # the deploy key to add on GitHub, if the site has one
    template: str
    found: Optional[Found]  # None: the repo could not be read, and `unread` says why
    unread: Optional[str]
    names: list             # of the variables in .env.example


SETTINGS = 'settings-before.json'  # what the config said of a site that was removed, next to its data (removal.py)


def taken(config, name, repo, branch, domains):
    """Refuses a name that is there for something else. The site there would stay as it is, and the person would believe it changed. What an older site
    left would be taken for the new one: its history, its container, and the commit that lets the poll deploy."""
    site = config.sites.get(name)
    if not site:
        if read_json(config.state_folder / name / 'state.json', {}).get('trusted'):
            raise UserError(f'an older site named {name} left its history in {config.state_folder / name}. Nothing was changed. Take another name, or remove that folder if nothing of that site runs any more')
        before, found = (REPO.fullmatch(r) for r in (read_json(config.sites_folder / name / SETTINGS, {}).get('repo') or '', repo))
        if before and found and before[1].lower() != found[1].lower():  # its variables and its data are not for another one
            raise UserError(f'{config.sites_folder / name} holds the data of an older site, {before[1]}. Nothing was changed. Move that folder away, or take another name')
        return
    found, other = REPO.fullmatch(repo), {}
    if found and found[1].lower() != site.repo_name.lower():
        other['repo'] = repo
    if branch and branch != site.branch:
        other['branch'] = branch
    if set(domains) - {site.domain, *site.aliases}:
        other['domain'] = domains[0]
    if other:
        change = ', '.join(f'{json.dumps(k)}: {json.dumps(v)}' for k, v in other.items())
        raise UserError(f'{name} is already here: {site.repo_name}, branch {site.branch}, on {site.domain}. Nothing was changed. For another site, take another name'
                        + ('' if started(site) else f'. To correct this one, write {change} under "{name}" in {config.file}, then type the same command again'))


def prepare(config, name, repo, branch, domains, template=None, port=None, subdir=None):
    """`sites new`: recognises the repo, then writes the folder and the config of the site. Starts nothing. An empty branch is the one GitHub
    shows first. A repo that cannot be read yet is taken for Next.js, and the same command corrects it later."""
    if template and template not in templates():
        raise UserError(f'no template named {template}. Templates: {", ".join(templates())}')
    repo, subdir = address(config, name, repo), str(pathlib.PurePosixPath(subdir)) if subdir else None
    taken(config, name, repo, branch, domains)

    def planned(branch):  # refuses a bad name, domain or repo before anything is asked or written
        entry = {'repo': repo, 'branch': branch, 'domain': domains[0], 'aliases': list(domains[1:]), **({'subdir': subdir} if subdir else {})}
        return Config({**config.data, 'sites': {name: entry, **config.data.get('sites', {})}}, config.file).site(name)
    site = planned(branch or 'main')
    had_key, key = site.key.exists(), deploy_key(site)
    files, found, unread = {}, None, None
    try:
        if key and not had_key:
            raise CommandFailed(['git'], 'its deploy key was just made')
        if not branch:
            site = planned(main_branch(Repo.of(config, site)))
        files = look(config, site)
        found = detect(files) if site.subdir == '.' else inside_a_workspace(detect({p[len(site.subdir) + 1:]: c for p, c in files.items() if p.startswith(f'{site.subdir}/')}), files)
    except CommandFailed as e:
        if "couldn't find remote ref" in e.output:
            raise UserError(f'{site.repo_name} has no branch {site.branch}{f" (sites.{name}.branch in {config.file})" if name in config.sites else ""}') from None
        unread = ' '.join(e.output.split())[:200]
    if found and not found.template and not template:
        raise UserError(f'{site.repo_name}: {found.why[0]}. The site was not added. To choose by yourself: --template {"|".join(templates())}')
    chosen = template or (found.template if found else 'nextjs')
    more = {**(found.settings if found and found.template == chosen else {}), **({'subdir': subdir} if subdir else {})}
    names = [] if chosen == 'html' else variables(files, more.get('subdir', site.subdir))
    config, site, written = add(config, name, chosen, site.repo, site.branch, domains, port, more, names)
    return Prepared(config, site, written, key, chosen, found, unread, names)


def deploy_key(site):
    """The public half of a key that can only read this repo, made on this server. None for an https address: the GitHub App reads it, or it is public."""
    if not site.repo.startswith('git@'):
        return None
    site.key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not site.key.exists():
        run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', f'sites {site.name}', '-f', str(site.key)])
    return site.key.with_name(site.key.name + '.pub').read_text().strip()
