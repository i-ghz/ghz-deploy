"""What the command shows. It prints the same facts as the dashboard (dashboard.py), in text."""
import time


def ago(at, now=None):
    if not at:
        return '?'
    seconds = max(0, int((now or time.time()) - at / 1000))
    for size, unit in ((86400, 'd'), (3600, 'h'), (60, 'min')):
        if seconds >= size:
            return f'{seconds // size} {unit} ago'
    return 'just now'


def headline(entry, most=60):
    text = f'{entry["commit"] or ""} {entry["title"] or ""}'.strip()
    return text if len(text) <= most else text[:most - 3] + '...'


def percent(share):
    return 'unknown' if share is None else f'{round(share * 100)}%'


def attention(project, stuck=None):
    """What a person should look at, with the command that helps. `stuck` comes from dashboard.stuck()."""
    name, alert, out = project['name'], project['alert'], []
    if project['status'] == 'down':
        out.append(f'{name} is down. See: sites logs {name}')
    if alert and alert['kind'] == 'refused':
        out.append(f'{name}: {alert["commit"]} is refused ({alert["reason"]}). Merges after it wait. '
                   f'Once you have read it: sites accept {name} {alert["commit"]}')
    if alert and alert.get('broken'):
        out.append(f'{name} DOES NOT WORK: {alert["reason"]}. See: sites logs {name}. Then: sites redeploy {name}, or sites rollback {name}')
    elif alert and alert['kind'] == 'failed':
        out.append(f'{name}: {alert["commit"]} did not go live ({alert["reason"]}). The previous version still runs. '
                   f'Why: sites build {name}. Try again: sites redeploy {name}')
    if stuck:
        out.append(f'{name}: merged pull requests no longer arrive, it started {ago(stuck["since"])} ({stuck["reason"]}). '
                   'More: journalctl -u sites-poll')
    return out


def copies(site, running):
    """What the status of a site with several copies does not say: it is online as long as one works. `running`: {name: status}."""
    out, dead = [], [name for name, status in running.items() if status != 'online']
    if dead and len(dead) < len(running):
        out.append(f'{site.name}: {len(dead)} of its {len(running)} copies {"does" if len(dead) == 1 else "do"} not work ({", ".join(dead)}), the others answer. '
                   f'Why: docker logs {dead[0]}. To start it again: docker restart {dead[0]}')
    if len(running) != site.copies:
        out.append(f'{site.name}: {len(running)} in service, the config asks for {site.copies} copies. To apply it: sites redeploy {site.name}. '
                   f'If you did, the reason is in: sites build {site.name}')
    return out


def previews_problem(project):
    problem = (project['previews'] or {}).get('problem')
    return [f'{project["name"]} can have no preview: {problem}'] if problem else []


def previews(found, name):
    rows = [('PREVIEW', 'STATUS', 'BRANCH', 'SINCE', 'ADDRESS')]
    for p in found['list']:
        live = next((r for r in p['releases'] if r['id'] == p['current']), None)
        rows.append((p['name'], 'building' if p['building'] else p['status'], p['branch'] or '-', ago(live['at']) if live else '-', f'https://{p["domain"]}/'))
    widths = [max(len(r[i]) for r in rows) for i in range(4)]
    lines = ['  '.join(v.ljust(w) for v, w in zip(r, widths)) + '  ' + r[4] for r in rows] if found['list'] else ['No preview now. Open pull requests and the branches of the config are looked for every minute.']
    lines += [f'\n{p["name"]}: {p["alert"]["commit"]} did not go online ({p["alert"]["reason"]}). Why: sites build {name} --preview {p["name"]}' for p in found['list'] if p['alert']]
    if found['problem']:
        lines.append(f'\nNo preview can be made: {found["problem"]}')
    if found['missing']:
        lines.append(f'\nThese variables of production have no value in previews: {", ".join(found["missing"])}. To give them one of their own: sites env {name} edit --previews')
    return '\n'.join([*lines, f'\nTheir password: sites previews {name} password'])


def overview(document, extra=()):
    rows = [('SITE', 'STATUS', 'DOMAIN', 'LIVE SINCE', 'VERSION')]
    for p in document['projects']:
        live = next((r for r in p['releases'] if r['id'] == p['current']), None)
        status = 'building' if p['building'] else 'not started' if not p['current'] and p['status'] == 'stopped' else p['status']
        rows.append((p['name'], status, p['domain'], ago(live['at']) if live else '-', headline(live) if live else '-'))
    widths = [max(len(r[i]) for r in rows) for i in range(4)]
    lines = ['  '.join(v.ljust(w) for v, w in zip(r, widths)) + '  ' + r[4] for r in rows] if rows[1:] else ['No site yet. To add one: sites new shop me/shop www.example.com']
    s = document['server']
    lines += ['', f'{s["name"]}: disk {percent(s["disk"])}, memory {percent(s["memory"])}, load {s["load"]} on {s["cpus"]} CPUs', '']
    return '\n'.join(lines + (['To look at:', *(f'  {e}' for e in extra)] if extra else ['Nothing to report.']))


def releases(project):
    lines = []
    for r in project['releases']:
        here = '  <- in service' if r['id'] == project['current'] else ''
        seconds = f'{r["seconds"]} s' if r['seconds'] is not None else ''
        lines.append(f'{r["id"]}  {ago(r["at"]):<12} {r["status"]:<9} {seconds:>7}  {headline(r)}{here}')
    return '\n'.join(lines) or 'No deployment yet.'
