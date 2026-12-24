"""The `sites` command: one function per subcommand. The work is done elsewhere, this file only reads the arguments."""
import argparse
import getpass
import json
import os
import pathlib
import re
import shlex
import signal
import subprocess
import sys

from . import adopt, check, config as settings, dashboard, envfiles, github, newsite, outside, previews, proxy, status
from . import alerts, applogs, notify, requests
from .branch import Branch
from .deploy import Deployer
from .docker import Docker
from . import backup, doctor, move, releases, removal, restore
from .errors import StepFailed, UserError
from .shell import CommandFailed, printable
from .store import State, lock


class Tools:
    """What every subcommand needs, made once."""

    def __init__(self, config, docker=None):
        self.config, self.docker = config, docker or Docker()
        self.deployer = Deployer(config, self.docker)

    def branch(self, site):
        return Branch(self.config, self.deployer, site)

    def previews(self, site):
        return previews.Previews(self.config, self.deployer, site)


def managed(site):
    """True once the site was started or adopted. Before that, a container of this name belongs to another tool."""
    return bool(State(site).get('trusted'))


def outcome(entry):
    """Exit code of a deployment. events.py already said how it went. No entry: the merge was refused."""
    return 0 if entry and entry['status'] == 'ready' else 1


# Every day.

def cmd_status(tools, args):
    document = dashboard.gather(tools.config, tools.docker)
    if args.json:
        print(json.dumps(document, indent=2, ensure_ascii=False))
        return
    extra = [line for p, site in zip(document['projects'], tools.config.sites.values())
             for line in status.attention(p, dashboard.stuck(State(site).get('blocked'), document['at']))]
    for p in document['projects']:
        extra += status.previews_problem(p)
    for site in filter(managed, tools.config.sites.values()):
        extra += status.copies(site, tools.docker.copies(site)) if site.side_by_side or proxy.letter(site) else []
    for timer in ('sites-poll.timer', 'sites-report.timer'):
        if subprocess.run(['systemctl', 'is-active', '-q', timer]).returncode:
            extra.append(f'{timer} is stopped: systemctl enable --now {timer}')
    for unit in (*(('sites-requests.path', 'sites-requests.timer') if tools.config.requests_allow else ()), *(['sites-previews.timer'] if doctor.with_previews(tools.config) else []),
                 *(['sites-backup.timer'] if tools.config.backups['auto'] else [])):
        if subprocess.run(['systemctl', 'is-active', '-q', unit]).returncode:
            extra.append(f'{unit} is stopped: systemctl enable --now {unit}')
    extra += [f'{what}. See: {do}' for what, do in alerts.problems(tools.config)]
    extra += [f'{what}. {do}' for what, do in backup.attention(tools.config)]
    print(status.overview(document, extra))


def cmd_deploys(tools, args):
    document = dashboard.gather(tools.config, tools.docker)
    found = next(p for p in document['projects'] if p['name'] == args.site.name)
    print(status.releases(found))
    for line in status.attention(found, dashboard.stuck(State(args.site).get('blocked'), document['at'])):
        print(f'\nTo look at: {line}')


def cmd_logs(tools, args):
    site = one_preview(tools, args.site, args.preview) if args.preview else args.site
    if not tools.docker.container(site):
        raise UserError(f'{args.preview} does not run' if args.preview else f'{site.name} was never started')
    tools.docker.follow_logs(site, args.follow)


def cmd_build(tools, args):
    site = one_preview(tools, args.site, args.preview) if args.preview else args.site
    logs = sorted(site.logs.glob('*.log'))
    chosen = [f for f in logs if args.release in (None, f.stem)]
    if not chosen:
        raise UserError(f'no log for that release. Kept: {", ".join(f.stem for f in logs) or "none"}')
    print(f'--- {chosen[-1].stem}\n{chosen[-1].read_text(encoding="utf8")}')


def cmd_rollback(tools, args):
    with lock(args.site):
        tools.deployer.put_back(args.site, args.release, args.force)
    print('The next merged pull request puts the site back on the latest version of its branch.')


def cmd_redeploy(tools, args):
    print('Building. The site stays online meanwhile.', flush=True)
    with lock(args.site):
        return outcome(tools.branch(args.site).redeploy())


def one_preview(tools, site, name):
    found = {p.key_name: p for p in previews.existing(tools.config, site)} if site.has_previews else {}
    if name not in found:
        raise UserError(f'{site.name} has no preview named {name}. Now: {", ".join(found) or "none"}')
    return found[name]


