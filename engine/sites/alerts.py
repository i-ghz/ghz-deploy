"""What a person is told without asking: a merge that did not go live, a commit that was refused, GitHub that stopped answering, a site that does not
work, a backup that failed. Once when it starts, once when it is over.

Whatever deploys sends nothing. It writes what is wrong in the state of the site, where it stays until it is over. tell() compares that with what each
service was last told, and sends the difference. sites-report.timer calls it every minute, with no lock of a site held, so

    a dead service costs nothing to a deployment, to the poll or to another site
    no message is lost when a process dies: the difference is still there the next minute, after a reboot too
    nothing piles up: the state is one line for each trouble, and what came and went while a service was dead is not said

notify.py knows the services. Previews are silent unless the person asks for them.
"""
import copy
import json
import os
import subprocess
import time
from typing import NamedTuple, Optional

from . import dashboard, envfiles, logs, notify, previews
from .config import Place
from .status import ago
from .store import State, alone, busy, read_json, write_json

MINUTE, HOUR = 60_000, 60 * 60_000
MOST = 20             # messages an hour, for each service. The next one waits, and says then what is still true
MOST_OF_PREVIEWS = 10  # of them, those that speak of previews: they never take the room of production
WAIT = 15 * MINUTE    # the longest time between two tries of a service that fails
CHANGING = 2 * MINUTE  # a site that is being changed may be broken for a moment, before the old version is back
SIZE = 1900           # of a message, as notify.units() counts. Discord takes 2000
UNKNOWN = 'unknown'   # nobody can say now: what was told stays as it is
LEFT_OUT = 'The rest was refused with the words of others in it (a title, an author, a reason). To read it: sites'


class Fact(NamedTuple):
    """How one thing is now. `kind` is None when all is well, UNKNOWN, or what is wrong: broken, failed, refused, blocked, backup."""
    kind: Optional[str]
    mark: str = ''        # the same trouble has the same mark. It is only told again when this changes
    about: object = None  # the site, or the Place of a preview
    site: object = None   # of a preview, the site it belongs to
    found: dict = {}      # commit, reason, since


class News(NamedTuple):
    key: str
    fact: Fact
    over: str  # what is over, or an empty text


def now_ms():
    return int(time.time() * 1000)


def look(file, default):
    """A file of a site, or None when it cannot be read: one of them never stops the poll, nor the alerts of the other sites."""
    try:
        return read_json(file, default)
    except (OSError, ValueError):
        return None


# What is wrong now, from the state of each site.

def facts(config, seen, now, with_previews):
    """{key: Fact}, what matters most first. `seen`: since when a site that is being changed does not work. It is kept from one minute to the next."""
    out = {}
    for site in config.sites.values():
        state = look(site.state / 'state.json', {})
        if state is None:
            out.update({f'{site.name}/{what}': Fact(UNKNOWN) for what in ('works', 'merges', 'github')})
        elif state.get('trusted'):  # else it was never started: the person who starts it is looking
            out[f'{site.name}/works'] = of_service(site, state.get('broken'), seen, now)
            out[f'{site.name}/merges'] = of_merges(site, state)
            out[f'{site.name}/github'] = of_github(site, state.get('blocked'), now)
    failed = look(backup_file(config), {})
    out['backup'] = Fact(UNKNOWN) if failed is None else Fact('backup', found=failed) if failed else Fact(None)
    for site in config.sites.values() if with_previews else ():
        for key in previews.keys(site.shared) if site.has_previews else ():
            one = Place(config, f'{site.name}__{key}')
            out[f'{one.name}/merges'] = of_merges(one, look(one.state / 'state.json', {}) or {}, site)
    return dict(sorted(out.items(), key=lambda item: (item[1].site is not None, not item[0].endswith('/works'))))


def of_service(site, broken, seen, now):
    if not broken:
        seen.pop(site.name, None)
        return Fact(None, about=site)
    first = seen.setdefault(site.name, now)
    if busy(site) and 0 <= now - first < CHANGING:
        return Fact(UNKNOWN)
    return Fact('broken', '', site, found=broken)


def of_merges(place, state, site=None):
    """`handled` is None from the moment a person accepts a commit, or asks for another try, until the branch was dealt with: not over yet."""
    alert = state.get('alert')
    if state.get('handled') is None:
        return Fact(UNKNOWN)
    if not alert:
        return Fact(None, about=place, site=site)
    return Fact(alert['kind'], f'{alert["commit"]} {alert["reason"]}', place, site, alert)


