"""What a person asks for on the dashboard: a new site, a redeploy, a rollback, the log of an app.

The dashboard cannot run anything. It leaves one file per request in a folder of its own, and root reads that folder here. Whoever
takes over the dashboard writes there what they want, when they want. So nothing in it is trusted:

    take()      reads the files, a few at a time, never through a link, and removes each one before anything is done
    wrong()     is it a request, as docs/deploys.md describes it? Looks at the content only
    refusal()   may it be done now? Looks at the config, at the sites and at what already runs
    act()       does it like the command of the same name, in a process of its own (system/sites-requests@.service)

What takes time never keeps the next request waiting, nor the poll. Nothing waits in line either: a request for a site that is busy is
refused, and the person asks again. How each one ended is in requests.json, in the folder of the state, where only root writes.

The log of an app is apart (applogs.py): it changes nothing, and a page asks for it again and again. It is never in requests.json, where it
would push the others out, never one of the AT_ONCE, and never a reason to look at every site.
"""
import contextlib
import itertools
import json
import os
import re
import stat
import time

from . import applogs, config as settings, dashboard, envfiles, logs, newsite, proxy, releases
from .config import BRANCH, DOMAIN, KEY, NAME
from .errors import StepFailed, UserError
from .shell import CommandFailed, run
from .store import State, alone, busy, lock, read_json, write_json

FILE = re.compile(r'([0-9a-f]{32})\.json')
BY = re.compile(r'[A-Za-z0-9][\w.@-]{0,59}', re.A)
SIZE, FILES = 8 * 1024, 20  # of a file, and files in one pass
SEEN = 10_000               # names looked at in one pass: a folder someone fills never takes more time than that
PASSES, PAUSE = 5, 1
OLD, AHEAD = 10 * 60_000, 60_000
LOST = 60_000               # a request that says it runs, while nothing runs for its site
AT_ONCE = 3                 # requests at the same time. Builds share their memory: more of them would only fail
PREPARED = 10               # sites that wait for their first start. Each one is looked at every minute


# The folder.

def oldest(here):
    """The names of the first requests to read. A folder with the name of a request is left there, and never counts."""
    found = []
    with os.scandir(here) as entries:
        for entry in itertools.islice(entries, SEEN):
            with contextlib.suppress(OSError):  # it left meanwhile
                if FILE.fullmatch(entry.name) and not entry.is_dir(follow_symlinks=False):
                    found.append((entry.stat(follow_symlinks=False).st_mtime_ns, entry.name))
    return [name for _, name in sorted(found)[:FILES]]


def content(name, here):
    """The bytes of a small plain file, else None. What is opened may not be what was listed: every question is asked to the open
    file. O_NONBLOCK: a pipe would wait for someone to write in it. Two links to one file: the other one may be anywhere."""
    try:
        file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=here)
    except OSError:
        return None
    try:
        about = os.fstat(file)
        if not stat.S_ISREG(about.st_mode) or about.st_nlink != 1:
            return None
        raw = os.read(file, SIZE + 1)  # never more, whatever its size was a moment ago
        return raw if len(raw) <= SIZE else None
    except OSError:
        return None
    finally:
        os.close(file)


def take(folder):
    """{id: content} of the oldest requests, removed from the folder. One that cannot be removed is not returned: it would be done
    again at each pass."""
    try:
        here = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as e:
        raise UserError(f'{folder} cannot be read ({e.strerror}): run engine/install.sh again') from None
    try:
        if os.fstat(here).st_mode & 0o022:
            raise UserError(f'every user of this server may write in {folder}: run engine/install.sh again')
        out = {}
        for name in oldest(here):
            found = content(name, here)
            with contextlib.suppress(OSError):
                os.unlink(name, dir_fd=here)
                out[FILE.fullmatch(name)[1]] = found
        return out
    finally:
        os.close(here)


# The content. Everything here only takes values and returns values.

def parse(raw):
    """The object a file holds, or {}."""
    try:
        data = json.loads((raw or b'').decode('utf8'))
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def text(pattern):
    return lambda value: isinstance(value, str) and pattern.fullmatch(value) is not None