def cmd_previews(tools, args):
    site, mine = args.site, tools.previews(args.site)
    if not site.has_previews:
        raise UserError(f'{site.name} has no preview: turn them on in {tools.config.file}. How: engine/README.md, "Previews"')
    if args.action is None:
        print(status.previews(dashboard.previews_of(tools.config, site, tools.docker), site.name))
        for path in site.previews['contexts']:
            print(f'They may read {printable(path)}, on this server. To take it back: sites previews {site.name} forbid {shlex.quote(path)}')
        return
    if args.action == 'allow':
        return allow_folder(tools, site, args.name, args.yes)
    if args.action == 'forbid':
        return forbid_folder(tools, site, args.name)
    if args.action == 'redeploy':
        if args.name:
            one_preview(tools, site, args.name)
        with lock(site.shared):
            mine.again(args.name)
        print('It is built again within a minute.' if args.name else 'They are built again, one after the other, within a minute.')
        return
    with lock(site.shared):
        if args.action == 'new-password':
            previews.new_password(site)
            mine.connect()
        found = previews.access(site)
    print(f'user      {previews.USER}\npassword  {found.password}\nFor every preview of {site.name}. To change it: sites previews {site.name} new-password')


def allow_folder(tools, site, given, yes):
    """Lets the previews of a site read one folder of this server that its compose.yml names. Without a folder: those it names, and what is said of each."""
    found, says = tools.docker.outside(site)
    never = [*site.own_folders, *filter(None, tools.docker.places())]
    if not given:
        print(f'{site.name} reads these folders of this server, outside of its repo:' if found
              else f'The compose.yml of {site.name} reads no folder of this server outside of its repo.')
        for path in found:
            print(f'  {printable(path)}\n    {said_of(site, path, never)}')
        return 0
    path = os.path.realpath(given) if given.startswith('/') else ''
    if path not in found:
        raise UserError(f'the compose.yml of {site.name} does not read the folder {given}. Those it reads: sites previews {site.name} allow')
    try:
        inside = outside.look(path, never)
    except outside.Closed as e:
        raise UserError(f'{path} stays {closed(e, path)}') from None
    kinds = ', '.join(f'{count} {printable(end)}' for end, count in inside.kinds) or 'it is empty'
    names = [printable(name) for name in inside.top[:20]] + ([f'and {len(inside.top) - 20} more'] if len(inside.top) > 20 else [])
    print(f'{printable(path)}\n  {inside.files} files, {backup.size(inside.size)}: {kinds}\n  {", ".join(names)}\n'
          f'Code that nobody has reviewed, from whoever can push a branch to {site.repo_name}, will be able to read all of it, and all that is put there later.', flush=True)
    if not agreed(yes, 'Type yes to allow it: ', 'yes'):
        return 1
    with lock(site.shared):
        config = previews.set_folders(tools.config, site.name, lambda now: [*now, *([] if path in now else [path])])
        previews.Previews(config, tools.deployer, config.site(site.name)).again()
    print(f'Allowed. The previews of {site.name} are built again within a minute. To take it back: sites previews {site.name} forbid {shlex.quote(path)}')
    known = envfiles.names(site.shared.runtime_env)
    for name in (name for name, place in says.items() if place in found[path] and name not in known):
        print(f'{name}={says[name]} tells the app where this folder is, and previews get no variable from compose.yml: '
              f'write that line with sites env {site.name} edit --previews')
    return 0


def said_of(site, path, never):
    try:
        files = outside.look(path, never).files
    except outside.Closed as e:
        return closed(e, path)
    if path in site.previews['contexts']:
        return f'its previews may read it ({files} files)'
    return f'closed to its previews. To let them read it: sites previews {site.name} allow {shlex.quote(path)}'


def closed(e, path):
    """For the terminal of root: the reason, the place, and what to type."""
    return printable(f'closed to previews: {e}{f" ({e.where})" if e.where != path else ""}{f". To correct it: {e.fix}" if e.fix else ""}')


def forbid_folder(tools, site, given):
    """At once: the previews that read it leave, and the timer makes again those that can do without it."""
    now = site.previews['contexts']
    gone = {given, os.path.realpath(given)} & {*now} if given else set()
    if not gone:
        raise UserError(f'the previews of {site.name} were not allowed to read {given or "this"}. What they may read: {", ".join(now) or "nothing outside of the repo"}')
    config = previews.set_folders(tools.config, site.name, lambda now: [path for path in now if path not in gone])  # first: a build that waits must not start
    print(f'Closed. The previews of {site.name} that read it leave now.', flush=True)
    try:
        with lock(site.shared):
            previews.Previews(config, tools.deployer, config.site(site.name)).leave_closed(previews.keys(site.shared))
    except UserError:  # the timer looks at each of them before anything else
        print('One is being built: they leave within a minute of its end.')
    return 0


