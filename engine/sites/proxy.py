"""What the proxy (Traefik) needs to know about a site: its route files, written from the config.

The routes folder may also hold files of someone else, on a server that ran sites before this engine. Those are only
replaced when the person asked for it (`sites start --take-over`), and a copy stays next to them.
"""
import json
import os
import pathlib
import re
import stat
from urllib.parse import quote

from .errors import UserError
from .store import alone, write_text

TEMPLATES = pathlib.Path(__file__).resolve().parent.parent / 'templates'
OURS = '# Written by `sites connect`'  # first line of both route templates
DASHBOARD = '_dashboard.yml'           # written by install-dashboard. No site has a name that starts with "_"
ASIDE = '.before-sites'                # Traefik only reads .yml, .yaml and .toml
SERVER = re.compile(r'url: "http://([\w.-]+):\d+"')
HOST = re.compile(r'\b(Host(?:SNI|Regexp)?)\(([^)]*)\)')


def redirects(site):
    """One router for each other domain. Traefik asks for one certificate for all the names of a rule, and a name that does not lead here yet
    would leave the others without any."""
    middlewares = ', '.join([*site.middlewares, f'{site.name}_aliases'])
    return '\n'.join(f'    {site.name}_aliases{f"_{n}" if n > 1 else ""}:\n      rule: "Host(`{domain}`)"\n      middlewares: [{middlewares}]\n      service: noop@internal'
                     for n, domain in enumerate(site.aliases, 1))


# Which containers are in service. The route file says it, and nothing else does: it changes in one move, at the moment
# visitors change, so a power cut never leaves two answers.

def read(site):
    """The route of the site as this engine wrote it, or an empty text."""
    try:
        text = site.route.read_text(encoding='utf8', errors='replace')
    except FileNotFoundError:
        return ''
    return text if text.startswith(OURS) else ''


def serving(site):
    """Names of the containers visitors are sent to: those of a group, or the one container a site has by default."""
    return [name for name in SERVER.findall(read(site)) if site.letter(name)] or [site.container]


def letter(site):
    """The group in service, "a" or "b". Empty for the one container a site has by default."""
    return site.letter(serving(site)[0])


def mark(site, letter):
    """The address that answers 418 once the proxy sends visitors to this group."""
    return f'/.sites/{site.group(letter)}'


def health(site):
    """How the proxy sees that a copy is dead. Only fields that Traefik has had since version 2: one it does not know makes it
    refuse the whole folder. Host and protocol are those of a visitor, or an app that forces https would only redirect."""
    page = quote((site.check['pages'] or ['/'])[0], safe="/%:@!$&'()*+,;=~?")
    return (f'healthCheck: {{ path: {json.dumps(page)}, interval: 10s, timeout: 9s, followRedirects: false, '
            f'hostname: "{site.domain}", headers: {{ X-Forwarded-Proto: https }} }}')


def routes(site, containers=None):
    """{file name: content}: the site, and the redirect of its other domains if it has some."""
    containers = containers or [site.container]
    group = site.letter(containers[0])
    # A site name has no "_": the aliases of a site can never take the file or the names of another site. A preview has two, and no alias.
    names = {'route-copies.yml' if group else 'route-preview.yml' if site.access else 'route.yml': f'{site.name}.yml', **({'route-aliases.yml': f'{site.name}_aliases.yml'} if site.aliases else {})}
    values = dict(name=site.name, container=site.container, port=str(site.port), domain=site.domain, aliases=redirects(site),
                  access=site.access and site.access.line, middlewares=', '.join(site.middlewares))
    if group:
        # A copy alone has no health check: without another to go to, a request does better to wait for it (`wait`).
        values |= dict(servers=', '.join(f'{{ url: "http://{c}:{site.port}" }}' for c in containers), mark=mark(site, group),
                       health=health(site) if len(containers) > 1 else '')
    out = {}
    for template, name in names.items():
        text = (TEMPLATES / template).read_text(encoding='utf8')
        for key, value in values.items():
            text = text.replace('{{' + key + '}}', value or '')
        out[name] = text
    return out


# The files of someone else.

def others(folder):
    """{file: content without its comments} of every route file this engine did not write."""
    out = {}
    for f in sorted(folder.rglob('*')):
        if f.suffix.lower() in ('.yml', '.yaml', '.toml') and f.is_file():
            text = f.read_text(encoding='utf8', errors='replace')
            if not text.startswith(OURS):
                out[f] = '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('#'))
    return out


def domains(text):
    """Domains a route file answers for. A pattern (HostRegexp) counts as one nobody can compare."""
    out = set()
    for kind, inside in HOST.findall(text):
        found = re.findall(r'[`"\']([^`"\']+)[`"\']', inside)
        out |= {f'{kind} {d}' if kind == 'HostRegexp' else d.lower() for d in found}
    return out


