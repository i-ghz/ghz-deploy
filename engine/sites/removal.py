"""`sites remove`: a site leaves this server. What visitors reach goes, and what a build makes again. Its data stays until a person erases it."""
import shlex
import shutil

from . import move, previews, proxy, releases
from .config import Config, load
from .errors import UserError
from .newsite import SETTINGS
from .store import State, alone, lock, write_json


def ran_here(site):
    """Before its first start, a container of this name belongs to another tool."""
    return any(map(State(site).get, ('trusted', 'switching', 'leaving')))


def not_ours(docker, site):
    """The release that runs when something else put it in service since: the person went back to the tool before, for instance."""
    state, now = State(site), docker.container(site)
    known = now and (releases.serving(state.history(), now['release']) or (state.get('switching') or {}).get('id') == now['release'])
    return None if known or not now else now['release']


def question(site):
    """What is said before anything is done."""
    count = len(previews.keys(site.shared))
    too = f', those of its {count} preview{"s" if count > 1 else ""} too' if count else ''
    return '\n'.join([
        f'{site.name} leaves this server.',
        f'  - Nothing answers any more at {", ".join([site.domain, *site.aliases])}.',
        f'  - Its containers are removed{too}, with its images, its build logs, its history and its entry in the config.' if ran_here(site) else
        '  - It was never started here: only its entry in the config is removed, and no container is touched.',
        f'  - Its data stays: the folder {site.folder}, with the values of its variables, and its Docker volumes.'])


def remove(config, deployer, site):
    """Does it, and returns what is left to do. Cut before the end, the same command goes on: the config forgets the site last."""
    docker = deployer.docker
    with lock(site), lock(site.shared):
        deployer.unrestore(site)  # the data of a restore that was cut has its place again
        ran = ran_here(site)
        other = not_ours(docker, site) if ran else None
        if other:
            raise UserError(f'{site.container} runs {other}, which this engine did not put in service: something else runs this site now, and would lose it. '
                            f'Nothing was changed. To keep it, only take {site.name} out of "sites" in {config.file}. If it must go too, remove that container first')
        State(site).update(trusted=None, leaving=ran)  # from here, a timer that read the config before this does nothing with the site
        proxy.remove(config, site)
        for key in previews.keys(site.shared):
            previews.remove(config, docker, site.shared, key)
        volumes = docker.take_down(site) if ran else []
        images = docker.remove_images(site) if ran or site.images == f'sites/{site.name}' else []
        docker.remove_network(site.shared.network, config.proxy_container)
        others = {s.network for s in config.sites.values() if s.name != site.name}
        if site.network == f'site-{site.name}' and site.network not in others:  # one with a name of its own was there before the site, and others may be in it
            docker.remove_network(site.network, config.proxy_container)
        if site.folder.exists():
            write_json(site.folder / SETTINGS, move.arriving(config.data['sites'][site.name]))
        had_key = site.key.exists()
        for file in (site.key, site.key.with_name(f'{site.key.name}.pub')):
            file.unlink(missing_ok=True)
        shutil.rmtree(site.logs, ignore_errors=True)
        shutil.rmtree(site.state)
        with alone(config.state_folder / 'new.lock'):
            data = load(config.file).data  # as it is now: a person or the dashboard may have added a site meanwhile
            config = Config({**data, 'sites': {name: entry for name, entry in data['sites'].items() if name != site.name}}, config.file)
            write_json(config.file, config.data, 0o600)
    deployer.config = config
    deployer.report()
    return left(site, config.file, volumes, images, had_key)


def left(site, file, volumes, images, had_key):
    out = [f'{site.name} is gone.']
    if site.folder.exists() or volumes:
        out.append('Its data is still here, and the next backups do not hold it. To erase it for good:')
        out += [f'  rm -r {shlex.quote(str(site.folder))}'] if site.folder.exists() else []
        out += [f'  docker volume rm {" ".join(volumes)}'] if volumes else []
        if site.folder.exists():
            out.append(f'To bring the site back with it: put what {site.folder / SETTINGS} holds under "{site.name}" in "sites" of {file}, then sites start {site.name}')
    if images:
        out.append(f'Something else uses {len(images)} of its images: docker image ls {site.images}')
    if had_key:
        out.append(f'Its deploy key is of no use now: remove it on github.com/{site.repo_name}/settings/keys')
    return '\n'.join(out)
