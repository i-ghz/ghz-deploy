"""`sites doctor`: what is wrong on this server, and what to type. What visitors feel comes first.

It only looks: no file is written, no container is touched. It goes on when the config cannot be read, and it never says a value of an env file.
"""
import concurrent.futures
import ipaddress
import os
import shlex
import shutil
import socket
import ssl
import stat
import subprocess
import time
from typing import NamedTuple

from . import alerts, backup, check, config as settings, dashboard, deploy, envfiles, github, newsite, notify, previews, proxy
from .errors import UserError
from .shell import CommandFailed, printable, run
from .store import read_json

TUNNEL = '/opt/tunnel'  # where install.sh puts cloudflared
ENDS_SOON = 10          # days. Traefik renews a certificate long before: if it did not, something stops it
LEAST_MEMORY = 1024 ** 3


class Problem(NamedTuple):
    what: str
    do: str


def examine(docker, file=None):
    """(problems, the most important first; what could not be looked at)."""
    problems, skipped = [], []

    def look(name, checks, *args):
        """True when nothing is wrong there."""
        before = len(problems)
        try:
            problems.extend(checks(*args))
        except Exception as e:  # noqa: BLE001 - a check that breaks says so, and the others go on
            problems.append(Problem(f'{name} could not be looked at: {type(e).__name__}: {e}', 'journalctl -n 50'))
        return len(problems) == before
    try:
        config = settings.load(file)
    except Exception as e:  # noqa: BLE001
        config = None
        problems.append(Problem(f'the config cannot be used, so nothing is deployed: {e}' if isinstance(e, UserError) else f'the config cannot be read: {type(e).__name__}',
                                f'nano {file or os.environ.get("SITES_CONFIG") or settings.FILE}'))
        skipped.append('the proxy, the sites and their domains: they are named in the config')
    stopped = list(docker_problems(docker))
    problems += stopped
    if config and stopped:
        skipped.append('the proxy, the sites and their domains: they need Docker')
    elif config:
        way_in = look('the proxy', proxy_problems, config, docker)
        look('the sites', site_problems, config, docker)
        if way_in:
            look('the domains', domain_problems, config, docker)
            look('the previews', preview_problems, config)
        else:
            skipped.append('the domains: visitors do not get as far as the proxy')
        look('the firewall', firewall_problems, config)
    look('the timers', timer_problems, config)
    if config:
        look('GitHub', github_problems, config)
        look('the alerts', alert_problems, config)
    look('the room left', room_problems, config, None if stopped else docker)
    if config and not stopped:
        look('the logs of the sites', log_problems, config, docker)
    if config:
        look('the backups', lambda: (Problem(*found) for found in backup.problems(config)))
        look('the rights of the files', right_problems, config)
        look('the variables', variable_problems, config)
        if mode(config) == 'direct' and any(map(newsite.started, config.sites.values())) and not public_addresses():
            skipped.append('whether the domains lead here: this server does not know its own public address')
    return problems, skipped


def mode(config):
    return config.data.get('proxy', {}).get('mode', settings.DEFAULTS['proxy']['mode'])


def on(config):
    """The sites that were started. The others have nothing in service yet."""
    return [s for s in config.sites.values() if newsite.started(s)]


def with_previews(config):
    return [s for s in config.sites.values() if s.has_previews]


def active(unit):
    return subprocess.run(['systemctl', 'is-active', '-q', unit]).returncode == 0


# What visitors feel.

def docker_problems(docker):
    try:
        docker.places()
    except CommandFailed as e:
        if 'is not installed' in e.output:
            yield Problem('Docker is not installed', 'run engine/install.sh')
        else:
            yield Problem(f'Docker does not answer: {" ".join(e.output.split())[:200]}', 'systemctl start docker, then: journalctl -u docker -n 50')


def running(docker, name):
    """None when this container works, else what is wrong."""
    found = docker.inspect(name)
    if not found:
        return 'does not exist'
    if not found['State'].get('Running') or found['State'].get('Restarting'):
        return 'is stopped, or starts again and again'
    return 'runs, but says that it is not well' if (found['State'].get('Health') or {}).get('Status') == 'unhealthy' else None