FIELDS = {
    'version': lambda value: type(value) is int and value == 1,
    'id': lambda value: isinstance(value, str),
    'at': lambda value: type(value) is int,
    'by': lambda value: value is None or text(BY)(value),
    'kind': lambda value: isinstance(value, str) and value in MORE,
    'project': text(NAME),
}
MORE = {
    'new': {'repo': text(newsite.SHORT), 'branch': text(BRANCH), 'domain': text(DOMAIN),
            'aliases': lambda value: isinstance(value, list) and all(map(text(DOMAIN), value))},
    'redeploy': {},
    'rollback': {'release': lambda value: text(releases.ID)(value) and value.isascii()},
    'logs': {'preview': lambda value: value is None or text(KEY)(value)},
}
SAY = {  # for the fields a person fills in
    'project': 'a name is made of small letters, digits and dashes inside (40 at most)',
    'repo': 'a repo is written me/shop',
    'branch': 'this is not the name of a branch',
    **dict.fromkeys(('domain', 'aliases'), 'a domain is in small letters, without https:// and without a path'),
}


def wrong(id, data, now):
    """Why this is not a request, or None. After this, every value is one that may be shown and used in a name."""
    if not FIELDS['kind'](data.get('kind')):
        return 'this is not a request that this server knows'
    fields = {**FIELDS, **MORE[data['kind']]}
    if set(data) != set(fields):
        return 'the request does not have the fields that this server expects: the dashboard and the engine must be of the same version'
    for name, right in fields.items():
        if not right(data[name]):
            return SAY.get(name, f'"{name}" of the request is not right')
    if data['id'] != id:
        return 'the request does not have the name of its file'
    if not now - OLD <= data['at'] <= now + AHEAD:
        return 'it was asked more than 10 minutes ago: ask again'
    return None


def line_of(id, data, now):
    """Its line in requests.json. Words that are not right are not repeated, not even to say that they are wrong."""
    return {'id': id, **{key: data.get(key) if FIELDS[key](data.get(key)) else None for key in ('kind', 'project', 'by')},
            'at': now, 'status': 'running', 'message': None, 'started': None, 'asked': {}}


# May it be done?

def refusal(config, data, lines, listed=()):
    """Why it is not done, or None. `lines` are the last requests, `listed` the repos the GitHub App reads."""
    kind, name = data['kind'], data['project']
    if kind not in config.requests_allow:
        return f'this server does not allow "{kind}" from the dashboard (requests.allow in its config)'
    running = [line['project'] for line in lines if line['status'] == 'running']
    if name in running:
        return f'something else was asked for {name} and is being done: ask again once it ends'
    no = refusal_of_new(config, data, listed) if kind == 'new' else refusal_of_old(config, name)
    if not no and len(running) >= AT_ONCE:
        return f'{len(running)} requests are already being done: ask again once one of them ends'
    return no


def refusal_of_old(config, name):
    if name not in config.sites:
        return f'there is no site named {name}'
    state = State(config.site(name))
    if not state.get('trusted'):
        return f'{name} was never started: sites start {name}'
    return f'{name} is already being deployed: ask again once it ends' if state.building() else None


def left_from_before(config, name):
    """What an older site of this name left. Its state can hold a trusted commit: the poll would start the new site by itself. Its folder
    can hold secrets, or a script. This also keeps the names of our own folders ("deploys") away from sites. A clone alone is harmless."""
    folder, state = config.sites_folder / name, config.state_folder / name
    if os.path.lexists(folder):
        return folder
    return state if os.path.lexists(state) and (not state.is_dir() or set(os.listdir(state)) - {'lock', 'repo.git'}) else None


