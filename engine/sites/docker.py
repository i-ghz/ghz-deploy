"""Every call to Docker, and nothing else. The tests replace this class with a fake one.

A site's compose.yml takes two values from here: SITE_IMAGE (the release to run) and SITE_SOURCE (the folder to build).
Without them compose refuses to start, so a bare `docker compose up` can never put an old version back by accident.
"""
import contextlib
import copy
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

from . import envfiles, outside, proxy
from .config import Preview
from .errors import StepFailed, UserError
from .releases import ID
from .shell import CommandFailed, ends_of, printable, run, run_watched

WAIT = ['--wait', '--wait-timeout', '180']
PREVIEWS = 'sitespreviews.slice'  # all the previews of the server together. Its limits, and those of builds, are in system/
# systemd limits the memory of a build, not what it writes. The sites and the database of the dashboard are on the same disk:
# a build is stopped before it is full, and the cache of the old ones makes room for the next.
LEAST_ROOM = 1024 ** 3
ROOM_AFTER = '5GB'
NO_LIMIT = 1024 ** 3   # memory counted for an app whose compose file gives it no limit
LAST_REQUESTS = '30'   # seconds an app has to end what it does once it is told to stop
SPARE = 1024 ** 3      # memory a preview must leave to production when it starts
MOST_OF_A_LOG = 8 << 20  # bytes read of the log of an app that is being checked: nobody has read the code of a preview


ENV_MARK = 'SITES_BUILD_ENV'  # build argument: a Dockerfile that has it compiles again when build.env changes
WITHOUT_NAME = re.compile(r'[0-9a-f]{64}')  # what Docker calls a volume that nobody named
MARKED = re.compile(rf'^[ \t]*ARG[ \t]+(?:\S+[ \t]+)*{ENV_MARK}\b', re.M | re.I)
FROM = re.compile(r'^[ \t]*FROM[ \t]+(?:--\S+[ \t]+)*(\S+)(?:[ \t]+AS[ \t]+(\S+))?', re.M | re.I)
CONTEXT = re.compile(r'[A-Za-z0-9][\w./:@-]*', re.A)  # the name of an extra context. Never a "=": buildx ends the name there
IMAGE = re.compile(r'[a-z0-9][\w./:-]*(@sha256:[0-9a-f]{64})?', re.A)
SERVICE = re.compile(r'(?:^|/)(?:service|target):[^/]*$')


def cgroup(name):
    """Where systemd puts a slice: a-b.slice is inside a.slice. With a "/" first, or BuildKit puts it under system.slice, out of the limits."""
    parts = name.removesuffix('.slice').split('-')
    return ''.join(f'/{"-".join(parts[:n])}.slice' for n in range(1, len(parts) + 1))


def text_of(dockerfile):
    """An empty text when it cannot be read: Docker then says why."""
    try:
        return pathlib.Path(dockerfile).read_text(encoding='utf8', errors='replace')
    except OSError:
        return ''


def after_env_change(dockerfile, revision, changed):
    """Docker does not look at the content of a secret: with the same code, it would reuse the pages compiled with the old
    build.env, and nothing would say so. A Dockerfile with `ARG SITES_BUILD_ENV` before its compile step only does that step
    again. Any other is built without cache, once after each change."""
    if MARKED.search(text_of(dockerfile)):
        return ['--build-arg', f'{ENV_MARK}={revision}']
    return ['--no-cache'] if changed else []


def plain(value):
    """A value of `docker compose config`, which writes every $ twice to be read again by compose."""
    return str(value).replace('$$', '$')