def proxy_problems(config, docker):
    name, own = config.proxy_container, mode(config) != 'existing'
    start = f'docker compose -p proxy -f {config.routes_folder.parent}/compose.yml up -d --wait, then: docker logs --tail 50 {name}' if own else f'start your Traefik again, then: docker logs --tail 50 {name}'
    wrong = running(docker, name)
    if own and not (config.routes_folder.parent / 'compose.yml').exists():
        start = 'run engine/install.sh again: it did not reach its end'
    if wrong:
        yield Problem(f'the proxy ({name}) {wrong}: no site can be reached', start)
    elif check.proxy(config).get('sites-doctor.invalid', '/', tries=1).status == 0:
        yield Problem(f'the proxy does not answer on {config.proxy_address}, where the checks of each new version ask', f'docker logs --tail 50 {name}, or correct proxy.address in {config.file}')
    if mode(config) == 'tunnel':
        wrong = running(docker, 'cloudflared')
        if wrong and not envfiles.names(f'{TUNNEL}/tunnel.env'):
            yield Problem(f'the tunnel has no token, so visitors cannot come in ({TUNNEL}/tunnel.env)', 'run engine/install.sh again: it asks for it')
        elif wrong:
            yield Problem(f'the tunnel (cloudflared) {wrong}: visitors cannot come in', f'docker compose -p tunnel -f {TUNNEL}/compose.yml up -d, then: docker logs --tail 50 cloudflared')


def firewall_problems(config):
    if mode(config) != 'existing' and not active('sites-firewall.service'):
        yield Problem('the firewall of the containers is not in place: they may be open to the Internet', 'systemctl restart sites-firewall, then: journalctl -u sites-firewall -n 20')


def site_problems(config, docker):
    networks = ((docker.inspect(config.proxy_container) or {}).get('NetworkSettings') or {}).get('Networks', {})
    for site in config.sites.values():
        missing = [name for name in ('compose.yml', 'runtime.env', 'build.env') if not (site.folder / name).exists()]
        if missing:
            yield Problem(f'{site.name}: {site.folder} has no {" and no ".join(missing)}', f'sites new {site.name} {site.repo_name} {site.branch} {site.domain}   (writes only what is missing)')
    now = int(time.time() * 1000)
    for site in on(config):
        found, state = docker.container(site), read_json(site.state / 'state.json', {})
        if not found or found['status'] == 'down':
            yield Problem(f'{site.name} is down' if found else f'{site.name} has no container any more', f'sites logs {site.name}, then: sites redeploy {site.name}')
        elif state.get('broken'):
            yield Problem(f'{site.name} runs, but does not work: {state["broken"]["reason"]}', f'sites logs {site.name}, then: sites redeploy {site.name}, or sites rollback {site.name}')
        elif not proxy.ours(config.routes_folder / f'{site.name}.yml') or networks and site.network not in networks:
            yield Problem(f'the proxy no longer knows the way to {site.name}', f'sites connect {site.name}')
        blocked = dashboard.stuck(state.get('blocked'), now)
        if blocked and site.auto:
            yield Problem(f'{site.name}: merged pull requests no longer arrive ({blocked["reason"]})', 'journalctl -u sites-poll -n 50')


# The way from a visitor to this server.

def public_addresses():
    """The addresses of this server on the Internet. Empty when it only has private ones: its provider translates them."""
    try:
        lines = run(['ip', '-o', 'addr', 'show', 'scope', 'global'], timeout=10).splitlines()
    except CommandFailed:
        return set()
    found = {word.split('/')[0] for line in lines for word in line.split()[3:4]}
    return {a for a in found if ipaddress.ip_address(a).is_global}


def resolve(domain):
    """Where a domain leads. None: the DNS did not answer, which says nothing about the domain."""
    try:
        return {a[4][0] for a in socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM)}
    except socket.gaierror as e:
        return None if e.errno == socket.EAI_AGAIN else set()


def domain_problems(config, docker):
    """Only of sites that run: the others are already said to be down."""
    domains = [(d, site) for site in on(config) if (docker.container(site) or {}).get('status') == 'online' for d in (site.domain, *site.aliases)]
    here = public_addresses() if mode(config) == 'direct' else set()
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for found in pool.map(lambda pair: domain_problem(config, *pair, here), domains):
            if found:
                yield found


def preview_problems(config):
    for site in with_previews(config):
        problem = read_json(site.shared.state / 'state.json', {}).get('problem')
        if problem:
            yield Problem(f'{site.name} can have no preview: {problem}', 'engine/README.md, "Previews"')
        same = previews.copied(site)
        if same:
            yield Problem(f'the previews of {site.name} have the value of production for {", ".join(same)}: whoever can push a branch can read it', f'sites env {site.name} edit --previews')
    if not with_previews(config):
        return
    domain = config.previews_domain
    dashboard = config.routes_folder / proxy.DASHBOARD
    answers = {d for s in config.sites.values() for d in (s.domain, *s.aliases)} | (proxy.domains(dashboard.read_text(encoding='utf8')) if dashboard.is_file() else set())
    shared = sorted(d for d in answers if owner(d) == owner(domain))
    if shared:
        yield Problem(f'previews answer under {domain}, and {", ".join(shared[:3])} is of the same domain: a preview may read and write the cookies they share',
                      f'take a domain that none of your sites uses, nor this dashboard, for previews.domain in {config.file}')
    leads = resolve(f'sites-doctor.{domain}')
    if leads is not None and not leads:
        yield Problem(f'the names under {domain} lead nowhere: no preview can be opened', record(config, public_addresses(), f'"*.{domain}"'))


