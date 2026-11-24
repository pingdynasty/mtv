"""mtv command line.

    mtv [LOOP_ROOT ...] [--config PATH] [--host H] [--port N]
        [--tenkm DIR] [--allow-actions] [--allow-sessions] [--read-only] [--operator NAME] [--no-token] [--open]

Loop roots given here are added to those in the settings file. mtv serves each
loop through the loop's own `10km mcp` (an MCP client per loop, started on
demand); --read-only, or actions left off, starts those servers with --read-only.
The token for non-local access comes from the environment variable named by
"token_env" (default MTV_TOKEN); it is never read from a loop's files, and a
token from the environment is never printed. When mtv listens on a non-local
address and no token is set, it generates one for this run and prints a login
link, so `docker logs` shows it. --no-token turns access control off: anyone
who can reach the port can use mtv (for example behind a proxy that does its
own authentication).
"""
import argparse
import os
import secrets
import sys
import webbrowser

from . import __version__, config
from .actions import Actions
from .client import ToolError
from .loops import LoopUnavailable, from_config
from .server import App, serve


def main(argv=None):
    ap = argparse.ArgumentParser(prog='mtv', description='mtv, the monkey televisor: a web console for 10km loops.')
    ap.add_argument('roots', nargs='*', metavar='LOOP_ROOT', help='loop root (the folder holding .10km/)')
    ap.add_argument('--config', help='settings file (default $MTV_CONFIG or ~/.config/mtv/config.json)')
    ap.add_argument('--host', help='address to listen on (default 127.0.0.1)')
    ap.add_argument('--port', type=int, help='port (default 8710)')
    ap.add_argument('--tenkm', help="override: serve local loops with this checkout's 10km mcp instead of each loop's central/loop")
    ap.add_argument('--allow-actions', action='store_true', default=None, help='enable buttons that change a loop')
    ap.add_argument('--allow-sessions', action='store_true', default=None,
                    help='also let the console start operator sessions and their agents (needs --allow-actions)')
    ap.add_argument('--read-only', action='store_true', default=None,
                    help="start every loop's MCP server with --read-only (no actions, even with --allow-actions)")
    ap.add_argument('--operator', help='name recorded with actions')
    ap.add_argument('--no-token', action='store_true',
                    help='no access token: serve anyone who can reach the port (use only behind your own auth)')
    ap.add_argument('--open', action='store_true', help='open the page in a browser')
    ap.add_argument('--version', action='version', version=f'mtv {__version__}')
    ns = ap.parse_args(argv)

    try:
        cfg = config.load(ns.config, ns.roots, {
            'host': ns.host, 'port': ns.port, 'tenkm': ns.tenkm,
            'allow_actions': ns.allow_actions, 'allow_sessions': ns.allow_sessions,
            'read_only': ns.read_only, 'operator': ns.operator,
        })
    except config.ConfigError as e:
        sys.exit(f'mtv: {e}')
    if not cfg['loops']:
        sys.exit('mtv: no loops: pass a LOOP_ROOT or list "loops" in the settings file')
    cfg['operator'] = cfg['operator'] or os.environ.get('USER', '')

    loops = from_config(cfg)
    for l in loops:
        where = (' '.join(l.exec_prefix) + ': ' if l.exec_prefix else '') + l.root
        try:
            v, ok, missing = l.call('loop.schema')
            note = '' if ok else f'  (schema version {v} not supported by its 10km)'
            if missing:
                note += f'  missing: {missing}'
            print(f'  {l.id:<20} {where}{note}')
        except (LoopUnavailable, ToolError) as e:
            print(f'  {l.id:<20} {where}  UNAVAILABLE: {e}')

    local_only = cfg['host'] in ('127.0.0.1', '::1', 'localhost')
    env_token = os.environ.get(cfg['token_env']) or None
    token = None if ns.no_token else env_token
    generated = False
    if not token and not local_only and not ns.no_token:
        token = secrets.token_urlsafe(24)
        generated = True
    app = App(cfg, loops, Actions(cfg['state_dir']), token, open_access=ns.no_token)
    st = app.actions_state()
    try:
        httpd = serve(app, cfg['host'], cfg['port'])
    except OSError as e:
        sys.exit(f'mtv: can\'t listen on {cfg["host"]}:{cfg["port"]}: {e}')
    url = f'http://{"127.0.0.1" if cfg["host"] in ("0.0.0.0", "::") else cfg["host"]}:{cfg["port"]}/'
    print(f'mtv {__version__}  {url}  ({"actions on" if st["enabled"] else st["reason"]})'
          + (f'  (sessions: {"on" if st["sessions"]["enabled"] else st["sessions"]["reason"]})'
             if st['enabled'] else ''))
    if ns.no_token:
        print('  no token (--no-token): anyone who can reach this port can use mtv'
              + (', including its actions' if st['enabled'] else ''))
        if env_token:
            print(f'  ${cfg["token_env"]} is set but ignored because of --no-token')
    elif generated:
        print(f'  token (this run only; set ${cfg["token_env"]} to keep one): {token}')
        print(f'  open: {url}?token={token}')
    elif token and not local_only:
        print(f'  token: from ${cfg["token_env"]} (not shown); open {url}?token=<token> once to sign in')
    sys.stdout.flush()
    if ns.open:
        webbrowser.open(url + (f'?token={token}' if generated else ''))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()


if __name__ == '__main__':
    main()