def agreed(yes, question, word):
    if yes:
        return True
    if not sys.stdin.isatty():
        print('Nothing was done: add --yes to do it.')
        return False
    if input(question).strip() != word:
        print('Nothing was done.')
        return False
    return True


def env_of_previews(tools, site):
    """Like `env edit`, for the files that all the previews of a site read. They are built again one after the other, by their timer."""
    if not site.has_previews:
        raise UserError(f'{site.name} has no preview: turn them on first. How: engine/README.md, "Previews"')
    with lock(site.shared):
        previews.offer(site)
        changed = envfiles.change(site.shared, lambda build_changed: True, lambda: None)
        if changed:
            tools.previews(site).again()
    print('Saved. The previews are built again within a minute.' if changed else 'Nothing changed.')
    same = previews.copied(site)
    if same:
        print(f'LOOK: {", ".join(same)} {"has" if len(same) == 1 else "have"} the value of production. Whoever can push a branch to {site.repo_name} can read it from a preview.')
    tools.deployer.report()


def cmd_env(tools, args):
    site = args.site
    if args.action and args.previews:
        needs_editor()
        return env_of_previews(tools, site)
    if args.previews:
        print('Read when a preview starts:', ', '.join(envfiles.names(site.shared.runtime_env)) or 'none')
        print('Read while a preview is built:', ', '.join(envfiles.names(site.shared.build_env)) or 'none')
        print('Waiting for a value:', ', '.join(previews.missing(site)) or 'none')
        return 0
    if args.action is None:
        print('Read when the app starts (runtime.env):', ', '.join(envfiles.names(site.runtime_env)) or 'none')
        print('Read while it is built (build.env):', ', '.join(envfiles.names(site.build_env)) or 'none')
        return 0
    needs_editor()
    with lock(site):
        if not managed(site):
            envfiles.change(site, lambda build_changed: True, lambda: None)
            print(f'Saved. Used by the first deployment: sites start {site.name}, or sites adopt if it already runs here')
            return 0
        branch = tools.branch(site)

        def apply(build_changed):
            if build_changed:
                print('build.env changed: building again.', flush=True)
                return branch.build(branch.commit_in_service())['status'] == 'ready'
            problem = tools.deployer.restart(site)
            if problem:
                print(f'With the new values: {problem}', flush=True)
            return problem is None

        works = envfiles.change(site, apply, lambda: tools.deployer.restart(site, back=True))
    if works is None:
        print('Nothing changed.')
    elif works:
        print('The new values are in service.')
    else:
        print('The site does not work with the new values: the old ones are back.')
    return 0 if works in (None, True) else 1


def needs_editor():
    if not os.environ.get('EDITOR') and not sys.stdin.isatty():
        raise UserError('no terminal to open the editor in. A script can set EDITOR to a command that changes the file it is given')


def cmd_check(tools, args):
    visitor = check.proxy(tools.config, args.site) if args.local else check.internet()
    problems, counts = check.problems_of(visitor, args.site)
    print(check.summary(counts, problems))
    return 1 if problems else 0


def cmd_accept(tools, args):
    with lock(args.site):
        commit = tools.branch(args.site).accept(args.commit)
    print(f'{commit[:7]} accepted, with everything before it. '
          + ('The branch is checked again within a minute.' if args.site.auto else f'To deploy it: sites redeploy {args.site.name}'))


def cmd_alerts(tools, args):
    config = tools.config
    if args.action is None:
        print(alerts.overview(config))
        return 0
    if args.action == 'edit':
        needs_editor()
        changed = notify.edit(config)
        if changed is None:
            print('Nothing changed.')
            return 0
        alerts.forget(config, changed)
        settings = notify.read(config)
        print(f'Saved. Can send now: {", ".join(settings.ready) or "none"}.')
        for said in settings.missing:
            print(f'{said[0].upper()}{said[1:]}')
        if settings.ready or 'TELEGRAM_TOKEN' in settings.values:
            print('To see that a message arrives: sites alerts test')
        return 0
    settings = notify.read(config)
    if 'TELEGRAM_TOKEN' in settings.values and 'TELEGRAM_CHAT' not in settings.values:
        found = notify.chats(settings.values)
        print('TELEGRAM_CHAT has no value yet. ' + ('These chats wrote to your bot, and a stranger can too: take the number of yours.' if found else
              'Write something to your bot on Telegram, or add it to your group and write /start there. Then the same command again shows the number of the chat.'))
        for number, name in found:
            print(f'  TELEGRAM_CHAT={number}   {name}')
    if not settings.ready:
        raise UserError(f'{"; ".join([*settings.wrong, *settings.missing]) or "no service is set yet"}: sites alerts edit')
    results = notify.deliver(settings.values, dict.fromkeys(settings.ready, alerts.test_message(config)))
    for name, why in results.items():
        print(f'{name}: {f"NOT SENT: {why}" if why else "sent"}')
    for said in (*settings.wrong, *settings.missing):
        print(f'LOOK: {said}')
    alerts.works(config, [name for name, why in results.items() if not why])
    return 1 if any(results.values()) or settings.wrong or settings.missing else 0


