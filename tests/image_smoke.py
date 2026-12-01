"""The image's smoke test (.github/workflows/image.yml), run inside the image with this
folder mounted read-only, before anything is pushed:

    docker run --rm -v "$PWD/tests:/opt/mtv-tests:ro" --entrypoint python3 mtv:smoke \
        /opt/mtv-tests/image_smoke.py --version X.Y.Z --home /opt/mtv

Checks that the image's mtv (imported from its PYTHONPATH, not from this folder) is
version X.Y.Z and lives in --home; that mtv's server starts on a fake 10km 0.2 loop
(tests/fake_loop_server.py with golden_status/rich.json) and serves the page, its
bundled files, /api/loops with the loop's 10km version, and the status from status.get;
and that --home holds no git directory and nothing that looks like a credential (a
checkout's token must never ship). Exits 0 when all hold, else 1 listing what failed.
`make test` runs it against the checkout (tests/test_release.py). Standard library only.
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
# What looks like a credential: git's auth header, GitHub tokens, a URL with a user.
CREDENTIAL = re.compile(rb'extraheader|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_|https?://[^/\s"\']*:[^/\s"\']*@')
STATIC = ('/', '/static/favicon.svg', '/static/vendor/echarts.min.js', '/static/vendor/xterm.js',
          '/static/vendor/xterm.css', '/static/vendor/addon-fit.js')


def credentials(home):
    """Paths under home that are a git directory or hold something like a credential."""
    out = []
    for d, dirs, files in os.walk(home):
        for name in dirs + files:
            if name == '.git':
                out.append(os.path.join(d, name))
        dirs[:] = [x for x in dirs if x != '.git']
        files = [x for x in files if x != '.git']
        for name in files:
            p = os.path.join(d, name)
            with open(p, 'rb') as f:
                if CREDENTIAL.search(f.read()):
                    out.append(p)
    return out


def fake_loop(tmp):
    """A loop root whose central/loop/bin/10km is the fake 10km 0.2 server."""
    root = os.path.join(tmp, 'alpha')
    bindir = os.path.join(root, 'central', 'loop', 'bin')
    os.makedirs(bindir)
    args = ' '.join(f'"{a}"' for a in ('--golden', os.path.join(HERE, 'golden', 'basic'), '--status',
                                        os.path.join(HERE, 'golden_status', 'rich.json'), '--server-version', '0.2.0'))
    fake = os.path.join(HERE, 'fake_loop_server.py')
    with open(os.path.join(bindir, '10km'), 'w') as f:
        f.write(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@" {args}\n')
    os.chmod(os.path.join(bindir, '10km'), 0o755)
    return root


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--version', required=True, help="the version the image's mtv must have")
    ap.add_argument('--home', help="where the image's mtv must be (its package's parent folder)")
    a = ap.parse_args(argv)
    if HERE in sys.path:                # mtv must come from the image, never from this folder
        sys.path.remove(HERE)
    import mtv
    from mtv.loops import from_config
    from mtv.server import App, serve
    fails = []
    ok = lambda what, cond, detail='': print(f'  {"ok  " if cond else "FAIL"} {what}') or (
        cond or fails.append(f'{what}: {detail}'))
    home = os.path.dirname(os.path.dirname(os.path.abspath(mtv.__file__)))
    ok(f'mtv {a.version}', mtv.__version__ == a.version, mtv.__version__)
    if a.home:
        ok(f'mtv from {a.home}', home == os.path.abspath(a.home), home)
    bad = credentials(a.home or os.path.join(home, 'mtv'))
    ok('no git directory or credentials', not bad, bad[:5])
    tmp = tempfile.mkdtemp(prefix='mtv-image-smoke-')
    app = httpd = None
    try:
        cfg = {'loops': [{'id': 'alpha', 'name': 'alpha', 'root': fake_loop(tmp)}], 'allow_actions': False,
               'state_dir': os.path.join(tmp, 'state'), 'token_env': 'MTV_TOKEN'}
        app = App(cfg, from_config(cfg))
        httpd = serve(app, '127.0.0.1', 0)
        threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        url = f'http://127.0.0.1:{httpd.server_address[1]}'

        def get(path):
            with urllib.request.urlopen(url + path, timeout=60) as r:
                return r.status, r.read()

        for path in STATIC:
            code, body = get(path)
            ok(f'GET {path}', code == 200 and body, code)
        loops = json.loads(get('/api/loops')[1])
        ok('/api/loops: mtv and the loop\'s 10km', loops.get('version') == a.version
           and (loops['loops'][0].get('tenkm') or {}).get('version') == '0.2.0', loops)
        status = json.loads(get('/api/alpha/status')[1])
        ok('/api/alpha/status: from status.get', (status.get('status') or {}).get('format') == 1, status)
        tenkm = json.loads(get('/api/loops')[1])['loops'][0].get('tenkm')
        ok('/api/loops: the 10km commit, from status.get', tenkm == {'version': '0.2.0', 'commit': 'a1b2c3d'}, tenkm)
    except Exception as e:              # report, as a failure, whatever went wrong
        fails.append(f'{type(e).__name__}: {e}')
    finally:
        if httpd:
            httpd.shutdown()
            httpd.server_close()
        if app:
            app.close()
        shutil.rmtree(tmp, ignore_errors=True)
    if fails:
        print('image smoke: FAILED\n' + '\n'.join('  ' + f for f in fails), file=sys.stderr)
        return 1
    print('image smoke: ok')
    return 0


if __name__ == '__main__':
    sys.exit(main())