def build_command(resolved, site, image, revision='', changed=False, clone=None, allowed=outside.Allowed()):
    """`docker buildx build` for a service of a resolved compose config. `docker compose build` has no way to limit what a
    build takes: here, every command it runs is in a slice of ours. A key that is not known is refused, never left out in silence.
    `clone` is the folder with all the files of the commit: `context` may be a folder in it. `allowed`: what a preview may read outside of it."""
    service = site.service
    left = dict(resolved['services'][service].get('build') or {})
    context = left.pop('context', None)
    if not context:
        raise StepFailed(f'compose.yml has no build.context for {service}')
    dockerfile = left.pop('dockerfile', 'Dockerfile')
    dockerfile = dockerfile if '://' in context else os.path.join(context, dockerfile)
    args = ['docker', 'buildx', 'build', '--builder', 'default', '--progress', 'plain', '--provenance=false', '--cgroup-parent', cgroup(site.build_slice),
            '-t', image, '-f', dockerfile, *after_env_change(dockerfile, revision, changed)]
    # The cache folders a Dockerfile keeps between builds (RUN --mount=type=cache) are named by it, and Docker shares a name between
    # everything it builds. This puts the site in front of the name: whatever a repo writes, it never gets the folder of another one. Previews
    # have theirs: the code of a pull request must leave nothing where production is compiled.
    args += ['--build-arg', f'BUILDKIT_CACHE_MOUNT_NS={site.cache}']
    # Docker leaves that name out when it asks itself if a step was done before (checkShouldClearCacheOpts in BuildKit): with the same template and
    # the same packages, a site would get what the folder of another one gave. The name of the machine that builds counts, so each site has one.
    args += ['--build-arg', f'BUILDKIT_SANDBOX_HOSTNAME=sites-{hashlib.sha256(site.cache.encode()).hexdigest()[:16]}']
    for key, value in (left.pop('args', None) or {}).items():
        args += ['--build-arg', key if value is None else f'{key}={plain(value)}']
    for key, value in (left.pop('labels', None) or {}).items():
        args += ['--label', f'{key}={plain(value)}']
    contexts = left.pop('additional_contexts', None) or {}
    if contexts and isinstance(site, Preview):  # the second time: preview_config had no clone to look at
        contexts = preview_contexts(contexts, site, clone or context, text_of(dockerfile), allowed)
        for name, path in contexts.items():
            if path.startswith('/') and not os.path.isdir(path):
                raise UserError(f'its build reads "{name}" (build.additional_contexts), and this commit has no such folder')
    for name, path in contexts.items():
        args += ['--build-context', f'{name}={path}']
    for secret in left.pop('secrets', None) or []:
        source = resolved.get('secrets', {}).get(secret['source'], {})
        if 'file' not in source:
            raise StepFailed(f'compose.yml: the build secret {secret["source"]} is not a file')
        args += ['--secret', f'id={secret.get("target") or secret["source"]},src={source["file"]}']
    target = left.pop('target', None)
    if target:
        args += ['--target', target]
    unknown = sorted(key for key, value in left.items() if value)
    if unknown:
        raise StepFailed(f'compose.yml: build.{unknown[0]} is not something this engine knows how to build')
    return [*args, context]


def trial_config(resolved, service, name):
    """The compose config that runs a new version alone, next to the one in service: own network, no open port, no
    restart. None when it cannot run twice: it writes in a volume, or needs the other services of its file."""
    if list(resolved['services']) != [service]:
        return None
    site = copy.deepcopy(resolved['services'][service])
    if any(not m.get('read_only') for m in site.get('volumes', []) if m.get('type') != 'tmpfs'):
        return None
    for key in ('build', 'networks', 'ports', 'depends_on'):
        site.pop(key, None)
    site.update(container_name=name, restart='no')
    # compose names what it needs from the top of the file: files given to the app keep working in a trial.
    return {'services': {'site': site}, **{k: resolved[k] for k in ('secrets', 'configs') if resolved.get(k)}}


def copies_config(resolved, service, names):
    """The compose config that runs a release in containers of these names, in the network of the site. None when only one can
    run: what trial_config says, or a port of the server or an address that two containers cannot both have."""
    config, site = trial_config(resolved, service, ''), resolved['services'].get(service, {})
    networks = site.get('networks') or {}
    fixed = any((n or {}).get(key) for n in networks.values() for key in ('ipv4_address', 'ipv6_address'))
    if not config or fixed or site.get('ports') or site.get('network_mode'):
        return None
    copy = {**config['services']['site'], 'restart': site.get('restart', 'no'), 'networks': networks}
    config['services'] = {name: {**copy, 'container_name': name} for name in names}
    # They are there already, and stay when a group is removed.
    config['networks'] = {n: {'name': resolved['networks'][n]['name'], 'external': True} for n in networks}
    return config


# What a preview takes from the compose file of its site. Everything else stays with production, and first of all: environment and env_file
# (values), volumes (data), secrets and configs (files), ports, networks, extra_hosts, devices and privileges.
FOR_PREVIEWS = ('command', 'entrypoint', 'healthcheck', 'init', 'working_dir', 'read_only', 'tmpfs', 'shm_size', 'ulimits', 'stop_signal', 'stop_grace_period')
FOR_PREVIEW_BUILDS = ('args', 'target')  # and additional_contexts, each one looked at by preview_contexts. For volumes: preview_volumes
CAN_READ = 'previews take a folder of the repo (${SITE_SOURCE:-.}/folder in compose.yml), or an image with its digest (docker-image://name@sha256:...)'