# A new site.

def cmd_github(tools, args):
    config = tools.config
    if args.action == 'connect':
        if not args.id:
            raise UserError('which app? sites github connect <App ID> < the-key.pem')
        if sys.stdin.isatty():
            raise UserError(f'give the key of the app without opening it: sites github connect {args.id} < the-key.pem')
        app, about = github.connect(config, args.id, sys.stdin.read(20_000))
        print(f'Connected to the app {about["slug"]}. Its key is in {app.key}: the file you downloaded can go.')
        too_much = sorted(name for name, level in about.get('permissions', {}).items() if level != 'read')
        if too_much:
            print(f'This app may do more than read ({", ".join(too_much)}). This engine never does, but whoever has the key can: '
                  'set "Contents" to read-only and the rest to "No access" on its page.')
    elif not config.app:
        raise UserError('no GitHub App yet. How to make one: engine/README.md, "Connect GitHub once"')
    else:
        app, about = config.app, config.app.about()
    repos = app.repos()
    print(f'{about["slug"]} reads {len(repos)} repo{"s" if len(repos) != 1 else ""}. To add or remove some: {about["html_url"]}/installations/new')
    for name in repos:
        used = [f'{s.name}{" (still with its deploy key)" if s.repo.startswith("git@") else ""}' for s in config.sites.values() if s.repo_name.lower() == name.lower()]
        print(f'  {name}{"   " + ", ".join(used) if used else ""}')


def cmd_new(tools, args):
    branch, domains = args.branch, args.domains
    for word in filter(None, [branch, *domains]):
        address = re.fullmatch(r'https?://([^/]+).*|([^/]+)/', word)
        if address:
            raise UserError(f'{word}: write the domain alone, {address[1] or address[2]}')
    if settings.DOMAIN.fullmatch(branch or ''):  # no branch was given: the one GitHub shows first
        branch, domains = None, [branch, *domains]
    if not domains:
        raise UserError(f'which domain? sites new {args.name} {args.repo} www.example.com')
    proxy.not_the_dashboard(tools.config, domains)
    made = newsite.prepare(tools.config, args.name, args.repo, branch, domains, args.template, args.port, args.subdir)
    config, site = made.config, made.site
    seen = made.found.why[0] if made.found else f'it cannot be read yet ({made.unread})'
    chosen = '' if made.found and made.found.template == made.template else f' --template decides: {made.template}.' if args.template else ' A Next.js app is assumed.'
    print(f'{site.repo_name}, branch {site.branch}: {seen}.{chosen}')
    others = not made.written and not newsite.started(site) and newsite.prepared_with(site) != made.template
    print(f'{site.folder}: ' + (f'{", ".join(made.written)} (template {made.template}, port {site.port})' if made.written else 'already there, nothing changed'))
    if others:
        print(f'  Its files are not those of the template {made.template}. If you did not write them, move this folder away, then type the same command again')
    sitemap = f'the pages of {site.check["sitemap"]}' if site.check['sitemap'] else 'no sitemap'
    print(f'Checked on each new version: {", ".join(site.check["pages"])} and {sitemap}. To change that: "check" of {site.name} in {config.file}')

    left = [f'{w[0].upper()}{w[1:]}' for w in (made.found.why[1:] if made.found else [])]
    if made.key and not made.found:
        left.append(f'Look at the name: {site.repo_name} is private, or it does not exist')
        left.append(f'This key on github.com/{site.repo_name}/settings/keys, without write access:\n     {made.key}')
    elif config.app and not made.found and not config.app.reads(site.repo_name):
        left.append(f'The GitHub App was not given {site.repo_name}. Add it, unless the repo is public: {config.app.about()["html_url"]}/installations/new')
    if not made.found and not args.template:
        left.append('Then the same command again: it looks at the repo, and corrects the template if this is not Next.js')
    waits = [*envfiles.waiting(site.runtime_env), *envfiles.waiting(site.build_env)]
    left.append(f'Variables{f" ({len(waits)} named by .env.example wait for a value)" if waits else ", if the app needs some"}: sites env {site.name} edit')
    if doctor.mode(config) != 'existing':
        left.append(f'{" and ".join([site.domain, *site.aliases])}: {doctor.record(config, doctor.public_addresses())}')
    print('\nBefore the first start:')
    for n, line in enumerate(left, 1):
        print(f'  {n}. {line}')
    print(f'Then: sites start {site.name}')