def refusal_of_new(config, data, listed):
    """Config() refuses the rest, like a name that Docker would confuse with one it knows."""
    name = data['project']
    if name in config.sites:
        return f'there is already a site named {name}'
    left = left_from_before(config, name)
    if left:
        return f'{left} is there from another time: choose another name, or remove it'
    if not config.app:
        return 'this server has no GitHub App yet: see "Connect GitHub once" in engine/README.md'
    if not repo_name(data, listed):
        return f'the GitHub App of this server does not read {data["repo"]}. Once it does, this server knows within 10 minutes'
    sites = {domain: site.name for site in config.sites.values() for domain in (site.domain, *site.aliases)}
    routes = {domain for route in proxy.others(config.routes_folder).values() for domain in proxy.domains(route)}
    for domain in [data['domain'], *data['aliases']]:
        if domain in sites:
            return f'{domain} is already used by {sites[domain]}'
        if domain in routes:
            return f'{domain} is already used by a route of the proxy that this engine did not write'
    if sum(not State(site).get('trusted') for site in config.sites.values()) >= PREPARED:
        return f'{PREPARED} sites already wait for their first start: start or remove one first'
    return None


def repo_name(data, listed):
    """The repo as GitHub writes it, or None when the app does not read it."""
    return next((r['name'] for r in listed if r['name'].lower() == data['repo'].lower()), None)


# Doing it.

def guard(config):
    return alone(config.state_folder / 'requests.lock')


@contextlib.contextmanager
def ledger(config):
    """requests.json, newest first, for one process at a time. What is changed in the list is written at the end."""
    with guard(config):
        lines = read_json(config.requests_file, [])
        yield lines
        recent = dashboard.REQUESTS
        write_json(config.requests_file, lines[:recent] + [line for line in lines[recent:] if line['status'] == 'running'])


def now_ms():
    return int(time.time() * 1000)


def finish(line, status, message=None):
    line.update(status=status, message=message)
    print(f'{line["id"]}: {line["kind"] or "?"} {line["project"] or "?"}, asked by {line["by"] or "?"}: {status}{f": {message}" if message else ""}', flush=True)


def sentence(problem, site=None):
    """A problem in one line for the dashboard, without any value of the env files."""
    return logs.sentence(problem, envfiles.values(site) if site else ())


def watch(tools):
    """What systemd starts when the folder changes, and every minute. A request that arrives while this runs may not start it again:
    it looks until it finds nothing. It lasts one second at least, so writing in the folder without end does not start it without end."""
    for n in range(PASSES):
        if n:
            time.sleep(PAUSE)
        if not one_pass(tools) and n:
            break


def one_pass(tools):
    """Reads the folder once. Returns how many files it took."""
    use(tools, settings.load(tools.config.file))  # a request of the pass before may have added a site
    changed = settle(tools.config)
    found = {}
    if tools.config.requests_allow:
        with guard(tools.config):  # systemd and a person at the same time: a file is only taken by one of them
            found = take(tools.config.requests_folder)
    asked = {id: parse(raw) for id, raw in found.items()}
    reads = {id: data for id, data in asked.items() if data.get('kind') == 'logs'}
    for id, data in asked.items():
        if id not in reads:
            answer(tools.config, id, data)
    if reads:
        show_logs(tools.config, reads)
    applogs.tend(tools.config, launch)
    if changed or len(asked) > len(reads):
        tools.deployer.report()
    return len(found)


def show_logs(config, asked):
    """The requests for a log, all together: a thousand of them for one site are one. A refusal is said once in the journal, and the page
    sees that nothing comes."""
    now, names, refused = now_ms(), {}, []
    for id, data in asked.items():
        no = wrong(id, data, now) or ('nobody may be looking any more' if data['at'] < now - applogs.HOLD else None)
        if no:
            refused.append(no)
        else:
            names[applogs.name_of(data['project'], data['preview'])] = data['by']
    no = applogs.ask(config, names) if names else None
    if no or refused:
        print(f'a request for a log is refused: {no or refused[-1]}', flush=True)


def use(tools, config):
    tools.config = tools.deployer.config = config


def repos(config):
    """The list GitHub gave (dashboard.py). Root wrote it: the dashboard can only read it."""
    return (read_json(config.deploys_folder / 'repos.json', None) or {}).get('repos', [])