def preview_config(resolved, site, preview, clone=None, allowed=outside.Allowed()):
    """The compose file of a preview, from the one of its site as Docker reads it. It names files and holds no value. UserError when this site
    can have none. `clone` is the empty folder that stood for the files of a commit when Docker read it, `allowed` the folders of this server that
    its owner lets previews read."""
    if not trial_config(resolved, site.service, ''):
        raise UserError('it writes in a volume, or its compose.yml has several services: a preview would share them with production')
    given = resolved['services'][site.service]
    service = {key: given[key] for key in FOR_PREVIEWS if given.get(key) is not None}
    known = given.get('environment') or {}  # the values of runtime.env are among them. These two only say where the app listens
    listens = {**({'PORT': known['PORT']} if known.get('PORT') == str(site.port) else {}), **({'HOST': '0.0.0.0'} if known.get('HOST') == '0.0.0.0' else {})}
    service.update({
        'image': '${SITE_IMAGE:?use the sites command, not docker compose}', 'build': preview_build(resolved, given.get('build') or {}, site, preview, clone, allowed),
        'container_name': preview.container, 'restart': 'unless-stopped', 'networks': ['previews'],
        'env_file': [str(preview.runtime_env)], 'environment': {**listens, 'SITES_ENV': 'preview', 'SITES_URL': f'https://{preview.domain}'},
        'user': given['user'] if not re.match(r'(?:0|root)?(?::|$)', given.get('user') or '') else '1000:1000',
        'security_opt': ['no-new-privileges:true'], 'cap_drop': ['ALL'], 'pids_limit': min(int(given.get('pids_limit') or 256), 256),
        # Production first: together they stay in a slice of their own, and when memory is missing the system stops them before a site.
        'cpus': min(float(given.get('cpus') or 1), 1), 'mem_limit': memory_limit(given), 'cgroup_parent': PREVIEWS, 'oom_score_adj': 500,
        # As in system/daemon.json. Without it, and in `existing` mode, Docker keeps all that a container prints, up to a full disk.
        'logging': {'driver': 'local', 'options': {'max-size': '20m', 'max-file': '5'}},
    })
    volumes = preview_volumes(given, preview, allowed)
    if volumes:
        service['volumes'] = volumes
    config = {'services': {preview.service: service}, 'secrets': {'buildenv': {'file': str(preview.build_env)}},
              'networks': {'previews': {'external': True, 'name': preview.network}}}
    # The place of a folder that was allowed is no secret, and a variable of production may well say it.
    places = {*reads(config), *(plain(volume['target']) for volume in volumes)}
    if any(envfiles.shown_in(site, plain(text)) for text in texts(config) if plain(text) not in places):
        raise UserError('its compose.yml holds the value of a variable of production: take it out of that file, the app already gets it from the env files')
    return config


def preview_build(resolved, given, site, preview, clone, allowed):
    dockerfile = os.path.normpath(given.get('dockerfile') or 'Dockerfile')
    if not dockerfile.startswith(f'{site.folder}/'):
        raise UserError('its Dockerfile comes from the repo: with it, a branch could reach what the builds of production keep, without being merged')
    left = sorted(key for key, value in given.items() if value and key not in (*FOR_PREVIEW_BUILDS, 'context', 'dockerfile', 'additional_contexts', 'secrets', 'labels'))
    if left:
        raise UserError(f'its compose.yml has build.{left[0]}, which previews cannot have')
    build = {'context': '${SITE_SOURCE:-.}', 'dockerfile': dockerfile, **{key: given[key] for key in FOR_PREVIEW_BUILDS if given.get(key)}}
    for secret in given.get('secrets') or []:
        if resolved.get('secrets', {}).get(secret['source'], {}).get('file') != str(site.build_env):
            raise UserError(f'the build reads another secret than build.env ({secret["source"]}): a preview cannot have it')
        build.setdefault('secrets', []).append({'source': 'buildenv', 'target': secret.get('target') or secret['source']})
    # Docker reuses a step made from the same code, whatever was in the secret. Without the mark, production could go live with pages compiled
    # with the variables of a preview.
    text = pathlib.Path(dockerfile).read_text(encoding='utf8', errors='replace')
    marked, reads = MARKED.search(text), re.search(r'--mount=\S*type=secret', text)
    if reads and not (marked and marked.start() < reads.start()):
        raise UserError(f'{dockerfile} needs the line "ARG {ENV_MARK}" before the step that compiles, as in the templates of this engine')
    for name, value in preview_contexts(given.get('additional_contexts') or {}, preview, clone, text, allowed).items():
        if value in allowed:
            value = value.replace('$', '$$')
        elif value.startswith('/'):  # each commit has its own clone: written from SITE_SOURCE, as in the compose file of the site
            value = '${SITE_SOURCE:-.}/' + os.path.relpath(value, os.path.realpath(os.path.join(clone, site.subdir))).replace('$', '$$')
        build.setdefault('additional_contexts', {})[name] = value
    return build