def cmd_start(tools, args):
    print('Building. A first start takes a few minutes.', flush=True)
    with lock(args.site):
        settings.load(tools.config.file).site(args.site.name)  # it may have waited for the end of `sites remove`
        proxy.check(tools.config, args.site, args.take_over)
        join(tools, args.site)
        code = outcome(tools.branch(args.site).start(args.take_over))
    if code:
        print(f'Why: sites build {args.site.name}')
        return code
    if doctor.mode(tools.config) == 'direct':
        print('Waiting for the certificate, a minute at most.', flush=True)
        for domain, why in doctor.wait_for_certificates(tools.config, args.site).items():
            print(f'{domain}: {why}. Visitors see a warning. Once it points to this server: {doctor.asks_again(tools.config)}')
    if args.site.auto:
        print('Merged pull requests are now deployed by themselves.')
    else:
        print(f'Merged pull requests wait for: sites redeploy {args.site.name} (auto is false)')
    return code


def cmd_adopt(tools, args):
    with lock(args.site):
        replaced = adopt.adopt(tools.config, tools.deployer, tools.branch(args.site), args.commit)
    print(f'{args.site.name} is now managed by this engine. Its container was not touched.')
    for f in replaced:
        print(f'  {f} is replaced, a copy is in {f}{proxy.ASIDE}')
    print(f'Its container is replaced at the next deployment. To see that now, while you watch: sites redeploy {args.site.name}')


def join(tools, site):
    if not tools.docker.join(site, tools.config.proxy_container):
        raise UserError(f'the proxy ({tools.config.proxy_container}) does not run: see engine/README.md, "The proxy"')


def cmd_connect(tools, args):
    """Only sites that are started: `sites start` writes the routes of a new one once it runs, so nobody is sent to a
    container that is not there yet."""
    if args.site and not managed(args.site):
        raise UserError(f'{args.site.name} was never started: sites start {args.site.name}')
    for site in [args.site] if args.site else filter(managed, tools.config.sites.values()):
        proxy.put(tools.config, site)
        join(tools, site)
        if site.has_previews:
            try:
                with lock(site.shared):
                    tools.previews(site).connect()
            except UserError:  # the next site must have its route too
                print(f'{site.name}: its previews are being built, their routes are written again right after')
        print(f'{site.name}: route and network are in place')


def cmd_remove(tools, args):
    site = args.site
    print(removal.question(site), flush=True)
    if not agreed(args.yes, f'Type {site.name} to go on: ', site.name):
        return 1
    print(removal.remove(tools.config, tools.deployer, site))
    return 0


# This server, and the next one.

def cmd_doctor(tools, args):
    """Without `tools`: it must answer when the config does not load."""
    problems, skipped = doctor.examine(tools.docker if tools else Docker(), tools and tools.config.file)
    print(doctor.text(problems, skipped))
    return 1 if problems else 0


def cmd_export(tools, args):
    """Only the text for the other server goes to the standard output. What is not in it is said next to it."""
    document = move.export(tools.config)
    print(json.dumps(document, indent=2, ensure_ascii=False))
    for name, site in document['sites'].items():
        for f in site['left']:
            print(f'Not in it, copy it yourself if the site needs it: {tools.config.site(name).folder / f}', file=sys.stderr)
    print('No value of an env file is in it, only their names.', file=sys.stderr)


def cmd_import(tools, args):
    if sys.stdin.isatty():
        raise UserError('give it what the other server wrote: sites import < sites.json')
    try:
        document = json.load(sys.stdin)
    except ValueError:
        raise UserError('this was not written by `sites export`. Nothing was changed') from None
    config, added, here = move.bring(settings.load(tools.config.file), document)  # as it is now: the other server took its time
    if here:
        print(f'Already here, left as they are: {", ".join(here)}')
    if not added:
        print('No site was added.')
        return
    sites = [config.site(name) for name in added]
    print(f'Added: {", ".join(added)}. Nothing was started.\n\nBefore the first start:')
    left = []
    if not config.app and any(s.repo.startswith('https:') for s in sites):
        left.append('The repos that are not public: a new key for your GitHub App, on its page, then: sites github connect <App ID> < the-key.pem')
    for site in sites:
        key = newsite.deploy_key(site)
        if key:
            left.append(f'This key on github.com/{site.repo_name}/settings/keys, without write access:\n     {key}')
    waits = [s.name for s in sites if envfiles.waiting(s.runtime_env) or envfiles.waiting(s.build_env)]
    if waits:
        left.append(f'The values of the variables of {", ".join(waits)}. How to copy them without leaving one on the way: engine/README.md, "Move to another server". '
                    f'By hand: sites env {waits[0]} edit')
    left += [f'{site.folder / f} of the other server, if the site needs it' for site in sites for f in document['sites'][site.name]['left']]
    left += [move.folders_left(site.name) for site in sites if move.arriving(document['sites'][site.name]['settings']) != document['sites'][site.name]['settings']]
    for n, line in enumerate(left, 1):
        print(f'  {n}. {line}')
    print('Then, one after the other:')
    for site in sites:
        print(f'  sites start {site.name} && sites check {site.name} --local')
    print('Once they work here, move their domains.')