def answer(config, id, data):
    """Refuses a request, or gives it to a process of its own."""
    with ledger(config) as lines:
        if any(known['id'] == id for known in lines):
            return
        now = now_ms()
        line = line_of(id, data, now)
        try:
            no = wrong(id, data, now) or refusal(config, data, lines, repos(config))
        except Exception as e:  # noqa: BLE001 - a bug, a disk: the other requests of this pass are already out of the folder
            no = sentence(f'{type(e).__name__}: {e}')
        if no:
            finish(line, 'refused', no)
        else:
            line['asked'] = {key: data[key] for key in MORE[data['kind']]}
        lines.insert(0, line)
    if not no:
        try:
            launch(id)
        except CommandFailed as e:
            end(config, id, 'failed', f'it could not be started: {sentence(e)}')


def launch(id):
    """In a unit of its own, without waiting for it. The id is all it is told: the rest is in requests.json."""
    run(['systemctl', 'start', '--no-block', f'sites-requests@{id}.service'], timeout=20)


# One request. Each function returns what to say once it is done, or None. A problem is raised.

def new(tools, name, asked):
    """Like `sites new`: looks at the repo, then writes the files and the config of a site. It is never started from here. Returns what the
    repo was taken for."""
    with alone(tools.config.state_folder / 'new.lock'):  # two at the same time would each write the config without the other
        config, listed = settings.load(tools.config.file), repos(tools.config)
        data = {'project': name, **asked}
        no = refusal_of_new(config, data, listed)  # again: things may have changed since it was read
        if no:
            raise UserError(no)
        made = newsite.prepare(config, name, f'https://github.com/{repo_name(data, listed)}.git', asked['branch'], [asked['domain'], *asked['aliases']])
        use(tools, made.config)
        dashboard.write_repos(made.config, ask=False)
    if made.found:
        return '. '.join(made.found.why)
    return f'The repo could not be read ({made.unread}), so a Next.js app is assumed. If it is not one, run on the server: sites new {name} {data["repo"]} {data["branch"]} {data["domain"]}'


def redeploy(tools, name, asked):
    """Like `sites redeploy`."""
    site = tools.config.site(name)
    with lock(site):
        entry = tools.branch(site).redeploy()
        if entry and entry['reason']:
            raise StepFailed(entry['reason'])
        if not entry:
            alert = State(site).get('alert') or {}
            raise StepFailed(f'a commit on the branch is refused: {alert.get("reason")}. See: sites deploys {name}')


def rollback(tools, name, asked):
    """Like `sites rollback`, never with --force."""
    site = tools.config.site(name)
    with lock(site):
        tools.deployer.put_back(site, asked['release'])


def act(tools, id):
    """The request that launch() gave to this process, done with the code and the locks of the command of the same name."""
    with ledger(tools.config) as lines:
        line = next((known for known in lines if known['id'] == id and known['status'] == 'running' and not known['started']), None)
        if not line:
            raise UserError('no request of this id waits to be done')
        line['started'] = now_ms()
    kind, name = line['kind'], line['project']
    status, message, site = 'failed', 'it was stopped before its end', tools.config.sites.get(name)
    try:
        said = {'new': new, 'redeploy': redeploy, 'rollback': rollback}[kind](tools, name, line['asked'])
        status, message = 'done', sentence(said, site) if said else None
    except (UserError, StepFailed, CommandFailed) as e:
        status, message = 'refused' if kind == 'new' and isinstance(e, UserError) else 'failed', sentence(e, site)
    except OSError as e:
        message = sentence(e, site)  # a full disk
    finally:  # also when systemd stops it, or for a bug: a request never says "running" for ever
        end(tools.config, id, status, message)
        tools.deployer.report()


def end(config, id, status, message):
    with ledger(config) as lines:
        for line in lines:
            if line['id'] == id:
                finish(line, status, message)


def settle(config):
    """A power cut leaves lines that say "running" with nothing behind them. True when it found one."""
    def lost(line):
        site = config.sites.get(line['project'])
        patience = OLD if line['kind'] == 'new' and line['started'] else LOST  # a new site has no lock to look at
        return line['status'] == 'running' and now_ms() - (line['started'] or line['at']) > patience and not (site and line['started'] and busy(site))

    if not any(map(lost, read_json(config.requests_file, []))):
        return False
    with ledger(config) as lines:
        for line in filter(lost, lines):
            finish(line, 'failed', 'it was stopped before its end' if line['started'] else 'it could not be started: journalctl -u sites-requests')
    return True
