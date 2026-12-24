"""How long each step of a deployment took, said at the end of its build log: what is slow is seen without a tool.

Everything is read in the log itself. The steps of deploy.py end with the line of took(). Docker writes the steps of the
Dockerfile as "#12 [deps 4/4] RUN npm ci", then "#12 DONE 45.3s" or "#12 CACHED".
"""
import re

STEP = re.compile(r'^-- (.+): ([\d.]+) s$', re.M)
DOCKER_STEP = re.compile(r'^#(\d+) (?:\[(?:([^\]\s]+) )?\d+/\d+\] (RUN .*)|(exporting to image)$)', re.M)
DOCKER_END = re.compile(r'^#(\d+) (?:DONE(?: ([\d.]+)s)?|(CACHED))$', re.M)
PARTS = ('install', 'compile', 'export')


def took(title, seconds):
    """The line that ends a step of deploy.py."""
    return f'-- {title}: {seconds:.1f} s'


def part(stage, command):
    """Which of PARTS a command of a Dockerfile belongs to, or None. Its words say it. Docker may cut a long command: then its
    stage does, with the names our templates use."""
    if re.search(r'\b(install|ci|add)\b', command):
        return 'install'
    if re.search(r'\bbuild\b', command):
        return 'compile'
    return {'deps': 'install', 'prod': 'install', 'build': 'compile'}.get(stage)


def inside_the_build(text):
    """{part: seconds}, None for a part that comes whole from the cache. Two stages that do the same part run at the same time:
    the longest counts, not their sum."""
    ends = {number: None if cached else float(seconds or 0) for number, seconds, cached in DOCKER_END.findall(text)}
    stages = {}
    for number, (stage, command, export) in {n: rest for n, *rest in DOCKER_STEP.findall(text)}.items():
        name = 'export' if export else part(stage, command)
        if name and number in ends:
            stages.setdefault(name, {}).setdefault(stage, []).append(ends[number])
    out = {}
    for name, found in stages.items():
        done = [sum(s for s in seconds if s is not None) for seconds in found.values() if any(s is not None for s in seconds)]
        out[name] = max(done) if done else None
    return out


def summary(text):
    """The last lines of a build log: each step and its seconds, with what the build itself was made of."""
    lines, steps = ['', '== how long it took'], STEP.findall(text)
    for title, seconds in steps:
        lines.append(f'{float(seconds):7.1f} s  {title}')
        inside = inside_the_build(text) if title == 'build' else {}
        for name in PARTS:
            if name in inside:
                lines.append(f'          {name}: ' + ('nothing to do, it comes from the cache' if inside[name] is None else f'{inside[name]:.1f} s'))
    return '\n'.join(lines) if steps else ''