# What this server would lose.

def hung_up(signum, frame):
    signal.signal(signum, signal.SIG_IGN)  # it is often said twice, and the way out is not to be cut
    stop(signum, frame)


def cut_well():
    """A terminal that closes is like a shutdown: what is on the disk in clear is removed on the way out."""
    if signal.getsignal(signal.SIGHUP) == signal.SIG_DFL:
        signal.signal(signal.SIGHUP, hung_up)


def cmd_backup(tools, args):
    config = tools.config
    if args.action == 'key':
        return key_of_backups(config)
    if args.action == 'list':
        found = backup.existing(config)
        for f in found:
            print(f'{restore.when(releases.time_of(backup.FILE.fullmatch(f.name)[1]))}  {backup.size(f.stat().st_size):>9}  {f}')
        print('\n'.join(f'To look at: {what}. {do}' for what, do in backup.attention(config)) if found else 'No backup here yet: sites backup')
        return 0
    cut_well()
    if not args.timer:
        os.nice(10)
    try:
        if args.timer and not config.backups['auto']:
            if config.backups_folder.is_dir():
                with backup.one_at_a_time(config):  # nothing in clear stays after a backup or a restore that was cut
                    pass
            return 0
        done, sent, problem = backup.backup(config, tools.docker)
    except backup.Busy as e:
        print(e, flush=True)
        return 0 if args.timer else 1
    if done:
        print(f'{done["file"]}: {done["files"]} files, {backup.size(done["bytes"])}{", sent" if sent else ""}')
        for line in [*done['look'], *done['changed']]:
            print(f'  {line}')
        if sent is None and not args.timer:
            print('It is on this server only: a dead disk takes it too. How to send it elsewhere: engine/README.md, "Backups"')
    return 1 if problem else 0


def key_of_backups(config):
    if sys.stdin.isatty():
        raise UserError('give it the public half of a key that you made on your computer: sites backup key < backup-key.asc. How: engine/README.md, "Backups"')
    try:
        text = sys.stdin.read(100_000)
        text.encode('utf8')
    except UnicodeError:
        raise UserError('that is not text. On your computer: gpg --armor --export NAME') from None
    (mark, name, ends), old = backup.set_key(config, text)
    print(f'The next backups are made for the key {name}\n  {mark}\nThe same letters must show on your computer: gpg --fingerprint {mark[-16:]}')
    if ends:
        print(f'It ends on {restore.when(ends)[:10]}: no backup can be made after that.')
    if old and old[0] != mark:
        print(f'The backups made before still need the private half of the key {old[1]} ({old[0][-16:]}): keep it.')
    print('Now: sites backup' if config.backups['auto'] else f'Now: sites backup. Then, for one every night: "backups": {{"auto": true}} in {config.file}')
    return 0


def cmd_restore(tools, args):
    file = pathlib.Path(args.file).absolute()
    if not file.is_file():
        raise UserError(f'{file} does not exist')
    cut_well()
    by_hand = sys.stdin.isatty()
    if by_hand:
        print('On the computer that has the private key, with this file on it:\n'
              f'  gpg --show-session-key -o /dev/null --decrypt {shlex.quote(file.name)}\n'
              'It asks for the password of your key, reads the whole file, and says: session key. That line opens this file and no other.', flush=True)
        key = getpass.getpass('Paste it here (it does not show): ')
    else:
        key = sys.stdin.read(20_000)

    def ask(text):
        print(f'\n{text}\n', flush=True)
        if args.yes:
            return True
        if not by_hand:
            print('Nothing was done: add --yes to do it.')
            return False
        return input('Go on? [y/N] ').strip().lower() in ('y', 'yes')
    print('Opening it.', flush=True)
    left = restore.Restore(tools.config, tools.deployer, file, args.sites, args.replace).run(key, ask)
    if left is None:
        print('Nothing was changed.')
        return 1
    print(left)
    Tools(settings.load(tools.config.file), tools.docker).deployer.report()
    return 0


