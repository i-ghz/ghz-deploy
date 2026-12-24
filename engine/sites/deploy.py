"""One deployment, from a commit to a live site, and the way back when something is wrong.

    build next to the site in service      visitors see nothing
    try the new version aside              its own container, every page checked, still nobody on it
    put it in service                      a few seconds, during which the proxy makes requests wait
    check again through the proxy          anything wrong: the release before comes back

With `copies` or `sideBySide`, the second step starts the containers that will serve, and the third only sends visitors to them:
nobody waits, and the previous version runs until its last requests are over.

Whatever stops a deployment, an error, a timeout, Ctrl+C or a shutdown, the release before stays or comes back.
"""
import contextlib
import os
import shutil
import signal
import time
import traceback

from . import applogs, check, dashboard, envfiles, events, logs, proxy, releases, times
from .errors import StepFailed, UserError
from .shell import CommandFailed, printable, run
from .store import State


@contextlib.contextmanager
def step(log, title, reason):
    """A step of the deployment. If a command fails in it, `reason` is what the person is told."""
    say(log, f'\n== {title}')
    start = time.monotonic()
    try:
        yield
    except CommandFailed as e:
        say(log, e.output)
        raise StepFailed(reason) from e
    except UserError as e:
        raise StepFailed(str(e)) from e
    finally:
        say(log, times.took(title, time.monotonic() - start))


def say(log, text):
    """A full disk must not stop the way back: a line that cannot be written is dropped. A rollback has no log."""
    if not log:
        return
    with contextlib.suppress(OSError):
        log.write(text.rstrip() + '\n')
        log.flush()


