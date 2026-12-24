"""Take charge of a site that already runs on this server, put there by something else, without stopping it.

Nothing is built and no container is touched: the site is checked, its routes are written by this engine from now on,
and the releases whose images are still here become its history, so a rollback can use them. Its container is replaced
at the next deployment, like at any other.

The tool that deployed it before must be stopped first. If it is not, branch.py sees a release it does not know in
service, and stops deploying instead of fighting.
"""
import time

from . import check, deploy, proxy, releases
from .errors import UserError


def adopt(config, deployer, branch, commit):
    """`commit` is what runs now. A person vouches for it: merges are checked from there."""
    site, state, docker = branch.site, branch.state, deployer.docker
    if state.get('trusted'):
        raise UserError(f'{site.name} is already managed by this engine')
    problem = docker.why_not_ours(site)
    if problem:
        raise UserError(f'{problem}. Correct sites.{site.name}.docker in {config.file}, or start a new container next to this one: '
                        f'sites start {site.name} --take-over')
    replaced = proxy.check(config, site, take_over=True)
    head = branch.repo.fetch()
    commit = branch.commit_on_branch(commit, head)
    if not docker.join(site, config.proxy_container):
        raise UserError(f'the proxy ({config.proxy_container}) does not run')
    works(deployer, site, 'No route and no container was changed. Correct the site, or what is checked')
    history = history_of(site, state, docker, branch.repo, commit)

    undo = proxy.put(config, site, take_over=True)
    if undo:
        try:
            time.sleep(deploy.RELOAD)
            works(deployer, site, 'The routes are back as they were')
        except BaseException:
            undo()
            raise
    state.replace_history(history)
    # What came on the branch since then is looked at by the next poll.
    state.update(trusted=commit, handled=commit, alert=None)
    deployer.report()
    return replaced


def works(deployer, site, then):
    problems, _ = deployer.visitors.problems_of(check.proxy(deployer.config, site), site)
    if problems:
        raise UserError(f'through the proxy, {problems[0]}{f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""}. {then}')


def history_of(site, state, docker, repo, commit):
    """A line of history for each release still here. Only the one in service has a known commit. Its image gets the name
    of a release if it has none."""
    now, history = docker.container(site)['release'], state.history()
    known = {h['id'] for h in history}
    if not releases.ID.fullmatch(now):
        now, _ = releases.new_id(known)
        docker.name_running_image(site, now)
        found = docker.container(site)['release']
        if found != now:  # or every later deployment would believe that another tool put it there
            raise UserError(f'the image of {site.container} got the name {site.image(now)}, but Docker still says {found}. No route was changed')
    title = repo.title(commit)
    for release in sorted(set(docker.releases(site)) - known):
        facts = dict(commit=commit, title=title or None, pr=releases.pull_request(title, repo.is_merge(commit))) if release == now else dict(commit=None, title=None, pr=None)
        history.append(dict(id=release, at=releases.time_of(release), status='ready', seconds=None, **facts, reason=None))
    return sorted(history, key=lambda h: h['id'])
