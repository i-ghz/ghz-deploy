"""The link between a site and its branch on GitHub: first start, new merges, a new try, a commit accepted by a person."""
import re
import time

from . import events, releases
from .errors import UserError
from .merges import refusal
from .shell import CommandFailed
from .source import Repo
from .store import State


class Branch:
    def __init__(self, config, deployer, site, repo=None):
        self.site, self.deployer, self.state = site, deployer, State(site)
        self.repo = repo or Repo.of(config, site)

    def start(self, take_over=False):
        """First start: the person vouches for what is on the branch now. Checks start from there. A start that was cut
        before its end leaves a container but no trusted commit: it can be done again."""
        if self.state.get('trusted'):
            raise UserError(f'{self.site.name} is already started. To build it again: sites redeploy {self.site.name}')
        if self.site.settings['docker']['container'] and self.deployer.docker.container(self.site):
            raise UserError(f'{self.site.container} already runs here, started by something else. To go on with it: '
                            f'sites adopt {self.site.name} <the commit that runs now>')
        head = self.repo.fetch()
        entry = self.deployer.release(self.site, self.repo, head, take_over)
        if entry['status'] == 'ready':
            self._settle(trusted=head, handled=head, alert=None)
        return entry

    def _settle(self, **state):
        self.state.update(**state)
        self.deployer.report()

    def poll(self, by_hand=False):
        """Deploy the branch if it moved and everything new on it is a merged pull request. Any error here means that
        merges no longer arrive: it is noted with the time of the first one, and `sites status` says it if it lasts."""
        before = self.state.get('blocked') or {}
        try:
            return self._poll(by_hand)
        except Exception as e:
            self.state.update(blocked={'since': before.get('since') or int(time.time() * 1000), 'reason': self._why(e)})
            raise

    @staticmethod
    def _why(error):
        """One line for a person. GitHub answers "repository not found" to a key or an app that may not read it."""
        if isinstance(error, UserError):
            return str(error)
        if not isinstance(error, CommandFailed):
            return f'{type(error).__name__}: {error}'[:200]
        said = ' '.join(error.output.split())[:200]
        return f'GitHub does not answer, or does not let this server read the repo: {said}' if error.program == 'git' else f'{error.program}: {said}'

    def _someone_else(self):
        """Stops when another tool replaced the container: two of them on one site would undo each other's work."""
        self.deployer.settle(self.site)  # a deployment that was cut is ours: its line first
        now = self.deployer.docker.container(self.site)
        if now and not releases.serving(self.state.history(), now['release']):
            raise UserError(f'{self.site.container} runs {now["release"]}, which this engine did not put in service: something else '
                            f'deploys this site too. Stop it, then: sites redeploy {self.site.name}')

    def _poll(self, by_hand):
        trusted = self.state.get('trusted')
        if not trusted:
            return None  # not started yet
        if not by_hand:
            self._someone_else()
        head = self.repo.fetch()
        no = refusal(self.repo, trusted, head) if head != self.state.get('handled') else None
        if self.state.get('blocked'):
            self.state.update(blocked=None)  # GitHub answers again: said before a build that may be long
        if head == self.state.get('handled'):
            return None
        if no:
            alert = {'kind': 'refused', 'commit': no.commit, 'reason': no.reason}
            self._settle(handled=head, alert=alert)
            events.refused(self.site, alert)
            return None
        if not by_hand and self._nothing_to_build(head):
            self._settle(trusted=head, handled=head)
            events.skipped(self.site, head)
            return None
        entry = self.deployer.release(self.site, self.repo, head)
        if entry['status'] == 'ready':
            self._settle(trusted=head, handled=head, alert=None)
        else:
            self._settle(handled=head, alert={'kind': 'failed', 'commit': head, 'reason': entry['reason']})
        return entry

    def _nothing_to_build(self, head):
        """True when only files of `ignore` changed since the version in service: a build would give the same site. It is compared
        with what was really built, not with the trusted commit, which a person may have accepted without a build.

        When in doubt, build: after a failure, after a rollback, when the site has a problem, when git cannot compare."""
        if not self.site.ignore or self.state.get('alert') or self.state.get('broken'):
            return False
        now = self.deployer.docker.container(self.site)
        last = next((h for h in reversed(self.state.history()) if h['status'] != 'failed'), None)
        if not now or now['status'] != 'online' or not last or (last['status'], last['id']) != ('ready', now['release']) or not last['commit']:
            return False
        try:
            return not self.repo.differ(last['commit'], head, self.site.ignore)
        except CommandFailed:
            return False

    def redeploy(self):
        """Try a failed merge again, take the merges that wait when `auto` is false, or build the trusted version of the
        branch once more."""
        trusted, alert = self.state.get('trusted'), self.state.get('alert') or {}
        if not trusted:
            raise UserError(f'{self.site.name} was never started: sites start {self.site.name}')
        if alert.get('kind') == 'failed' and alert['commit'] != trusted:
            self.state.update(handled=None)
            return self.poll(by_hand=True)
        entry = None if self.site.auto else self.poll(by_hand=True)
        return entry or self.build(trusted)

    def build(self, commit):
        """Build a commit that already passed the checks. An alert about something newer on the branch stays: this build
        does not contain it."""
        alert = self.state.get('alert')
        newer = alert and (alert['kind'] == 'refused' or not self.repo.contains(alert['commit'], commit))
        entry = self.deployer.release(self.site, self.repo, commit)
        if not newer:
            failed = {'kind': 'failed', 'commit': commit, 'reason': entry['reason']}
            self._settle(alert=None if entry['status'] == 'ready' else failed)
        return entry

    def commit_in_service(self):
        now = self.deployer.docker.container(self.site)
        found = [h['commit'] for h in self.state.history() if now and h['id'] == now['release'] and h['commit']]
        return found[-1] if found else self.state.get('trusted')

    def commit_on_branch(self, name, head):
        """The full id of a commit a person gives by its first characters."""
        if not re.fullmatch(r'[0-9a-f]{7,40}', name):
            raise UserError(f'{name} is not a commit id, like 1f2e3d4: name the commit you read, not the branch')
        try:
            commit = self.repo.commit(name)
        except CommandFailed:
            raise UserError(f'{name} is not a commit of {self.site.repo_name}') from None
        if not commit.startswith(name):  # git looks for a tag first, and whoever may push can give it the name of the commit a person read
            raise UserError(f'{name} is also the name of a tag, which leads to {commit[:12]}. Give the whole id of the commit')
        if not self.repo.contains(commit, head):
            raise UserError(f'{name} is not on the branch {self.site.branch}')
        return commit

    def accept(self, name):
        """A person read this commit and takes it, with everything before it. The next check starts after it."""
        commit = self.commit_on_branch(name, self.repo.fetch())
        trusted = self.state.get('trusted')
        if not trusted:
            raise UserError(f'{self.site.name} was never started: sites start {self.site.name}')
        if self.repo.contains(commit, trusted):
            raise UserError(f'{name} needs no approval: the version already accepted contains it')
        self._settle(trusted=commit, handled=None, alert=None)
        return commit