def of_github(site, blocked, now):
    """A cut that has not lasted, or a site that nobody polls any more (`auto`), says nothing either way."""
    if not blocked:
        return Fact(None, about=site)
    return Fact('blocked', '', site, found=blocked) if site.auto and dashboard.stuck(blocked, now) else Fact(UNKNOWN)


def backup_file(config):
    return config.state_folder / 'alerts-backup.json'


def backup(config, reason):
    """Kept until a backup works (events.py): `reason` is None then. Returns whether the one before had failed."""
    file = backup_file(config)
    failed = file.exists()
    if reason is None:
        file.unlink(missing_ok=True)
    else:
        write_json(file, {'since': (look(file, {}) or {}).get('since') or now_ms(), 'reason': str(reason)[:2000]})
    return failed


def difference(found, told):
    """What a service does not know yet: what is wrong first, then what is over."""
    new = [News(key, fact, '') for key, fact in found.items() if fact.kind not in (None, UNKNOWN) and told.get(key) != [fact.kind, fact.mark]]
    return new + [News(key, fact, told[key][0]) for key, fact in found.items() if fact.kind is None and key in told]


# The words. Those of a stranger (titles, authors, reasons) go through line(). `first` holds none of them: it is also the subject of an email.

def words(config, news, well=True):
    """(first line, the others, what a webhook gets) of one piece of news. `well`: what is in service works."""
    fact, about, site = news.fact, news.fact.about, news.fact.site or news.fact.about
    kind, commit = news.over or fact.kind, fact.found.get('commit') or ''
    known = {'site': site and site.name, 'preview': about.name.partition('__')[2] if fact.site else None, 'kind': kind, 'over': bool(news.over), **dict.fromkeys(('commit', 'title', 'pr', 'reason', 'link'))}
    if kind == 'backup':
        name = server(config)
        if news.over:
            return f'{name}: the backup works again', [], known
        known['reason'] = notify.line(logs.sentence(fact.found['reason'], set().union(*map(hidden, config.sites.values()))), 300)
        return f'{name}: the backup failed', [f'Why: {known["reason"]}', 'What to do: sites doctor'], known

    name = f'{site.name}, preview {known["preview"]}' if fact.site else site.name
    history = look(about.state / 'history.json', []) or [] if kind in ('failed', 'refused') else []
    clean = lambda text, most: notify.line(logs.sentence(text, hidden(site)), most)  # noqa: E731 - this leaves the server
    if news.over:
        live = next((h for h in reversed(history) if h['status'] != 'failed'), None) or {}
        now = f'In service now: {live["commit"][:7]} {clean(live["title"], 100) if live.get("title") else ""}'.strip() if live.get('commit') else ''
        if fact.site:
            return f'{name}: it is online', [f'https://{site.preview_domain(known["preview"])}/'], known
        return {'broken': (f'{name} works again', [], known), 'blocked': (f'{name}: merged pull requests arrive again', [], known)}.get(
            kind, (f'{name}: merges go live again', [now] if now else [], known))

    entry = next((h for h in reversed(history) if h['commit'] == commit and h['status'] == 'failed'), None) or {} if kind == 'failed' else {}
    title, author, pr = entry.get('title'), entry.get('author'), entry.get('pr')
    known.update(commit=commit or None, title=title and clean(title, 100), pr=pr, reason=clean(fact.found['reason'], 300))
    reason = f'Why: {known["reason"]}'
    if kind == 'broken':
        return f'{name} DOES NOT WORK', [reason, f'To see what it writes: sites logs {name}', f'Then: sites redeploy {name}, or sites rollback {name}'], known
    if kind == 'blocked':
        return f'{name}: merged pull requests no longer arrive', [f'It started {ago(fact.found["since"])}.', reason, 'What to do: sites doctor'], known

    known['link'] = f'https://github.com/{site.repo_name}/' + (f'pull/{pr}' if pr else f'commit/{commit}')
    if kind == 'refused':
        return f'{name}: commit {commit[:7]} is refused, and the merges after it wait', [reason, f'Once you have read it: sites accept {name} {commit[:7]}', known['link']], known
    what = f'Commit {commit[:7]}{": " + known["title"] if title else ""}{", by " + clean(author, 40) if author else ""}'
    log = f'sites build {site.name} --preview {known["preview"]}' if fact.site else f'sites build {name}'
    still = '' if fact.site or not well else '. The previous version still runs'
    return f'{name}: {f"pull request {pr}" if pr else f"commit {commit[:7]}"} did not go live{still}', [what, reason, f'To see the log: {log}', known['link']], known