# Run by the timers.

def poll_previews(tools, site):
    if site.has_previews or previews.keys(site.shared):
        with lock(site.shared, wait=5):
            tools.previews(site).poll()


def poll_production(tools, site):
    if site.auto:
        with lock(site, wait=5):
            tools.branch(site).poll()
    elif State(site).get('restoring'):
        with lock(site, wait=5):
            tools.deployer.settle(site)


def cmd_poll(tools, args):
    """Every site in turn: a problem with one never stops the others. Previews have a timer of their own, so production never waits for them."""
    code, poll = 0, poll_previews if args.previews else poll_production
    before = alerts.of_sites(tools.config)
    for site in tools.config.sites.values():
        try:
            poll(tools, site)
        except UserError as e:  # someone is working on this site: next minute
            print(e, flush=True)
        except Exception as e:  # noqa: BLE001
            print(f'{site.name}: {type(e).__name__}: {e}', flush=True)
            code = 1
    for site, name in previews.orphans(tools.config) if args.previews else ():
        previews.remove(tools.config, tools.docker, settings.Shared(tools.config, settings.Place(tools.config, site)), name)
    if alerts.of_sites(tools.config) != before:
        alerts.soon(tools.config)
    return code


def cmd_report(tools, args):
    try:
        dashboard.write(tools.config, tools.docker)
        joined, problem = tools.docker.joined(tools.config.proxy_container), None  # asked once for all the sites: this runs every minute
        for site in filter(managed, tools.config.sites.values()):  # a proxy that was made again has left their networks
            for one in (site, *previews.existing(tools.config, site)[:1]) if site.has_previews else (site,):  # one network for all the previews
                if one.network not in joined:
                    try:
                        tools.docker.join(one, tools.config.proxy_container)
                    except CommandFailed as e:  # the visitors of the next sites wait for theirs
                        problem = e
        for network in tools.config.proxy_networks:
            if network in joined:
                continue
            try:
                tools.docker.connect(network, tools.config.proxy_container)
            except CommandFailed as e:  # it left with its container: the sites do not depend on it
                print(f'proxy.networks: {e}', flush=True)
        if problem:
            raise problem
    finally:
        alerts.tell(tools.config)  # also when Docker does not answer: that is when it is needed. No lock of a site is held here
    try:
        dashboard.write_repos(tools.config)  # last: GitHub may take its time to answer
    except CommandFailed as e:
        print(f'the list of repos stays as it was: {e}', flush=True)


def cmd_requests(tools, args):
    """Without an id: what waits in the folder of the dashboard. With one: a request that was read, and is done now. "logs": the logs that a
    page shows, until none does."""
    applogs.follow(tools) if args.id == 'logs' else requests.act(tools, args.id) if args.id else requests.watch(tools)


def version():
    """The one of package.json, which install.sh writes next to the code."""
    try:
        return (pathlib.Path(__file__).resolve().parent.parent / 'version').read_text(encoding='utf8').strip() or 'unknown'
    except OSError:
        return 'unknown'