def defines(text, middleware):
    name = re.escape(middleware)
    return re.search(rf'^\s*["\']?{name}["\']?\s*:|middlewares\.["\']?{name}\b', text, re.M) is not None


def not_the_dashboard(config, names):
    """A site never takes the place of the dashboard, not even with --take-over."""
    route = config.routes_folder / DASHBOARD
    both = domains(route.read_text(encoding='utf8')) & set(names) if route.is_file() else ()
    if both:
        raise UserError(f'the dashboard answers at {", ".join(sorted(both))} ({route}): give the site another domain')


def check(config, site, take_over=False):
    """Everything that would make the routes of this site wrong, said before anything is built. Returns the files to take
    over: they answer for a domain of this site, or have the name of one of its files."""
    folder = config.routes_folder
    if not folder.is_dir():
        raise UserError(f'{folder} does not exist: set paths.routes in {config.file} to the folder your Traefik reads its routes from')
    found, mine = others(folder), {site.domain, *site.aliases}
    not_the_dashboard(config, mine)
    everything = '\n'.join(found.values())
    for name in site.middlewares:
        if name.endswith('@file') and not defines(everything, name[:-5]):
            raise UserError(f'no file of {folder} defines the middleware {name}: copy engine/proxy/tunnel/_shared.yml there, '
                            f'or name your own in sites.{site.name}.middlewares of {config.file}')
    names = {folder / name for name in routes(site)}
    conflicts = [f for f, text in found.items() if f in names or domains(text) & mine]
    for f in conflicts:
        if not take_over:
            raise UserError(f'{f} already sends visitors of {", ".join(sorted(domains(found[f]) & mine)) or "another site"} somewhere else, and '
                            f'this engine did not write it. To replace it once the new version works: sites start {site.name} --take-over')
        more = domains(found[f]) - mine
        if more:
            raise UserError(f'{f} also answers for {", ".join(sorted(more))}: move what belongs to {site.name} to a file of its own first')
        aside = f.with_name(f.name + ASIDE)
        if aside.exists() and aside.read_bytes() != f.read_bytes():
            raise UserError(f'{aside} is there from another time: move it away first')
    return conflicts


# Ours.

def ours(f):
    return f.is_file() and f.read_text(encoding='utf8', errors='replace').startswith(OURS)


def put(config, site, take_over=False, containers=None):
    """Writes the routes. Returns None if they were already right, else a function that puts everything back as it was.
    Visitors go to `containers`, or stay with those they have.

    The new files come before the old ones leave: the domain is never without a route."""
    lock = config.state_folder / 'routes.lock'  # not in the folder of the routes: Traefik looks at everything there
    with alone(lock):
        restore = _put(config, site, take_over, containers or serving(site))
    if not restore:
        return None

    def back():
        with alone(lock):
            restore()
    return back


def remove(config, place):
    """The addresses of a site or of a preview that leaves."""
    with alone(config.state_folder / 'routes.lock'):
        for route in (place.route, place.route.with_name(f'{place.name}_aliases.yml')):
            if ours(route):
                route.unlink()


def put_back(config, site, text):
    """The route as read() gave it before a switch, to the letter: the config may have changed since."""
    with alone(config.state_folder / 'routes.lock'):
        if text and text != read(site):
            write_text(site.route, text, 0o644)
        elif not text and read(site):
            site.route.unlink()


def _put(config, site, take_over, containers):
    folder, wanted = config.routes_folder, {config.routes_folder / name: text for name, text in routes(site, containers).items()}
    taken = check(config, site, take_over)
    # The aliases left the config: their file goes, unless someone else wrote a file of that name.
    aliases = folder / f'{site.name}_aliases.yml'
    gone = [f for f in [*([aliases] if ours(aliases) else []), *taken] if f not in wanted and f.exists()]
    before = {f: (f.read_text(encoding='utf8'), stat.S_IMODE(f.stat().st_mode)) if f.exists() else None for f in [*wanted, *gone]}
    if not gone and all(before[f] and before[f][0] == text for f, text in wanted.items()):
        return None
    copies = {f: f.with_name(f.name + ASIDE) for f in taken}

    def restore():
        for f, old in before.items():
            if old:
                write_text(f, *old)
        for f in [*(f for f, old in before.items() if not old), *copies.values()]:
            f.unlink(missing_ok=True)

    try:
        for f, copy in copies.items():
            write_text(copy, *before[f])
        for f, text in wanted.items():
            write_text(f, text, 0o644)
        for f in gone:
            os.unlink(f)
    except BaseException:
        restore()
        raise
    return restore