def preview_contexts(contexts, preview, clone, dockerfile, allowed):
    """{name: what the build of a preview reads besides its context}. Nobody merged this code, and it can show all that its build reads. So it gets a
    folder of its own commit, once the links are followed, an image that opens nothing new, or a folder of this server that its owner allowed by its
    very path and that still holds nothing it should not. Anything else is refused, known or not.
    Asked twice: before the compose file of the preview is written, with an empty folder for `clone`, then with the files of the commit when the
    command is made. It gives back the folder it looked at, not the name that led there: a link that moves later changes nothing.
    `dockerfile` is the text of the one of the site. A reason names the context, never what it leads to: an address may hold a token, and the
    dashboard shows the reason."""
    root = clone and os.path.realpath(clone)
    # Without the names of these contexts: for Docker, a FROM that has one of them is that context, and names no image.
    known, ours = images_of(dockerfile) - {familiar(name) for name in contexts}, {familiar(image) for image in preview.images_here}
    out = {}
    for name, value in contexts.items():
        if not CONTEXT.fullmatch(name):
            raise UserError('its compose.yml has an extra context (build.additional_contexts) with a name that Docker does not take')
        value, what = plain(value) if isinstance(value, str) else '', f'its build reads "{name}" (build.additional_contexts)'
        if value.startswith('docker-image://'):
            image = value.removeprefix('docker-image://')
            found, short = IMAGE.fullmatch(image), familiar(image.partition('@')[0])
            # Docker looks for an image on this server first: by its name, a branch would get the compiled code of production, or of another site.
            if re.sub(r':[^/:]*$', '', short) in ours or short.startswith('sites/'):
                raise UserError(f'{what} in an image that this server made for a site, and a branch could show what production is made of: {CAN_READ}')
            if not found or not found[1] and short not in known:
                raise UserError(f'{what} in an image without its digest: write docker-image://name@sha256:..., as "docker buildx imagetools inspect" gives it, or an image of a '
                                'FROM line of its Dockerfile')
            out[name] = value
        elif SERVICE.search(value):  # compose takes "target:x" for a folder next to its file
            raise UserError(f'{what} from another service or target, and this engine builds one image at a time: make it a stage of the Dockerfile (FROM ... AS name), '
                            'that COPY --from=name reads')
        elif value.startswith('/'):
            path = os.path.realpath(value)
            if path in allowed:
                look_again(allowed, path, what, preview)
            elif not root or not outside.within(path, root):
                raise UserError(f'{what} outside of the repo, and a branch could show files of this server: {CAN_READ}, or a folder '
                                f'that you open to them with: sites previews {preview.of.name} allow')
            out[name] = path
        else:  # git, http, oci-layout, and what Docker will add one day
            raise UserError(f'{what} from a place that is not the repo: {CAN_READ}')
    return out


def look_again(allowed, path, what, preview):
    try:
        allowed.look(path)
    except outside.Closed as e:
        raise UserError(f'{what} in a folder of this server that previews may not read as it is now: {e} (to see where: sites previews {preview.of.name} allow)') from None


def preview_volumes(service, preview, allowed):
    """The volumes that a preview has too: of a folder that the owner of the server allowed, where the app of production finds it, read-only. The
    others stay with production, and nothing says so: an app may do well without them."""
    out = []
    for mount in service.get('volumes') or []:
        path = os.path.realpath(plain(mount.get('source') or '/'))
        if mount.get('type') == 'bind' and mount.get('read_only') and path in allowed:
            look_again(allowed, path, 'its app reads a volume', preview)
            # Without the last word Docker makes an empty folder when there is none, and the pages would be empty without a reason.
            out.append({'type': 'bind', 'source': path.replace('$', '$$'), 'target': mount['target'], 'read_only': True, 'bind': {'create_host_path': False}})
    return out


def reads(config):
    """The folders of this server that a compose file gives to the build or to the app, by their whole path."""
    out = []
    for service in config.get('services', {}).values():
        contexts = ((service.get('build') or {}).get('additional_contexts') or {}).values()
        volumes = [mount.get('source') for mount in service.get('volumes') or [] if mount.get('type') == 'bind']
        out += [plain(path) for path in (*contexts, *volumes) if isinstance(path, str) and path.startswith('/')]
    return list(dict.fromkeys(out))


def images_of(dockerfile):
    """The images that the FROM lines of this text name, without its own stages."""
    images, stages = set(), set()
    for image, stage in FROM.findall(dockerfile):
        images |= {familiar(image)} if image.lower() not in stages else set()
        stages.add(stage.lower())
    return images


def familiar(image):
    """The short name of an image, the same for all that Docker takes for the same one: node for docker.io/library/node:latest."""
    return re.sub(r'^(?:(?:index\.)?docker\.io/)?(?:library/)?', '', image).removesuffix(':latest')


def texts(value):
    """Every text of a JSON value."""
    if isinstance(value, dict):
        return [text for item in value.items() for part in item for text in texts(part)]
    return [text for part in value for text in texts(part)] if isinstance(value, list) else [value] if isinstance(value, str) else []


def memory_limit(service):
    """Bytes a container of this service may take."""
    limits = ((service.get('deploy') or {}).get('resources') or {}).get('limits') or {}
    return int(service.get('mem_limit') or limits.get('memory') or NO_LIMIT)


def free_memory():
    """Bytes the server can still give. A system that does not say has room."""
    try:
        with open('/proc/meminfo') as f:
            return next(int(line.split()[1]) * 1024 for line in f if line.startswith('MemAvailable:'))
    except (OSError, StopIteration):
        return float('inf')


def health(state):
    """'online' or 'down' from the State part of docker inspect. A container that is still starting is not down."""
    running = state.get('Running') and not state.get('Restarting')
    return 'online' if running and (state.get('Health') or {}).get('Status') != 'unhealthy' else 'down'


def room(*folders):
    """Free bytes on the fullest of the disks of these folders. A folder that does not exist says nothing."""
    return min((shutil.disk_usage(f).free for f in folders if f and os.path.isdir(f)), default=float('inf'))


