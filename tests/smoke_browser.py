"""Browser smoke test (optional): opens every view against fake `10km mcp` servers for the
fixture loops (tests/fake_loop_server.py, answering from tests/golden/) and fails on any
script error or empty chart. Then, on a console with --allow-actions and --allow-sessions,
the operator-session views (spec §4): the dashboard's panel, the session page in each
state (tests/op_sessions.py), and a launch from the launch page; and, read-only, the
launch page disabled with its reason.

    pip install playwright && playwright install chromium
    python3 tests/smoke_browser.py            # or: make smoke

Exits 0 with a note when Playwright isn't installed, so it can sit in CI
without being required for a build.
"""
import os
import shutil
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
sys.path.insert(0, HERE)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print('smoke: playwright not installed, skipped')
    sys.exit(0)

from mtv.loops import Loop             # noqa: E402
from mtv.server import App, serve       # noqa: E402
import op_sessions                      # noqa: E402

FAKE = os.path.join(HERE, 'fake_loop_server.py')
GOLDEN = os.path.join(HERE, 'golden')


def fake_loop(fixture):
    return Loop(fixture, fixture, '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--read-only',
                                                  '--golden', os.path.join(GOLDEN, fixture)])

VIEWS = ['#/', '#/status', '#/goals', '#/metrics', '#/cycles', '#/issues', '#/audits', '#/settings', '#/launch',
         '#/cycle/2', '#/cycle/3', '#/task/1-1-0000-0000', '#/issue/e1-0000', '#/audit/1',
         '#/session/cycle3-worker1-cccc', '#/session/cycle1-worker1-cccc']
MIXED = ['#/', '#/metrics', '#/cycles', '#/cycle/1', '#/cycle/11', '#/session/cycle12-worker1-k']


def ops_loop(path):
    """A loop whose fake server has write tools and the operator sessions of op_sessions."""
    return Loop('ops', 'ops', '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--golden', os.path.join(GOLDEN, 'basic'),
                                              '--sessions', op_sessions.write(path)])


def check_sessions(p, tmp, fails, ro_port):
    """spec §4 in the browser: panel, each session state, launch; launch disabled read-only."""
    app = App({'allow_actions': True, 'allow_sessions': True, 'operator': 'alice',
               'state_dir': os.path.join(tmp, 'state-ops')}, [ops_loop(os.path.join(tmp, 'sessions.json'))])
    httpd = serve(app, '127.0.0.1', 0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    b = p.chromium.launch()
    page = b.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and errors.append(m.text))
    page.on('dialog', lambda d: d.accept())

    def ok(where, cond, detail=''):
        if errors:
            fails.append(f'{where}: {errors[:]}')
            errors.clear()
        if not cond:
            fails.append(f'{where}: {detail}')
        print(f'  {"ok  " if cond else "FAIL"} {where}')

    try:
        page.goto(f'http://127.0.0.1:{port}/#/')
        page.wait_for_selector('#ops tr.r', timeout=10000)
        ok('ops dashboard panel', page.locator('#ops tr.r').count() == 5)
        for name, state in op_sessions.STATES.items():
            page.goto(f'http://127.0.0.1:{port}/#/session/{name}')
            page.wait_for_selector('#opstate', timeout=10000)
            got = page.get_attribute('#opstate', 'data-state')
            buttons = page.locator('#opbtn button').count()
            live = state not in ('merged', 'removed')
            ok(f'ops session {state:10} {name}', got == state and buttons == (3 if live else 0),
               f'state {got}, {buttons} buttons')
        page.goto(f'http://127.0.0.1:{port}/#/launch')
        page.wait_for_selector('#lb', timeout=10000)
        ok('ops launch page, empty: launch disabled', page.is_disabled('#lb'))
        page.fill('#u', 'alice')
        page.fill('#msg', 'Fix the plan, then mark the session done')
        cmd = page.text_content('#lcmd')
        ok('ops launch page: the command', "10km session start alice --detach -- 'Fix the plan" in cmd, cmd)
        page.click('#lb')
        page.wait_for_selector('#opstate[data-state=running]', timeout=10000)
        ok('ops launch opens the new session', '#/session/operator-alice-' in page.url, page.url)
        page.click('#opbtn button:has-text("stop agent")')
        page.wait_for_selector('#opstate[data-state=exited]', timeout=15000)
        ok('ops stop agent: agent exited', True)
        page.click('#opbtn button:has-text("cancel session")')
        page.wait_for_url('**/#/', timeout=10000)
        ok('ops cancel: back on the dashboard', 'cancelled' in page.inner_text('main'))
        page.goto(f'http://127.0.0.1:{ro_port}/#/launch')
        page.wait_for_selector('#lb', timeout=10000)
        ok('read-only launch page: disabled with the reason', page.is_disabled('#lb') and page.locator('#lro').count() == 1)
    except Exception as e:                      # a timeout: report it with the others
        ok('ops views', False, f'{type(e).__name__}: {e}')
    finally:
        b.close()
        httpd.shutdown()
        app.close()


def main():
    tmp = tempfile.mkdtemp(prefix='mtv-smoke-')
    try:
        loops = [fake_loop('basic'), fake_loop('mixed'), fake_loop('fresh')]
        app = App({'allow_actions': False, 'state_dir': os.path.join(tmp, 'state')}, loops)
        httpd = serve(app, '127.0.0.1', 0)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        fails = []
        with sync_playwright() as p:
            b = p.chromium.launch()
            page = b.new_page()
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.on('console', lambda m: m.type == 'error' and errors.append(m.text))

            def visit(loop, h):
                page.evaluate(f"localStorage.setItem('mtv-loop', '{loop}')") if page.url.startswith('http') else None
                page.goto(f'http://127.0.0.1:{port}/{h}')
                page.wait_for_selector('#tree .it, main h1', timeout=10000)
                page.wait_for_timeout(600)
                bad = page.evaluate("""() => {
                    const m = document.querySelector('main');
                    const empty = [...m.querySelectorAll('[id^=ch]')].filter(d => !d.querySelector('canvas')).map(d => d.id);
                    return {loading: m.innerText.includes('Loading…'), empty, h1: (m.querySelector('h1') || {}).textContent};
                }""")
                where = f'{loop} {h}'
                if errors:
                    fails.append(f'{where}: {errors[:]}')
                    errors.clear()
                if bad['loading'] or bad['empty']:
                    fails.append(f'{where}: {bad}')
                print(f'  ok  {where:40} {bad["h1"]!r:.60}' if not (bad['loading'] or bad['empty']) else f'  FAIL {where}')

            page.goto(f'http://127.0.0.1:{port}/')
            for h in VIEWS:
                visit('basic', h)
            for by in ('month', 'day', 'hour', 'cycle'):
                page.evaluate(f"setMB('{by}')")
                page.wait_for_timeout(800)
                if errors:
                    fails.append(f'metrics {by}: {errors[:]}')
                    errors.clear()
            for h in MIXED:
                visit('mixed', h)
            visit('fresh', '#/')
            visit('fresh', '#/metrics')
            b.close()
            check_sessions(p, tmp, fails, port)
        httpd.shutdown()
        app.close()
        if fails:
            print('smoke: FAILED')
            for f in fails:
                print('  ' + f)
            sys.exit(1)
        print('smoke: all views ok')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