def owner(domain):
    """The part of a domain that is bought: example.com, example.co.uk. A guess, good enough to warn."""
    parts = domain.split('.')
    return '.'.join(parts[-3 if len(parts) > 2 and parts[-2] in ('ac', 'co', 'com', 'edu', 'gov', 'net', 'org') and len(parts[-1]) == 2 else -2:])


def record(config, here, name='it'):
    """Where the DNS of a domain must lead, as an instruction."""
    if mode(config) == 'tunnel':
        return f'in Cloudflare, open your tunnel and add {name} to its public hostnames, to http://traefik:8080'
    return f'at your DNS provider, make {name} point to {" or ".join(sorted(here)) or "the public address of this server"}'


def domain_problem(config, domain, site, here):
    """What stops a visitor of this domain, or None. First its DNS, then its certificate, then the answer."""
    leads = resolve(domain)
    if leads is None:
        return Problem(f'{domain}: the DNS of this server does not answer', 'resolvectl status')
    if not leads:
        return Problem(f'{domain} leads nowhere: it has no DNS record', record(config, here))
    answer = check.internet().get(domain, '/', tries=2)
    cloudflare = 'cf-ray' in answer.headers
    if here and not leads & here and not cloudflare:
        return Problem(f'{domain} points to {", ".join(sorted(leads))}, and this server is {", ".join(sorted(here))}', f'{record(config, here)} (unless a CDN of yours stands there)')
    if mode(config) == 'tunnel' and answer.status and not cloudflare:
        return Problem(f'{domain} points to {", ".join(sorted(leads))}, not to your tunnel', record(config, here))
    if mode(config) == 'direct':
        wrong = certificate_problem(domain)
        if wrong:
            return Problem(f'{domain}: {wrong}', asks_again(config))
    if answer.status in (0, 404) or answer.status >= 500:
        why = f'answers {answer.status}' if answer.status else f'does not answer ({answer.text[:200]})'
        return Problem(f'https://{domain}/ {why}', record(config, here) if cloudflare and mode(config) == 'tunnel' else f'sites check {site.name} --local   (if that works, what stands before the proxy does not)')
    return None


def asks_again(config):
    """Traefik asks for a certificate when a route changes or when it starts, and not again after a refusal."""
    return (f'docker restart {config.proxy_container}   (it asks Let\'s Encrypt again, which must reach this server on port 80. '
            f'If it is refused: docker logs --since 10m {config.proxy_container} 2>&1 | grep -i acme)')


def wait_for_certificates(config, site, seconds=60):
    """The domains of a site whose certificate did not come, with why. A name that did not lead here yet is the common reason."""
    end, wrong = time.monotonic() + seconds, {}
    for domain in (site.domain, *site.aliases):
        while (why := certificate_problem(domain)) and time.monotonic() < end:
            time.sleep(2)
        if why:
            wrong[domain] = why
    return wrong


def certificate_problem(domain, address=('127.0.0.1', 443)):
    """Asks the proxy of this server for the certificate it shows for this domain."""
    try:
        with socket.create_connection(address, 10) as raw, ssl.create_default_context().wrap_socket(raw, server_hostname=domain) as s:
            days = (ssl.cert_time_to_seconds(s.getpeercert()['notAfter']) - time.time()) / 86400
    except ssl.SSLCertVerificationError as e:
        return f'browsers refuse its certificate ({e.verify_message})'
    except OSError as e:
        return f'the proxy shows no certificate ({e})'
    return f'its certificate ends in {int(days)} days and was not renewed' if days < ENDS_SOON else None


# What the next deployment needs.

def timer_problems(config):
    timers = {'sites-poll.timer': 'merged pull requests are not deployed', 'sites-report.timer': 'the dashboard shows old facts, and no alert leaves'}
    if config and with_previews(config):
        timers['sites-previews.timer'] = 'previews are neither made nor removed'
    if config and config.backups['auto']:
        timers['sites-backup.timer'] = 'no backup is made'
    for timer, what in timers.items():
        if not active(timer):
            yield Problem(f'{timer} is stopped: {what}', f'systemctl enable --now {timer}')


