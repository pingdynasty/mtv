"""Settings: a JSON file with the loops to watch and how to run 10km.

Looked up in this order: --config PATH, $MTV_CONFIG, ~/.config/mtv/config.json.
Command-line loop roots are added to the file's loops. Example:

    {
      "loops": [
        {"name": "alpha", "root": "~/loops/alpha"},
        {"name": "beta",  "exec": ["docker", "exec", "-i", "beta"], "root": "/home/monkey/loop"}
      ],
      "tenkm": "~/10km",
      "host": "127.0.0.1",
      "port": 8710,
      "allow_actions": false,
      "allow_sessions": false,
      "read_only": false,
      "operator": "alice",
      "token_env": "MTV_TOKEN"
    }

mtv reads and acts on each loop through the loop's own MCP server, `<root>/central/loop/bin/10km
mcp` (10km reads the loop's host.env itself). "tenkm" is optional: set it to serve every local
loop from one 10km checkout instead (`<tenkm>/bin/10km mcp` with LOOP_ROOT=<root>).
A loop with "exec" (a non-empty list of strings, e.g. ["docker", "exec", "-i", "beta"]) is
served by `<exec...> <root>/central/loop/bin/10km mcp`: its "root" is the loop as the exec
command sees it (inside the container), used as written (no ~ expansion, not made absolute,
not checked on the host), and "tenkm" doesn't apply to it. Two loops are the same loop when
both their exec and root match.
"read_only" starts every loop's server with --read-only (no write tools), as does leaving
"allow_actions" off.
"allow_sessions" (needs "allow_actions") lets the console start operator sessions and
their agents (spec §4); without it, actions can still stop, cancel and mark them done.
"""
import json
import os
import posixpath
import re

DEFAULTS = {
    'loops': [],
    'tenkm': '',
    'host': '127.0.0.1',
    'port': 8710,
    'allow_actions': False,
    'allow_sessions': False,
    'read_only': False,
    'operator': '',
    'token_env': 'MTV_TOKEN',
    'state_dir': '~/.local/state/mtv',
}


class ConfigError(Exception):
    pass


def default_path():
    return os.environ.get('MTV_CONFIG') or os.path.expanduser('~/.config/mtv/config.json')


def slug(s):
    return re.sub(r'[^a-z0-9-]+', '-', s.lower()).strip('-') or 'loop'


def load(path=None, roots=(), overrides=None):
    """Return the settings dict. Missing file is fine when roots are given."""
    cfg = dict(DEFAULTS)
    p = path or default_path()
    if os.path.exists(p):
        try:
            with open(p, encoding='utf-8') as f:
                data = json.load(f)
        except ValueError as e:
            raise ConfigError(f'{p}: not valid JSON ({e})')
        if not isinstance(data, dict):
            raise ConfigError(f'{p}: expected a JSON object')
        unknown = set(data) - set(DEFAULTS)
        if unknown:
            raise ConfigError(f'{p}: unknown settings: {", ".join(sorted(unknown))}')
        cfg.update(data)
    elif path:
        raise ConfigError(f'{p}: no such file')
    cfg.update({k: v for k, v in (overrides or {}).items() if v is not None})

    loops = []
    for i, e in enumerate(list(cfg['loops']) + [{'root': r} for r in roots]):
        if isinstance(e, str):
            e = {'root': e}
        if not isinstance(e, dict) or not e.get('root'):
            raise ConfigError(f'loops[{i}]: needs a "root"')
        if not isinstance(e['root'], str):
            raise ConfigError(f'loops[{i}]: "root" must be a string (a path)')
        if e.get('name') is not None and not isinstance(e['name'], str):
            raise ConfigError(f'loops[{i}]: "name" must be a string')
        ex = e.get('exec')
        if ex is not None:
            if (not isinstance(ex, list) or not ex
                    or not all(isinstance(a, str) and a for a in ex)):
                raise ConfigError(f'loops[{i}]: "exec" must be a non-empty list of non-empty strings, '
                                  'e.g. ["docker", "exec", "-i", "beta"]')
            root = e['root']                 # as the exec command sees it: used as written
            name = e.get('name') or posixpath.basename(root.rstrip('/')) or ex[-1]
        else:
            root = os.path.abspath(os.path.expanduser(e['root']))
            name = e.get('name') or os.path.basename(root)
        if any(l['root'] == root and l.get('exec') == ex for l in loops):
            continue
        l = {'name': name, 'root': root}
        if ex is not None:
            l['exec'] = list(ex)
        loops.append(l)
    seen = {}
    for l in loops:                      # unique, URL-safe ids
        base = slug(l['name'])
        n = seen.get(base, 0)
        seen[base] = n + 1
        l['id'] = base if not n else f'{base}-{n + 1}'
    cfg['loops'] = loops
    cfg['tenkm'] = os.path.abspath(os.path.expanduser(cfg['tenkm'])) if cfg['tenkm'] else ''
    cfg['state_dir'] = os.path.abspath(os.path.expanduser(cfg['state_dir']))
    cfg['port'] = int(cfg['port'])
    return cfg