def hidden(site):
    """Reasons were cleaned when they were written. Once more: a title was not, and this goes to someone else's server."""
    return envfiles.values(site) | (envfiles.values(site.shared) if site.has_previews else set())


def server(config):
    return notify.line(config.server_name, 60) or 'my server'


def compose(config, found, news, notes, now):
    """(message, the news that are in it). What does not fit goes in the next one, a minute later. Its short version has the first lines only:
    no word of a stranger is in them."""
    end = lambda left: '\n'.join([*notes, *([f'{left} more in the next message. All of it now: sites'] if left else []), f'Server: {server(config)}'])  # noqa: E731
    parts, known, firsts = [], [], []
    for one in news:
        works = found.get(one.key.replace('/merges', '/works'))
        title, lines, about = words(config, one, works is None or works.kind is None)
        part = '\n'.join([title, *lines])
        if parts and notify.units('\n\n'.join([*parts, part, end(len(news))])) > SIZE:
            break
        parts, known, firsts = [*parts, part], [*known, about], [*firsts, title]
    subject, last = firsts[0] + (f' (and {len(parts) - 1} more)' if len(parts) > 1 else ''), end(len(news) - len(parts))

    def message(blocks, known, short=None):
        return notify.Message(subject, '\n\n'.join([*blocks, last]), {'server': server(config), 'at': now, 'news': known}, short)
    short = message(['\n'.join(firsts), LEFT_OUT], [{**one, 'title': None, 'reason': None} for one in known])
    return message(parts, known, short), news[:len(parts)]


# What each service was told, in /var/lib/sites/alerts.json:
#   seen       {site: since when it does not work, while it is being changed}
#   services   {name: {told: {key: [kind, mark]}, sent: [[at, true when previews are in it]], tries, next, since, why, last}}
#              tries: how many times in a row it did not work, since when, why, and when to try again. last: when a message last left

def memory_of(config):
    try:
        found = read_json(config.state_folder / 'alerts.json', {})
        return {'seen': found.get('seen', {}), 'services': found.get('services', {})}
    except (ValueError, AttributeError):  # everything is told once more, and that is all
        return {'seen': {}, 'services': {}}


def keep(config, memory):
    write_json(config.state_folder / 'alerts.json', memory)


def guard(config):
    return alone(config.state_folder / 'alerts.lock')


def tell(config):
    """What the timer calls. A problem here is printed and stops nothing else. Its text is not: it could hold a word of the settings."""
    try:
        with guard(config):  # first: `sites alerts edit` may have changed the file while this waited, and forgotten what the old chat was told
            settings = notify.read(config)
            if settings.ready:
                _tell(config, settings, now_ms())
            else:  # turned off: what was told is of no use the day it is turned on again
                (config.state_folder / 'alerts.json').unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        print(f'alerts: {type(e).__name__}{f" {os.strerror(e.errno)}" if isinstance(e, OSError) and e.errno else ""}', flush=True)


def _tell(config, settings, now):
    memory = memory_of(config)
    before = copy.deepcopy(memory)
    found = facts(config, memory['seen'], now, settings.previews)
    services = memory['services'] = {name: memory['services'].get(name) or {'told': {}, 'sent': [], 'tries': 0} for name in settings.ready}
    messages, inside = {}, {}
    for name, service in services.items():
        service['told'] = {key: value for key, value in service['told'].items() if key in found}  # a site or a preview that left: nothing to say
        made = message_for(config, service, found, now)
        if made:
            messages[name], inside[name] = made
            service.update(since=service.get('since') or now, tries=service['tries'] + 1, why='it was stopped before its end')
            service['next'] = now + min(WAIT, MINUTE * 2 ** min(service['tries'] - 1, 10))
    if memory != before:
        # Before anything leaves: if this cannot be written (a full disk), nothing is sent. Else the same message would leave every minute.
        keep(config, memory)
    if not messages:
        return
    for name, why in notify.deliver(settings.values, messages).items():
        service, news = services[name], inside[name]
        if why:
            service['why'] = why
            print(f'{name}: the alert was not sent: {why}', flush=True)
            continue
        service['sent'].append([now, any(n.fact.site is not None for n in news)])
        service.update(tries=0, next=0, since=None, why=None, last=now)
        for n in news:
            if n.over:
                service['told'].pop(n.key)
            else:
                service['told'][n.key] = [n.fact.kind, n.fact.mark]
        said = ', '.join(f'{n.key} {n.over} is over' if n.over else f'{n.key} {n.fact.kind}' for n in news)
        print(f'{name}: told {said}', flush=True)
    keep(config, memory)