@contextlib.contextmanager
def uninterrupted():
    """The way back is never cut short: a second Ctrl+C or a shutdown waits for its end."""
    before = {s: signal.signal(s, signal.SIG_IGN) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


ROOM = 3 * 1024 ** 3  # free disk space needed to start a build
SETTLE = 2            # seconds left to the app to write its errors after the checks
RELOAD = 5            # seconds the proxy needs to read a route that changed (Traefik waits 2 between two readings)
DRAIN = 30            # seconds left to the requests in progress on the previous version. Then it is told to stop, and has 30 more


class Deployer:
    def __init__(self, config, docker, visitors=check):
        self.config, self.docker, self.visitors = config, docker, visitors

    # Going forward.

    def release(self, site, repo, commit, take_over=False):
        """Build a commit and put it in service. Returns its history entry, `ready` or `failed`.

        take_over: the first start of a site this server already shows, through route files the engine did not write."""
        self.settle(site)
        state, title = State(site), repo.title(commit)
        release, at = releases.new_id({h['id'] for h in state.history()})
        facts = dict(commit=commit, title=title or None, pr=site.pull_request or releases.pull_request(title, repo.is_merge(commit)), branch=site.branch, author=repo.author(commit) or None)
        entry = dict(id=release, at=at, status='failed', seconds=None, **facts, reason=None)
        before = self.docker.container(site)
        shutil.rmtree(site.state / 'work', ignore_errors=True)  # left by a deployment that was killed, or a power cut
        work = site.state / 'work' / release
        work.mkdir(mode=0o700, parents=True)
        try:
            stopped = self._release(site, repo, commit, release, work, entry, before, take_over)
        finally:  # even when the disk is too full to write how it ended: settle() finishes that later
            with contextlib.suppress(OSError):
                state.set_building(None)
            shutil.rmtree(work, ignore_errors=True)
        if entry['status'] == 'ready' and state.get('beside') is not None:
            self.report()  # it is in service: said before the wait
            self._clean(site, wait=DRAIN if before else 0)
        self.tidy(site, None if entry['status'] == 'ready' else release)
        self.report()
        events.finished(site, entry)
        if stopped:
            raise stopped
        return entry

    def _release(self, site, repo, commit, release, work, entry, before, take_over):
        """Fills `entry` and writes it in the history. Returns the Ctrl+C or the shutdown that stopped it, or None."""
        state, at = State(site), entry['at']
        secrets = envfiles.values(site)
        live = logs.Live(work / 'build.log', site.logs / f'{release}.log', lambda: secrets | envfiles.values(site))
        live.show()  # the log exists before anyone is told that this release is being built
        state.set_building(dict(id=release, since=at, **{k: entry[k] for k in ('commit', 'title', 'pr', 'branch', 'author')}))
        self.report()
        stopped = None
        with open(work / 'build.log', 'w', encoding='utf8', errors='replace') as log, live:
            undo = []  # what the switch changed: functions that put it back, the last one first
            try:
                self._go(site, repo, commit, entry, work, log, before, undo, take_over)
                entry['status'] = 'ready'
            except BaseException as e:  # noqa: BLE001 - Ctrl+C and a shutdown must also put the old version back
                stopped = e if not isinstance(e, Exception) else None
                entry['reason'] = str(e) if isinstance(e, StepFailed) else f'stopped before the end ({type(e).__name__})'
                if not isinstance(e, StepFailed):
                    say(log, ''.join(traceback.format_exception(type(e), e, e.__traceback__)))
                if undo:
                    entry['reason'] += self._back(site, undo, log, before, check_pages=not stopped)
            entry['seconds'] = max(0, round((time.time() * 1000 - at) / 1000))
            with contextlib.suppress(Exception):
                say(log, times.summary(logs.read(work / 'build.log')))
            if entry['reason']:  # last: the end of a log is what a person reads first
                say(log, f'\nFAILED: {entry["reason"]}')
        secrets |= envfiles.values(site)
        if entry['reason']:
            entry['reason'] = logs.clean(entry['reason'], secrets)
        try:
            logs.publish(logs.read(work / 'build.log'), site.logs / f'{release}.log', secrets)
        except OSError as e:
            print(f'{site.name}: the build log could not be written: {e}', flush=True)
        state.add(entry)
        state.update(switching=None, **({'broken': None} if entry['status'] == 'ready' else {}))
        return stopped

    def _go(self, site, repo, commit, entry, work, log, before, undo, take_over):
        source, release = work / 'source', entry['id']
        say(log, f'{site.name} {release}, commit {commit[:7]} {repo.title(commit)}')
        more = 2 if site.access else 0  # GB. A build of a preview leaves enough for one of production
        if min(shutil.disk_usage(work).free, self.docker.room()) < ROOM + more * 1024 ** 3:
            raise StepFailed(f'less than {3 + more} GB free on the disk')
        if site.side_by_side:
            with step(log, 'look for room for two versions', 'compose.yml could not be read'):
                self._room(site, release)
        if site.access:
            with step(log, 'look for room next to production', 'compose.yml could not be read'):
                self.docker.fits_next_to_production(site, release)
        with step(log, 'read the routes of the proxy', 'the routes of the proxy could not be read'):
            proxy.check(self.config, site, take_over)
        with step(log, 'copy the commit', 'the files of the commit could not be read'):
            repo.export(commit, source, site.ignore)
        context = (source / site.subdir).resolve()
        if not context.is_dir() or not context.is_relative_to(source.resolve()):
            raise StepFailed(f'the repo has no folder {site.subdir}')
        with step(log, 'build', 'the build failed'):
            self._build(site, release, context, log, source)
        with step(log, 'try it aside', 'the new version did not start'):
            names = self._beside(site, release, undo, log)
            if not names:
                self._try(site, release, log)
        hook = site.folder / 'before-switch'
        if hook.exists():
            with step(log, 'before-switch', 'the before-switch script failed'):
                run([str(hook)], log=log, timeout=600)
        with step(log, 'put it in service', 'the new version did not start in service'):
            State(site).update(switching=dict(entry, before=before and before['release']))
            if not names:
                undo.append(lambda: self.docker.up(site, before['release'], log) if before else self.docker.down(site, log))
                # A site that comes from a backup has a history, and nothing that runs: its other services must start too.
                with self._heard(site, log, [site.container]):
                    self.docker.up(site, release, log, first=not before or not releases.ready(State(site).history()))
            routes_back = proxy.put(self.config, site, take_over, names)
            if routes_back:
                undo.append(routes_back)
                say(log, 'the routes of the proxy changed')
                self._read(site) if names else time.sleep(RELOAD)
        with step(log, 'check through the proxy', 'the site could not be checked through the proxy'):
            with self._heard(site, log, proxy.serving(site)):
                self._check(site, log, 'in service', check.proxy(self.config, site), proxy.serving(site), redirects=True)

    @contextlib.contextmanager
    def _heard(self, site, log, names):
        """When what is inside fails, what these containers wrote goes in the log. They are removed right after, and it often says why.
        They may have values that no env file has: hidden here, as in the log of an app (applogs.py)."""
        try:
            yield
        except (CommandFailed, StepFailed):
            for name in names:
                with contextlib.suppress(Exception):
                    said = logs.clean(self.docker.logs(name), applogs.values_of(site, self.docker.look([name]).values()))
                    say(log, f'\n-- what {name if len(names) > 1 else "the new version"} wrote\n{said}')
            raise

    def _build(self, site, release, context, log, clone):
        state, revision = State(site), envfiles.build_revision(site)
        changed = (state.get('built_with') or '') != revision
        if changed:
            say(log, 'build.env is not the one of the last build: the site is compiled again')
            # Until this ends well, nobody knows which values the cache holds: the next build does not trust it either.
            state.update(built_with='?')
        self.docker.build(site, release, context, log, revision, changed, clone)
        if changed:
            state.update(built_with=revision)

    def _try(self, site, release, log):
        since = check.now()
        try:
            with self._heard(site, log, [site.trial]):
                if not self.docker.start_trial(site, release, log):
                    return say(log, 'skipped: this site writes in a volume or has several services, so two versions cannot run at once')
                self._check(site, log, 'aside', check.container(self.docker, site, site.trial), [site.trial], redirects=False, since=since)
        finally:
            self.docker.stop_trial(site, log)

    def _room(self, site, release):
        """Names of the containers this release would start next to those in service, or None. Refuses when they do not fit."""
        names = self.docker.beside(site, release)
        if names:
            self.docker.fits(site, names, release)
        return names

    def _beside(self, site, release, undo, log=None, check_pages=True):
        """Start a release next to the one in service, in the containers it will keep, and check each of them: visitors see nothing
        yet. Returns their names, or None when this site is replaced in place."""
        names = self._room(site, release)
        if not names:
            if site.side_by_side:
                say(log, 'one container, replaced in place: this site writes in a volume, has several services, or needs a port or an address of its own')
            return None
        State(site).update(beside=proxy.read(site))
        undo.append(lambda: self._return(site, log))
        since = check.now()
        with self._heard(site, log, names):
            self.docker.start_beside(site, names, release, log)
            for name in names if check_pages else []:
                say(log, name)
                self._check(site, log, 'aside', check.container(self.docker, site, name), [name], redirects=False, since=since)
        return names

    def _read(self, site):
        """Wait until the proxy says that it has read the route. It keeps the old ones, in silence, as long as any file of its folder
        is wrong: the pages would answer well, from containers that are about to stop."""
        for _ in range(20):
            if self.visitors.group(check.proxy(self.config), site) == proxy.letter(site):
                return
            time.sleep(RELOAD / 5)
        raise StepFailed(f'the proxy did not read {site.route}: look for a file it refuses in its log (docker logs {self.config.proxy_container})')

    def _clean(self, site, log=None, wait=0):
        """Stop the containers visitors are no longer sent to, once the proxy says so. A problem here changes nothing for
        visitors, so it fails nothing: the mark stays, and settle() tries again. Ctrl+C waits for the end: the new version is
        in service, and must not be told as stopped (`sites env edit` would write the old values again)."""
        state = State(site)
        if state.get('beside') is None:
            return
        with uninterrupted():
            try:
                self._read(site)
                if wait:
                    print(f'{site.name}: the new version is in service. The one before ends its requests, for {wait} seconds or more', flush=True)
                    time.sleep(wait)
                self.docker.leave(site, log)
                state.update(beside=None)
            except Exception as e:  # noqa: BLE001
                print(f'{site.name}: the containers that no longer serve could not be stopped yet: {e}', flush=True)

    def _check(self, site, log, where, visitor, containers, redirects, since=None):
        since = since or check.now()
        problems, counts = self.visitors.problems_of(visitor, site, redirects)
        time.sleep(SETTLE)
        for container in containers:
            problems += self.visitors.log_errors(self.docker, site, container, since)
        say(log, check.summary(counts, problems))
        if problems:
            more = f' (and {len(problems) - 1} more)' if len(problems) > 1 else ''
            raise StepFailed(f'checked {where}: {problems[0]}{more}')

    # Going back.

    def _back(self, site, undo, log, before, check_pages):
        """Put back what ran before: the routes if they changed, then the release (or nothing, at a first start). It is
        checked like any other. Returns what to add to the reason when that fails too."""
        say(log, '\n== put the previous version back')
        failed = ''
        with uninterrupted():
            for put_back in reversed(undo):
                try:
                    put_back()
                except Exception as e:  # noqa: BLE001
                    say(log, getattr(e, 'output', str(e)))
                    failed = 'THE VERSION BEFORE COULD NOT BE PUT BACK'
            if before and check_pages and not failed:
                if len(undo) > 1:
                    time.sleep(RELOAD)  # its routes came back too
                problem = self._problem(site)
                say(log, problem or 'it works')
                failed = problem and f'THE VERSION BEFORE IS BACK, BUT IT DOES NOT WORK EITHER: {problem}'
            if before and (check_pages or failed):
                self._remember(site, failed)
        return f'. {failed}' if failed else ''

    def _return(self, site, log=None):
        """The way back when two versions run side by side: the one before never stopped, visitors are sent to it again. False when
        there is only one version."""
        route = State(site).get('beside')
        if route is None:
            return False
        proxy.put_back(self.config, site, route)
        self._clean(site, log)
        return True

    def _problem(self, site):
        """What a visitor of the site would see wrong now, or None."""
        try:
            problems, _ = self.visitors.problems_of(check.proxy(self.config, site), site)
        except Exception as e:  # noqa: BLE001 - a check that cannot be made does not say that it works
            return f'it could not be checked ({type(e).__name__}: {e})'
        return problems[0] if problems else None

    def _remember(self, site, problem):
        """Whether what is in service works. The dashboard says it until a check goes well."""
        state = State(site)
        commit = None
        if problem:
            now = self.docker.container(site)
            commit = next((h['commit'] for h in reversed(state.history()) if now and releases.image_of(h) == now['release']), None)
        try:
            state.update(broken=problem and {'commit': commit, 'reason': logs.sentence(problem, envfiles.values(site))})
        except OSError as e:
            print(f'{site.name}: {e}', flush=True)

    def settle(self, site):
        """The end of a deployment that was cut while it went in service, by a power cut or a disk too full to write its line
        in the history. What runs now is checked: it stays, or the release before comes back, and the history says so.
        Which commits are trusted does not change here: the branch is looked at again, and at worst built once more."""
        self.unrestore(site)
        state = State(site)
        cut = state.get('switching')
        if not cut:
            return self._settle_beside(site)
        before, entry = cut['before'], {k: v for k, v in cut.items() if k != 'before'}
        if all(h['id'] != entry['id'] for h in state.history()):
            now, back = self.docker.container(site), None
            entry['reason'] = 'cut while it went in service'
            if now and now['release'] == entry['id']:
                problem = self._finish(site)
                if problem:
                    entry['reason'] += f', and it does not work: {problem}'
                    back = before
                    if not before and not self._return(site):
                        self.docker.down(site)
                else:
                    entry.update(status='ready', reason=None)
                    self._remember(site, None)
            elif not now:
                back = before
            if back:
                entry['reason'] += f'. {self._undo(site, back)}'
            if entry['reason']:
                entry['reason'] = logs.clean(entry['reason'], envfiles.values(site))
            state.add(entry)
            events.finished(site, entry)
        state.update(switching=None)
        self._clean(site)
        self.report()

    def _settle_beside(self, site):
        """The same when no line was promised: a rollback, a change of variables, a deployment cut before its switch, or only the
        containers of the version before that were left to stop."""
        state = State(site)
        if not state.get('beside'):
            return self._clean(site)
        now = self.docker.container(site)
        if not now or not releases.serving(state.history(), now['release']) or self._problem(site):
            print(f'{site.name}: {self._undo(site, "the previous version")}', flush=True)
        self._clean(site)

    def _finish(self, site):
        try:
            if proxy.put(self.config, site):
                time.sleep(RELOAD)
        except (UserError, OSError) as e:
            return str(e)
        return self._problem(site)

    def put_back(self, site, wanted=None, force=False):
        """Rollback: an older release returns to service, without a build."""
        self.settle(site)
        state, now = State(site), self.docker.container(site)
        if not now:
            raise UserError(f'{site.name} was never started')
        history = state.history()
        target = releases.choose(history, now['release'], self.docker.releases(site), wanted)
        self._room(site, target)
        try:
            problem = self._swap(site, target, check_pages=not force)
        except BaseException:  # Ctrl+C, a shutdown
            print(self._undo(site, now['release'], check_pages=False), flush=True)
            raise
        if problem:
            note = self._undo(site, now['release'])
            raise UserError(f'{target} does not work ({problem}): {note}.{"" if force else " To put it back anyway: --force"}')
        found = next(h for h in reversed(history) if h['id'] == target)
        release, at = releases.new_id({h['id'] for h in history})
        entry = dict(found, id=release, at=at, status='restored', seconds=None, release=target)
        state.add(entry)
        self.report()
        events.finished(site, entry)
        self._clean(site, wait=DRAIN)
        return entry

    def restart(self, site, back=False):
        """The release in service, started again with its env file read again. Returns a problem, or None. `back`: the file has its
        old values again."""
        self.settle(site)
        now = self.docker.container(site)
        if not now:
            raise UserError(f'{site.name} was never started')
        if back and self.docker.beside(site, now['release']):
            # The new values were tried next to it: what is in service never stopped, and still has the old ones.
            problem = self._problem(site)
            self._remember(site, problem)
            return problem
        self._room(site, now['release'])
        problem = 'stopped before the end'
        try:
            problem = self._swap(site, now['release'], recreate=True)
        finally:
            if problem:
                with uninterrupted():
                    self._return(site)
        if not problem:
            self._clean(site, wait=DRAIN)
        return problem

    def whole(self, site, release, back=False):
        """Every service of the site, made again from its files: its data was just put back (restore.py). Returns a problem, or None."""
        if proxy.letter(site):
            return self.restart(site, back)
        try:
            self.docker.up(site, release, first=True, recreate=True)
            problem = self._problem(site)
        except (CommandFailed, StepFailed) as e:
            problem = logs.sentence(e, envfiles.values(site))
        self._remember(site, problem)
        return problem

    def unrestore(self, site):
        """`sites restore --replace` failed or was cut, by a power cut too: what was there before has its name again, and is started. What is left
        to undo is seen on the disk, so this can be cut and done again."""
        state = State(site)
        moves = state.get('restoring')
        if not moves:
            return
        for place, new, before in reversed(moves):
            if before and not os.path.lexists(before):
                continue  # it was not moved yet, or it is back
            if os.path.lexists(place) and (before or not os.path.lexists(new)):
                os.rename(place, new if not os.path.lexists(new) else f'{new}-{time.time_ns()}')  # Docker makes a folder that is missing
            if before:
                os.rename(before, place)
        now = self.docker.container(site)
        if proxy.letter(site):
            state.update(restoring=None)  # it never stopped, and restart() settles first: it would come back here
        problem = self.whole(site, now['release'], back=True) if now else None  # before a word is said: the terminal may be closed
        state.update(restoring=None)  # last: the site was stopped, and nothing else says that it must start again
        for _, new, _ in moves:
            shutil.rmtree(new, ignore_errors=True)
        print(f'{site.name}: the restore did not go to the end, and what was there before is back{f". IT DOES NOT WORK: {printable(problem)}" if problem else ""}', flush=True)

    def _swap(self, site, release, recreate=False, check_pages=True):
        """Put a release in service and check it. Returns a problem, or None."""
        try:
            names = self._beside(site, release, [], check_pages=check_pages)
            if names:
                proxy.put(self.config, site, containers=names)
                self._read(site)
            else:
                self.docker.up(site, release, recreate=recreate)
            problem = self._problem(site) if check_pages else None
        except (CommandFailed, StepFailed, UserError) as e:
            problem = logs.sentence(e, envfiles.values(site))
        if problem or check_pages:
            self._remember(site, problem)
        return problem

    def _undo(self, site, release, check_pages=True):
        with uninterrupted():
            try:
                if not self._return(site) and not proxy.letter(site):  # a group never stopped: there is nothing to start
                    self.docker.up(site, release)
                problem = self._problem(site) if check_pages else None
                said = f'{release} IS BACK, BUT IT DOES NOT WORK EITHER: {problem}' if problem else f'{release} is back in service'
            except (CommandFailed, OSError) as e:
                problem = logs.sentence(e, envfiles.values(site))
                said = f'AND {release} COULD NOT BE PUT BACK: {problem}'
            if problem or check_pages:
                self._remember(site, problem)
        return said

    # Afterwards.

    def tidy(self, site, just_failed=None):
        """Remove the images and logs nobody can use any more. A problem here never fails a deployment."""
        try:
            now = self.docker.container(site)
            images, failed = releases.kept(State(site).history(), now and now['release'], site.keep or self.config.keep, self.config.keep_failed_logs)
            for release in self.docker.releases(site):
                if release not in images:
                    with contextlib.suppress(CommandFailed):
                        self.docker.remove_image(site, release)
            for log in site.logs.glob('*.log'):
                if log.stem not in images | failed | {just_failed}:
                    log.unlink()
            self.docker.cap_build_cache(self.config.build_cache)
        except Exception as e:  # noqa: BLE001
            print(f'{site.name}: cleaning up: {e}', flush=True)

    def report(self):
        try:
            dashboard.write(self.config, self.docker)
        except Exception as e:  # noqa: BLE001
            print(f'dashboard data: {type(e).__name__} {e}', flush=True)
