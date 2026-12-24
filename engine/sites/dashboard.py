"""state.json: what the dashboard shows. Its shape is a contract, docs/deploys.md: change both together.

document() and project() only turn facts into that shape. write() gathers the facts and replaces the file in one move.
write_repos() does the same for repos.json, the repos a person can import.
"""
import os
import shutil
import time

from . import envfiles, previews, releases
from .store import State, alone, read_json, write_json

SHOWN = 50           # releases per site, and of the previews that left
OF_PREVIEW = 10      # releases per preview
ASKED = ('id', 'kind', 'project', 'at', 'by', 'status', 'message')  # of a request (requests.py): its file holds more
REQUESTS = 20        # the last ones
REPOS = 10 * 60_000  # GitHub is asked for its list at most this often
PATIENCE = 10 * 60_000  # a cut of a few minutes heals by itself: only after that is it worth saying


def short(commit):
    return commit[:7] if commit else None


def stuck(blocked, at):
    """`blocked` of the site's state once it has lasted, else None: merges on GitHub no longer reach this server."""
    return blocked if blocked and at - blocked['since'] > PATIENCE else None


def release(entry, has_log, environment='production'):
    return {'id': entry['id'], 'at': entry['at'], 'status': entry['status'], 'seconds': entry.get('seconds'),
            'environment': environment, 'commit': short(entry.get('commit')), 'title': entry.get('title') or None, 'pr': entry.get('pr'),
            'branch': entry.get('branch'), 'author': entry.get('author'), 'log': has_log}


def going(building):
    return building and {'id': building.get('id'), 'since': building['since'], 'commit': short(building['commit']), 'title': building['title'], 'pr': building['pr'],
                         'branch': building.get('branch'), 'author': building.get('author')}


def warning(alert, broken):
    return alert and {'kind': alert['kind'], 'commit': short(alert['commit']), 'reason': alert['reason'], 'broken': bool(broken)}


def recent(history, container, most):
    """(id of the release in service, the last releases). What is in service is always among them, however many failed since."""
    current, shown = releases.serving(history, container['release']) if container else None, history[-most:]
    if current and all(h['id'] != current for h in shown):
        shown = [next(h for h in history if h['id'] == current), *shown[1:]]
    return current, shown[::-1]


def preview(site, *, container, history, building, alert, logs):
    """One preview of a site. `site` is a config.Preview."""
    current, shown = recent(history, container, OF_PREVIEW)
    return {'name': site.key_name, 'domain': site.domain, 'branch': site.branch or None, 'pr': site.pull_request, 'status': container['status'] if container else 'stopped',
            'current': current, 'building': going(building), 'alert': warning(alert, False), 'releases': [release(h, h['id'] in logs, 'preview') for h in shown]}


def project(site, *, container, history, building, alert, trusted, blocked, env, logs, at, broken=None, others=None):
    """One site. `container` is {release, status} or None, `logs` the ids of the releases that have a published log, `others` its previews."""
    current, shown = recent(history, container, SHOWN)
    if broken:  # said before anything else: visitors see it
        alert = {'kind': 'failed', **broken}
    waits = stuck(blocked, at) if site.auto and trusted else None
    return {
        'name': site.name,
        'domain': site.domain,
        'status': container['status'] if container else 'stopped',
        'repo': site.repo_name,
        'branch': site.branch,
        'auto': bool(site.auto and trusted and not waits),
        'blocked': waits and {'since': waits['since'], 'reason': waits['reason']},
        'current': current,
        'building': going(building),
        'alert': warning(alert, broken),
        'env': env,
        'releases': [release(h, h['id'] in logs) for h in shown],
        'previews': others,
    }


def document(server, projects, at, requests):
    return {'version': 2, 'at': at, 'server': server, 'projects': projects, 'requests': requests}


def requests(config):
    """What may be asked on the dashboard, and how the last requests ended."""
    return {'allowed': config.requests_allow, 'last': [{k: line[k] for k in ASKED} for line in read_json(config.requests_file, [])[:REQUESTS]]}


def server(config):
    """Name, load and room left. Shares go from 0 to 1. A figure the system does not give is null."""
    disk = shutil.disk_usage(config.state_folder)
    try:
        with open('/proc/meminfo') as f:
            memory = {line.split(':')[0]: int(line.split()[1]) for line in f}
        used = round(1 - memory['MemAvailable'] / memory['MemTotal'], 2)
    except (OSError, KeyError):
        used = None
    return {'name': config.server_name, 'disk': round(disk.used / disk.total, 2), 'memory': used,
            'load': round(os.getloadavg()[0], 1), 'cpus': os.cpu_count()}


def logs_of(site):
    return {f.stem for f in site.logs.glob('*.log')}


def previews_of(config, site, docker):
    """What the dashboard says of the previews of a site, or None when it has none turned on."""
    if not site.has_previews:
        return None
    shared, out = State(site.shared), []
    for one in previews.existing(config, site):
        state = State(one)
        out.append(preview(one, container=docker.container(one), history=state.history(), building=state.building(), alert=state.get('alert'), logs=logs_of(one)))
    return {'missing': previews.missing(site), 'problem': shared.get('problem'), 'list': out,
            'past': [{'name': h['name'], **release(h, False, 'preview')} for h in reversed(shared.history()[-SHOWN:])]}


def gather(config, docker):
    at = int(time.time() * 1000)
    projects = []
    for site in config.sites.values():
        state = State(site)
        projects.append(project(
            site, container=docker.container(site), history=state.history(), building=state.building(),
            alert=state.get('alert'), trusted=state.get('trusted'), blocked=state.get('blocked'), broken=state.get('broken'),
            env={'runtime': envfiles.names(site.runtime_env), 'build': envfiles.names(site.build_env)},
            logs=logs_of(site), at=at, others=previews_of(config, site, docker)))
    return document(server(config), projects, at, requests(config))


def write(config, docker):
    """The dashboard runs in a container that is not root: it must be able to read this folder, and nothing else of ours."""
    config.deploys_folder.mkdir(mode=0o755, parents=True, exist_ok=True)
    # The timer and a deployment may both come here: one at a time, so older facts never replace newer ones.
    with alone(config.state_folder / 'dashboard.lock'):
        write_json(config.deploys_folder / 'state.json', gather(config, docker), 0o644)


def repos(listed, sites):
    """The list of repos.json, with the site that each repo already has."""
    used = {site.repo_name.lower(): site.name for site in reversed(sites)}
    return [{**{k: r[k] for k in ('name', 'branch', 'private')}, 'project': used.get(r['name'].lower())} for r in listed]


def write_repos(config, ask=True):
    """repos.json: the repos the GitHub App reads. Their names are only given to a dashboard that may ask for a new site.

    `ask` is False after a new site: the list is the same, only its `project` changed."""
    file = config.deploys_folder / 'repos.json'
    if not config.app or 'new' not in config.requests_allow:
        return file.unlink(missing_ok=True)
    before, at = read_json(file, None), int(time.time() * 1000)
    known = before
    if ask and not (known and 0 <= at - known['at'] < REPOS):
        page = config.app.about().get('html_url') or ''
        known = {'version': 1, 'at': at, 'repos': config.app.listed(), 'install': f'{page}/installations/new' if page.startswith('https://github.com/') else None}
    if known:
        known = {**known, 'repos': repos(known['repos'], config.sites.values())}
    if known != before:
        write_json(file, known, 0o644)