def message_for(config, service, found, now):
    """(message, the news in it) for one service, or None: nothing new, a service that fails and has to wait, or too many messages."""
    if 0 < (service.get('next') or 0) - now <= WAIT:
        return None
    service['sent'] = sent = [s for s in service['sent'] if 0 <= now - s[0] < HOUR]  # a clock that went back counts nothing
    news = difference(found, service['told'])
    of_previews = [at for at, about_previews in sent if about_previews]
    if len(of_previews) >= MOST_OF_PREVIEWS:
        news = [n for n in news if n.fact.site is None]
    if not news or len(sent) >= MOST:
        return None
    wait = lambda first: max(1, (first + HOUR - now + MINUTE - 1) // MINUTE)  # noqa: E731
    notes = []
    if len(sent) + 1 == MOST:
        notes.append(f'This is message {MOST} in an hour: the next one waits {wait(sent[0][0])} min. What is wrong now: sites')
    elif len(of_previews) + 1 == MOST_OF_PREVIEWS and any(n.fact.site is not None for n in news):
        notes.append(f'This is message {MOST_OF_PREVIEWS} about previews in an hour: the next one about them waits {wait(of_previews[0])} min.')
    return compose(config, found, news, notes, now)


# What starts it before the timer, and what a person asks.

def of_sites(config):
    """What the poll compares before and after, to know if there is something to say."""
    states = [look(site.state / 'state.json', {}) or {} for site in config.sites.values()]
    return [(state.get('alert'), state.get('broken')) for state in states]


def soon(config):
    """Starts the unit that calls tell() without waiting for it. The timer does it within a minute if this does not work."""
    try:
        if notify.read(config).ready:
            subprocess.run(['systemctl', 'start', '--no-block', 'sites-report.service'], timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def forget(config, services):
    """Their settings changed: another chat, or another token. They are told again all that is wrong now, without waiting."""
    with guard(config):
        memory = memory_of(config)
        memory['services'] = {name: service for name, service in memory['services'].items() if name not in services}
        keep(config, memory)


def works(config, services):
    """A test arrived: what waited for the next try leaves at the next minute."""
    with guard(config):
        memory = memory_of(config)
        for name in services:
            memory['services'].get(name, {}).update(tries=0, next=0, since=None, why=None)
        keep(config, memory)


def test_message(config):
    name = server(config)
    return notify.Message(f'{name}: a test', f'This is a test. The alerts of {name} arrive here.', {'server': name, 'at': now_ms(), 'news': []})


def problems(config):
    """[(what is wrong, what to type)] of the alerts themselves, for `sites` and `sites doctor`."""
    settings, services = notify.read(config), memory_of(config)['services']
    out = [(f'alerts: {said}', 'sites alerts edit') for said in (*settings.wrong, *settings.missing)]
    return out + [(f'alerts no longer leave by {name}, it started {ago(services[name].get("since"))}: {services[name].get("why")}', 'sites alerts test, then: sites alerts edit')
                  for name in settings.ready if services.get(name, {}).get('tries', 0) > 1]


def overview(config):
    """What `sites alerts` shows. No token, no address."""
    settings, services = notify.read(config), memory_of(config)['services']
    lines, wide = [], max(map(len, notify.SEND)) + 1
    for name in settings.ready:
        service = services.get(name, {})
        how = f'does not work, it started {ago(service.get("since"))}: {service.get("why")}' if service.get('tries') else f'last message {ago(service["last"])}' if service.get('last') else 'nothing was sent yet'
        lines.append(f'{name:<{wide}} {how}')
        lines += [f'{"":<{wide}} told, and not over: {key} {kind}' for key, (kind, _) in service.get('told', {}).items()]
    lines += [f'LOOK: {said}' for said in (*settings.wrong, *settings.missing)]
    if not settings.ready:
        return '\n'.join([*lines, f'No service can send, so nothing is sent. To set one ({", ".join(notify.SEND)}): sites alerts edit'])
    return '\n'.join([*lines, f'Previews: {"they send too" if settings.previews else "silent"}. To see that it arrives: sites alerts test'])