def parser():
    p = argparse.ArgumentParser(prog='sites', description='GHZ Deploy: websites from GitHub, on this server. To deploy: merge a pull request.')
    p.add_argument('--version', action='version', version=f'GHZ Deploy {version()}')
    commands = p.add_subparsers(dest='command', metavar='command')

    def add(name, run, text, site=True):
        c = commands.add_parser(name, help=text, description=text)
        c.set_defaults(run=run)
        if site:
            c.add_argument('site', nargs='?' if site == 'optional' else None)
        return c

    add('status', cmd_status, 'every site, and what needs attention (the default)', site=False).add_argument('--json', action='store_true')
    add('deploys', cmd_deploys, 'the releases of a site')
    c = add('logs', cmd_logs, 'what the app writes')
    c.add_argument('-f', '--follow', action='store_true')
    c.add_argument('--preview', metavar='NAME', help='of this preview: pr-12, or a branch')
    c = add('build', cmd_build, 'the build log of a release, the last one by default')
    c.add_argument('release', nargs='?')
    c.add_argument('--preview', metavar='NAME', help='of this preview: pr-12, or a branch')
    c = add('rollback', cmd_rollback, 'put an older release back, the one before by default')
    c.add_argument('release', nargs='?')
    c.add_argument('--force', action='store_true', help='even if the page checks fail on it')
    add('redeploy', cmd_redeploy, 'build again, or try a failed merge again, or take the merges that wait (auto: false)')
    c = add('env', cmd_env, 'the names of the variables; "edit" changes and applies them')
    c.add_argument('action', nargs='?', choices=['edit'])
    c.add_argument('--previews', action='store_true', help='those of the previews, which never get the values of production')
    c = add('previews', cmd_previews, 'the versions of open pull requests and branches, their addresses and their password')
    c.add_argument('action', nargs='?', choices=['password', 'new-password', 'redeploy', 'allow', 'forbid'])
    c.add_argument('name', nargs='?', help='redeploy: which one to build again, pr-12 or a branch, all of them without it. '
                                           'allow, forbid: a folder of this server that its compose.yml reads')
    c.add_argument('--yes', action='store_true', help='allow: do not ask')
    add('check', cmd_check, 'check every page from the Internet').add_argument('--local', action='store_true', help='through the proxy only, without DNS')
    add('accept', cmd_accept, 'allow a refused commit, after reading it').add_argument('commit')
    add('alerts', cmd_alerts, 'where messages go when something fails; "edit" sets it, "test" sends one', site=False).add_argument('action', nargs='?', choices=['edit', 'test'])
    c = add('github', cmd_github, 'the repos this server may read; "connect" gives it a GitHub App', site=False)
    c.add_argument('action', nargs='?', choices=['connect'])
    c.add_argument('id', nargs='?', help='the App ID. The key comes from the standard input: < the-key.pem')
    c = add('new', cmd_new, 'prepare a site, without starting it', site=False)
    c.add_argument('name')
    c.add_argument('repo', help='me/my-site, or its address: git@github.com:me/my-site.git uses a deploy key')
    c.add_argument('branch', nargs='?', help='may be left out: then the one GitHub shows first')
    c.add_argument('domains', nargs='*', help='the main domain, then those that redirect to it')
    c.add_argument('--template', help=f'{", ".join(newsite.templates())}. Without it, the files of the repo say which one')
    c.add_argument('--port', type=int, help='the port the app listens on')
    c.add_argument('--subdir', help='the folder of the repo that holds the site, when it is not the root')
    add('start', cmd_start, 'first start of a prepared site').add_argument(
        '--take-over', action='store_true', help='replace the routes that already send its visitors somewhere else on this server, once it works')
    add('adopt', cmd_adopt, 'take charge of a site that already runs here, without stopping it').add_argument('commit', help='the commit that runs now')
    add('connect', cmd_connect, 'write the routes again after a change in the config', site='optional')
    add('remove', cmd_remove, 'take a site away from this server. Its data stays, and it says how to erase it').add_argument('--yes', action='store_true', help='do not ask')
    add('doctor', cmd_doctor, 'what is wrong on this server, and what to type', site=False)
    add('export', cmd_export, 'the sites of this server as text, without a secret, for "import" on another one', site=False)
    add('import', cmd_import, 'add the sites of another server, without starting them: < sites.json', site=False)
    c = add('backup', cmd_backup, 'one encrypted file with what this server would lose; "key" and "list"', site=False)
    c.add_argument('action', nargs='?', choices=['key', 'list'], help='key: the public key they are made for, from the standard input. list: those that are here')
    c.add_argument('--timer', action='store_true', help='as sites-backup.timer does: nothing unless backups.auto is true')
    c = add('restore', cmd_restore, 'put back what a backup holds. It says what it would do, and asks', site=False)
    c.add_argument('file')
    c.add_argument('sites', nargs='*', help='only these. Without a name: every site that is not here yet, and everything else aside')
    c.add_argument('--replace', action='store_true', help='also when a site is here: its data is replaced by the one of the backup')
    c.add_argument('--yes', action='store_true', help='do not ask')
    add('poll', cmd_poll, 'look for new merges now (the timer does it every minute)', site=False).add_argument(
        '--previews', action='store_true', help='look at the previews instead (sites-previews.timer does it every minute)')
    add('report', cmd_report, 'write the data of the dashboard and send the alerts now (the timer does it every minute)', site=False)
    add('requests', cmd_requests, 'do what was asked on the dashboard (systemd does it at once)', site=False).add_argument('id', nargs='?')
    return p


def stop(signum, frame):
    """systemd or a shutdown: leave through the normal way out, so an unfinished deployment is undone."""
    raise SystemExit(128 + signum)


def main(argv=None, tools=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser().parse_args(argv or ['status'])
    try:
        if not tools:
            if os.geteuid():
                raise UserError('run it as root: sudo sites ...')
            os.umask(0o022)
            signal.signal(signal.SIGTERM, stop)
            if args.run is cmd_doctor:
                return cmd_doctor(None, args)
            tools = Tools(settings.load())
        if getattr(args, 'site', None):
            args.site = tools.config.site(args.site)
        return args.run(tools, args) or 0
    except (UserError, StepFailed, CommandFailed) as e:
        print(f'sites: {printable(str(e))}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