class Docker:
    def compose(self, site, *args, release=None, source=None, log=None, timeout=300):
        env = dict(os.environ)
        env.pop('SITE_IMAGE', None)
        if release:
            env['SITE_IMAGE'] = site.image(release)
        if source:
            env['SITE_SOURCE'] = str(source)
        return run(['docker', 'compose', '-p', site.project, '-f', str(site.folder / 'compose.yml'), *args],
                   env=env, log=log, timeout=timeout)

    def inspect(self, name):
        try:
            return json.loads(run(['docker', 'container', 'inspect', name]))[0]
        except CommandFailed as e:
            if 'no such container' in e.output.lower():
                return None
            raise

    def container(self, site):
        """{release, status} of what is in service, or None when the site was never started. With several copies, all of the
        same release, the site is online as long as one works: the proxy takes the others out."""
        all_found = [f for f in map(self.inspect, proxy.serving(site)) if f]
        if not all_found:
            return None
        found = all_found[0]
        name, _, release = found['Config']['Image'].rpartition(':')
        if name != site.images or not ID.fullmatch(release):
            # Started by something else, as "web", "web:latest" or an image id. Docker keeps that name whatever tag the
            # image gets later: the release is found by the id of the image.
            release = next((tag for image, tag in reversed(self.tags(site)) if image == found['Image']), release)
        return {'release': release, 'status': 'online' if any(health(f['State']) == 'online' for f in all_found) else 'down'}

    def copies(self, site):
        """{name: "online" or "down"} of each container visitors are sent to."""
        found = {name: self.inspect(name) for name in proxy.serving(site)}
        return {name: health(f['State']) if f else 'down' for name, f in found.items()}

    def address(self, name):
        found = self.inspect(name) or {'NetworkSettings': {'Networks': {}}}
        for network in found['NetworkSettings']['Networks'].values():
            if network['IPAddress']:
                return network['IPAddress']
        raise StepFailed(f'{name} has no network address: it stopped by itself')

    # A release: build it, try it aside, put it in service.

    def build(self, site, release, source, log, revision='', changed=False, clone=None):
        """`revision` is the mark of build.env, `changed` is true when the last build did not have the same one. `source` is the folder to build, in
        `clone`, the files of the commit."""
        resolved = json.loads(self.compose(site, 'config', '--format', 'json', release=release, source=source))
        allowed = outside.Allowed()
        if isinstance(site, Preview):  # its own compose file says what it gets: all of it must still be allowed
            allowed, service = self.allowed(site.of), resolved['services'][site.service]
            if len(preview_volumes(service, site, allowed)) != len(service.get('volumes') or []):
                raise UserError('its compose file mounts a folder that previews may not read')
        command = build_command(resolved, site, site.image(release), revision, changed, clone, allowed)
        run(['systemctl', 'start', site.build_slice])  # without it the limits do not exist, and nothing says so
        places, least = self.places(), 4 if site.access else 1  # a preview leaves the 3 GB that production needs to start a build

        def watch():
            if room(source, *places) < least * LEAST_ROOM:
                raise StepFailed(f'the build was stopped: it left less than {least} GB free on the disk')
        run_watched(command, watch, log=log, timeout=1800)

    def places(self):
        """The folders Docker fills during a build: its own, and the one of containerd, which can be on another disk."""
        return [run(['docker', 'info', '--format', '{{.DockerRootDir}}']).strip(), '/var/lib/containerd']

    def room(self):
        """Free bytes where Docker writes."""
        return room(*self.places())

    def start_trial(self, site, release, log):
        """Starts the new version aside. False when this site cannot run twice."""
        resolved = json.loads(self.compose(site, 'config', '--format', 'json', release=release))
        config = trial_config(resolved, site.service, site.trial)
        if not config:
            return False
        # Through stdin: the config holds the values of runtime.env and never touches the disk.
        run(['docker', 'compose', '-p', site.trial, '-f', '-', 'up', '-d', '--no-build', '--pull', 'never', *WAIT],
            stdin=json.dumps(config), log=log, timeout=300)
        return True

    def stop_trial(self, site, log=None):
        run(['docker', 'compose', '-p', site.trial, 'down', '--timeout', '5'], log=log)

    def up(self, site, release, log=None, first=False, recreate=False):
        """Put a release in service. The first time, also start the other services of the compose file."""
        only = [] if first else ['--pull', 'never', '--no-deps']
        again = ['--force-recreate'] if recreate else []
        self.compose(site, 'up', '-d', '--no-build', *only, *again, *WAIT, *([] if first else [site.service]), release=release, log=log)

    # A group of copies: started next to what is in service, then visitors move, then the other group leaves.

    def beside(self, site, release):
        """Names of the containers this release gets next to those in service, or None: it takes the place of the one in service,
        which is what a site does by default."""
        now = proxy.letter(site)
        if not now and not site.side_by_side:
            return None  # without a question to Docker
        resolved = json.loads(self.compose(site, 'config', '--format', 'json', release=release))
        names = site.group_names('b' if now == 'a' else 'a')
        if site.side_by_side and copies_config(resolved, site.service, names):
            return names
        return [site.container] if now else None  # from a group back to one container, or no way to run twice

    def fits(self, site, names, release):
        """Refuses when the server has no memory for these containers next to those in service: the system would then stop one of
        them, or the one of another site."""
        resolved = json.loads(self.compose(site, 'config', '--format', 'json', release=release))
        need, free = len(names) * memory_limit(resolved['services'][site.service]), free_memory()
        if need > free:
            raise StepFailed(f'not enough memory to start the new version next to the one in service: {len(names)} x mem_limit is '
                             f'{need / 1024 ** 3:.1f} GB, the server has {free / 1024 ** 3:.1f} GB left. Nothing was started. '
                             f'Lower mem_limit in {site.folder / "compose.yml"}, or "copies"')

    # Previews.

    def preview(self, site, preview):
        """The compose file of a preview, as text."""
        with self._without_a_commit(site) as (resolved, clone):
            return json.dumps(preview_config(resolved, site, preview, clone, self.allowed(site)), indent=2) + '\n'

    @contextlib.contextmanager
    def _without_a_commit(self, site):
        """compose.yml, with an empty folder in place of the files of a commit: without it, a folder of the repo and one next to compose.yml, where
        the env files of production are, would have the same path."""
        with tempfile.TemporaryDirectory() as clone:
            source = pathlib.Path(clone, site.subdir)
            source.mkdir(parents=True, exist_ok=True)
            yield json.loads(self.compose(site, 'config', '--format', 'json', release='none', source=source)), clone

    def allowed(self, site):
        """The folders of this server that the previews of this site may read, by the word of its owner. What they hold is looked at when they are used."""
        paths = site.previews['contexts']
        return outside.Allowed(paths, [*site.own_folders, *filter(None, self.places())]) if paths else outside.Allowed()

    def outside(self, site):
        """({folder of this server that the build or the app of a site reads, without writing in it: [where the app finds it]}, {variable that says one
        of these places: the place}). Links are followed. Nothing of the repo is in it, nor any other value of a variable."""
        with self._without_a_commit(site) as (resolved, clone):
            service, found = resolved['services'][site.service], {}
            for path in ((service.get('build') or {}).get('additional_contexts') or {}).values():
                if isinstance(path, str) and path.startswith('/') and not SERVICE.search(path):
                    found.setdefault(os.path.realpath(plain(path)), [])
            for mount in service.get('volumes') or []:
                if mount.get('type') == 'bind' and mount.get('read_only'):
                    found.setdefault(os.path.realpath(plain(mount['source'])), []).append(plain(mount['target']))
            found = {path: places for path, places in found.items() if not outside.within(path, os.path.realpath(clone))}
            known = {place for places in found.values() for place in places}
            return found, {name: plain(value) for name, value in (service.get('environment') or {}).items() if plain(value) in known}

    def fits_next_to_production(self, site, release):
        resolved = json.loads(self.compose(site, 'config', '--format', 'json', release=release))
        need, free = memory_limit(resolved['services'][site.service]) + SPARE, free_memory()
        if need > free:
            raise StepFailed(f'not enough memory for one more preview: it needs {need / 1024 ** 3:.1f} GB with what stays for production, the server has '
                             f'{free / 1024 ** 3:.1f} GB left. Close a pull request, or lower previews.most')

    def remove(self, place):
        """Everything Docker has of a preview that leaves. Can be done again after a cut."""
        for project in (place.project, place.trial):
            run(['docker', 'compose', '-p', project, 'down', '--timeout', '5'])
        if self.inspect(place.container):
            run(['docker', 'rm', '-f', place.container])
        for release in self.releases(place):
            self.remove_image(place, release)

    def take_down(self, site):
        """Every container of a site that leaves. Returns the names of its volumes, which stay. Can be done again after a cut."""
        volumes = {*run(['docker', 'volume', 'ls', '-q', '--filter', f'label=com.docker.compose.project={site.project}']).split()}
        if site.project == f'site-{site.name}':  # by its name: the compose.yml may be broken, and this finds every service it ever had
            volumes |= {*self.without_name(site)}
            run(['docker', 'compose', '-p', site.project, 'down', '--timeout', LAST_REQUESTS], timeout=300)
        elif (site.folder / 'compose.yml').exists():  # a project that was there before the site may hold more than the site
            volumes &= {*self.volumes(site)[0]}
            self.compose(site, '--profile', '*', 'down', '--timeout', LAST_REQUESTS, release='none')
        else:
            volumes = set()  # nothing says which ones are those of the site
        for letter in 'ab':
            run(['docker', 'compose', '-p', site.group(letter), 'down', '--timeout', LAST_REQUESTS], timeout=300)
        self.stop_trial(site)
        if self.inspect(site.container):
            run(['docker', 'rm', '-f', site.container])
        return sorted(volumes)

    def remove_images(self, site):
        """Returns those that stay: something else runs them."""
        for release in self.releases(site):
            with contextlib.suppress(CommandFailed):
                self.remove_image(site, release)
        return self.releases(site)

    def remove_network(self, name, proxy):
        with contextlib.suppress(CommandFailed):  # the proxy was made again since, or it is gone already
            run(['docker', 'network', 'disconnect', '-f', name, proxy])
        with contextlib.suppress(CommandFailed):
            run(['docker', 'network', 'rm', name])

    def start_beside(self, site, names, release, log=None):
        """Starts them. Visitors do not come to them yet."""
        if names == [site.container]:
            return self.up(site, release, log)
        resolved = json.loads(self.compose(site, 'config', '--format', 'json', release=release))
        # Through stdin, as for a trial: the config holds the values of runtime.env.
        run(['docker', 'compose', '-p', site.group(site.letter(names[0])), '-f', '-', 'up', '-d', '--no-build', '--pull', 'never', '--remove-orphans', *WAIT],
            stdin=json.dumps(copies_config(resolved, site.service, names)), log=log, timeout=300)

    def leave(self, site, log=None):
        """Stops and removes every container of the app that the route does not name."""
        now = proxy.letter(site)
        for letter in 'ab':
            if letter != now:
                run(['docker', 'compose', '-p', site.group(letter), 'down', '--timeout', LAST_REQUESTS], log=log)
        if now and self.inspect(site.container):
            run(['docker', 'stop', '-t', LAST_REQUESTS, site.container], log=log)
            run(['docker', 'rm', site.container], log=log)

    def why_not_ours(self, site):
        """Why `up` could not go on with the container that runs now, or None. Compose only replaces a container of the same
        project and service."""
        found = self.inspect(site.container)
        if not found or not found['State'].get('Running'):
            return f'no container named {site.container} is running'
        labels = found['Config'].get('Labels') or {}
        for what in ('project', 'service'):
            real, said = labels.get(f'com.docker.compose.{what}'), getattr(site, what)
            if real != said:
                return f'{site.container} belongs to the compose {what} {real}, the config says {said}'
        if site.network not in found['NetworkSettings']['Networks']:
            return f'{site.container} is not in the network {site.network}, but in {", ".join(found["NetworkSettings"]["Networks"])}'
        # The compose file must be readable, and give the same names.
        resolved = json.loads(self.compose(site, 'config', '--format', 'json', release='none'))
        name = resolved['services'].get(site.service, {}).get('container_name')
        if name != site.container:
            return f'{site.folder / "compose.yml"} has no service {site.service} with container_name: {site.container}'
        joined = {resolved.get('networks', {}).get(n, {}).get('name') for n in resolved['services'][site.service].get('networks') or {}}
        if site.network not in joined:
            return f'{site.folder / "compose.yml"} does not put {site.service} in the network {site.network}'
        return None

    def down(self, site, log=None):
        self.compose(site, 'down', release='none', log=log)

    # Images.

    def releases(self, site):
        """Releases whose image is still on this server."""
        return [tag for _, tag in self.tags(site)]

    def tags(self, site):
        """(image id, release) of each image, oldest release first. Two builds of the same files may share one id. A tag that
        is not a release ("latest") is left out: it belongs to someone else, and must never be cleaned up."""
        lines = run(['docker', 'image', 'ls', '--no-trunc', '--format', '{{.ID}} {{.Tag}}', site.images]).splitlines()
        return sorted((pair for pair in map(str.split, lines) if ID.fullmatch(pair[1])), key=lambda pair: pair[1])

    def name_running_image(self, site, release):
        """Keep the image of the container in service as a release."""
        run(['docker', 'image', 'tag', self.inspect(site.container)['Image'], site.image(release)])

    def remove_image(self, site, release):
        run(['docker', 'image', 'rm', site.image(release)])

    def cap_build_cache(self, size):
        run(['docker', 'builder', 'prune', '-f', '--max-used-space', size, '--min-free-space', ROOM_AFTER], timeout=600)

    # Volumes.

    def volumes(self, site):
        """Where a site writes: ({name of a volume: its name in compose.yml}, [folders of this server outside of its own], [folders of a container
        kept in a volume without a name]). Compose leaves out a service that waits for its profile, and knows nothing of a VOLUME line in an image:
        only the containers show that one."""
        resolved = json.loads(self.compose(site, '--profile', '*', 'config', '--format', 'json', release='none'))
        named, outside, unnamed = {}, [], []
        for mount in (m for service in resolved['services'].values() for m in service.get('volumes') or []):
            key, source = mount.get('source'), pathlib.PurePath(mount.get('source') or '')
            if mount.get('type') == 'volume' and key:
                named[(resolved.get('volumes') or {}).get(key, {}).get('name') or key] = key
            elif mount.get('type') == 'volume':
                unnamed.append(mount.get('target') or '?')
            elif mount.get('type') == 'bind' and not mount.get('read_only') and not source.is_relative_to(site.folder):
                outside.append(str(source))
        return named, list(dict.fromkeys(outside)), list(dict.fromkeys([*unnamed, *self.without_name(site).values()]))

    def without_name(self, site):
        """{the name Docker made up for a volume: its folder in the container}."""
        ids = run(['docker', 'ps', '-aq', '--filter', f'label=com.docker.compose.project={site.project}']).split()
        mounts = [mount for id in ids for mount in (self.inspect(id) or {}).get('Mounts') or []]
        return {m['Name']: m['Destination'] for m in mounts if m.get('Type') == 'volume' and WITHOUT_NAME.fullmatch(m.get('Name') or '')}

    def volume(self, name):
        """What Docker says of a volume, or None when there is none of this name."""
        try:
            return json.loads(run(['docker', 'volume', 'inspect', name]))[0]
        except CommandFailed as e:
            if 'no such volume' in e.output.lower():
                return None
            raise

    def make_volume(self, site, name, key):
        """The empty volume that a restore fills. With these labels, compose takes it for one of its own at the first start."""
        run(['docker', 'volume', 'create', '--label', f'com.docker.compose.project={site.project}', '--label', f'com.docker.compose.volume={key}', name])
        return self.volume(name)

    def remove_volume(self, name):
        run(['docker', 'volume', 'rm', name])

    def stop(self, site):
        """Every service of the site, while its data is put back. Its containers stay. By the name of the project: its compose.yml may be what was lost."""
        run(['docker', 'compose', '-p', site.project, 'stop', '--timeout', LAST_REQUESTS], timeout=300)

    # Logs.

    def logs(self, name, lines=200, since=None):
        only = ['--since', since, '--tail', '20000'] if since else ['--tail', str(lines)]
        (said, _), (size, _) = ends_of(['docker', 'logs', *only, name], MOST_OF_A_LOG, 60, together=True)
        said = said.decode('utf8', 'replace')
        return said if size <= MOST_OF_A_LOG else said.partition('\n')[2]  # its first line may start in the middle of a value

    def follow_logs(self, site, follow):
        now = proxy.letter(site)  # compose shows the copies of a group together, with the name of each before its lines
        program, name = (['docker', 'compose', '-p', site.group(now), 'logs'], []) if now else (['docker', 'logs'], [site.container])
        lines = min(200 if self._gives(one, 200) else self._less(one, 200) for one in proxy.serving(site))
        command = [*program, '--timestamps', '--tail', str(lines), *(['-f'] if follow else []), *name]
        # Nobody has read the code of a preview, and an app may have been taken over: what they write reaches the terminal of root as text, without
        # the codes that drive it. From /: compose reads the files of the folder it runs in.
        with subprocess.Popen(command, cwd='/', stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace') as program:
            for line in program.stdout:
                print(printable(line), end='', flush=True)

    def look(self, names):
        """{name: what Docker says of this container}, in one call. One that does not exist is not in it."""
        args = ['docker', 'container', 'inspect', *names]
        try:
            done = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', timeout=20, cwd='/')
        except subprocess.TimeoutExpired:
            raise CommandFailed(args, 'no answer after 20 seconds') from None
        if any(line.strip() and 'no such container' not in line.lower() for line in done.stderr.splitlines()):
            raise CommandFailed(args, done.stderr)
        return {found['Name'].lstrip('/'): found for found in json.loads(done.stdout or '[]')}

    def end_of_log(self, name, lines, limit):
        """((stdout, stderr), (size, size), is there a hole before them?): the last messages of a container, as bytes, each after its time.
        Never the whole log: Docker starts from its end with --tail, while --since alone would read all of it."""
        found = ends_of(self._tail(name, lines), limit)
        less = lines if any(found[1]) else self._less(name, lines)
        return (*(found if less == lines else ends_of(self._tail(name, less), limit)), less < lines)

    def _tail(self, name, lines):
        return ['docker', 'logs', '--timestamps', '--tail', str(lines), name]

    def _gives(self, name, lines):
        return any(ends_of(self._tail(name, lines), 1)[1])

    def _less(self, name, lines):
        """What to ask for when the last `lines` messages gave nothing. A power cut leaves a hole in the files of the `local` format. As soon
        as --tail reaches it, Docker gives nothing at all, and no error: the messages written since are still there, for a smaller number."""
        if self._gives(name, 1):
            while lines > 1:
                lines //= 2
                if self._gives(name, lines):
                    break
        return lines

    # Networks: one per site. Only the proxy joins them, so sites cannot reach each other.

    def joined(self, proxy):
        """The networks the proxy is in. Empty when it does not run: join() deals with that."""
        found = self.inspect(proxy)
        return set(found['NetworkSettings']['Networks']) if found and found['State'].get('Running') else set()

    def join(self, site, proxy):
        """Put the proxy in the network of a site. It leaves it each time its own container is made again. False when the
        proxy does not run."""
        try:
            run(['docker', 'network', 'inspect', site.network])
        except CommandFailed:
            run(['docker', 'network', 'create', site.network])
        return self.connect(site.network, proxy)

    def connect(self, network, proxy):
        found = self.inspect(proxy)
        if not found or not found['State'].get('Running'):
            return False
        if network not in found['NetworkSettings']['Networks']:
            run(['docker', 'network', 'connect', network, proxy])
        return True