def github_problems(config):
    if not config.app:
        return
    try:
        page = config.app.about()['html_url']
    except github.Refused as e:
        yield Problem(f'GitHub refuses the key of the GitHub App ({e.output}): no private repo can be read',
                      f'on the page of the app, "Generate a private key", then: sites github connect {config.app.id} < the-key.pem   (refused again: is the clock right? timedatectl)')
        return
    except CommandFailed as e:
        yield Problem(f'the GitHub App cannot be asked: {e.output[:200]}', f'curl -sI {github.API}, and the key: ls -l {config.app.key}')
        return
    for site in config.sites.values():
        unread = read_json(site.state / 'state.json', {}).get('blocked') or not newsite.started(site) and not (site.state / 'repo.git').exists()
        if unread and site.repo.startswith('https:') and not config.app.reads(site.repo_name):
            yield Problem(f'the GitHub App was not given {site.repo_name}', f'add it, unless the repo is public: {page}/installations/new')


def alert_problems(config):
    for what, do in alerts.problems(config):
        yield Problem(what, do)


def memory():
    """Bytes a build can take, swap included, or None."""
    try:
        with open('/proc/meminfo') as f:
            found = {line.split(':')[0]: int(line.split()[1]) * 1024 for line in f}
        return found['MemAvailable'] + found['SwapFree']
    except (OSError, KeyError):
        return None


def room_problems(config, docker):
    places = [shutil.disk_usage(f).free for f in [config.state_folder if config else '/'] if os.path.isdir(f)]
    free = min([*places, *([docker.room()] if docker else [])], default=float('inf'))
    if free < deploy.ROOM:
        yield Problem(f'{free / 1024 ** 3:.1f} GB free on the disk: a build needs {deploy.ROOM // 1024 ** 3}',
                      'docker builder prune -f, then see what is large: du -xh --max-depth=2 / | sort -h | tail')
    left = memory()
    if left is not None and left < LEAST_MEMORY:
        yield Problem(f'{left / 1024 ** 3:.1f} GB of memory left: a build commonly needs 1 to 2, and would be stopped',
                      'fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo "/swapfile none swap sw 0 0" >> /etc/fstab')


def log_problems(config, docker):
    """Docker keeps all that an app prints, up to a full disk, unless the site or the server says otherwise."""
    for site in on(config):
        for name in proxy.serving(site):
            kept = ((docker.inspect(name) or {}).get('HostConfig') or {}).get('LogConfig') or {}
            if kept.get('Type') == 'json-file' and not (kept.get('Config') or {}).get('max-size'):
                yield Problem(f'{site.name}: Docker keeps all that it prints, without a limit', f'add to its service in {site.folder}/compose.yml, then sites redeploy {site.name}:   logging: '
                              '{ driver: local, options: { max-size: 20m, max-file: "5" } }')
                break


def right_problems(config):
    """What holds a secret is for root only. What root runs is changed by root only."""
    secret = [config.folder, config.file, config.backups_folder, config.folder / github.KEY, config.folder / notify.FILE, f'{TUNNEL}/tunnel.env', *(config.folder / 'keys').glob('*'),
              *(f for s in config.sites.values() for f in (s.runtime_env, s.build_env, *s.shared.env_files, s.shared.state / 'state.json'))]
    run_by_root = [f for s in config.sites.values() for f in (s.folder, *(s.folder / name for name in ('compose.yml', 'Dockerfile', 'before-switch')))]
    for files, forbidden, what, fix in ((secret, 0o077, 'others than root can open it', 'go='), (run_by_root, 0o022, 'others than root can change it', 'go-w')):
        for f in files:
            try:
                found = os.stat(f)
            except FileNotFoundError:
                continue
            if str(f).endswith('.pub'):
                continue
            path = shlex.quote(str(f))
            if found.st_uid != os.geteuid():
                yield Problem(f'{f} does not belong to root', f'chown root:root {path}')
            if stat.S_IMODE(found.st_mode) & forbidden:
                yield Problem(f'{f}: {what}', f'chmod {fix} {path}')


def variable_problems(config):
    for site in config.sites.values():
        names = [*envfiles.waiting(site.runtime_env), *envfiles.waiting(site.build_env)]
        if names:
            yield Problem(f'{site.name} waits for the value of {", ".join(names)}', f'sites env {site.name} edit   (delete the lines of those it does not need)')


def text(problems, skipped):
    lines = [f'{len(problems)} thing{"s" if len(problems) > 1 else ""} to correct, the most important first:'] if problems else ['Nothing wrong was found.']
    if problems and os.environ.get('SUDO_USER', 'root') != 'root':  # who came without being root types the rest without being root
        lines.append('The commands are for root: write sudo in front of them.')
    for n, problem in enumerate(problems, 1):
        lines += ['', f'{n}. {problem.what}', f'   {problem.do}']
    return printable('\n'.join(lines + ([''] if skipped else []) + [f'Not looked at: {s}.' for s in skipped]))
