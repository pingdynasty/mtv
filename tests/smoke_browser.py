"""Browser smoke test (optional): opens every view against fake `10km mcp` servers for the
fixture loops (tests/fake_loop_server.py, answering from tests/golden/) and fails on any
script error or empty chart. Then, on a console with --allow-actions and --allow-sessions,
the operator-session views (spec §4): their rows in the dashboard's sessions, the session
page in each state (tests/op_sessions.py: exit codes, M110; a cancelled session and its kept
branches, M111), and a launch from the launch page; an interactive session's terminal (typing and
the echo with the bundled xterm.js, fitted to its box by the fit addon; else the
plain-text terminal), take over, restart and an interactive launch; and, read-only, the
launch page disabled with its reason; and issue management (severity, answer, resolve) for
any issue, with a loop whose 10km lacks issues.update; and loop health (M118-M121): the launch
backoff banner and its resume when the strike limit stopped the loop, the host monitor (a low
disk), the gate failures (their page and a cycle's), setting the budget, and a loop whose 10km
has none of them.

    pip install playwright && playwright install chromium
    python3 tests/smoke_browser.py            # or: make smoke

Exits 0 with a note when Playwright isn't installed, so that it stays optional locally;
with SMOKE_REQUIRED=1 (as the GitHub workflow sets) it fails with exit 2 instead, so a
broken Playwright install can't pass as a skipped smoke test.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
sys.path.insert(0, HERE)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    if os.environ.get('SMOKE_REQUIRED') == '1':
        print('smoke: playwright not installed, and SMOKE_REQUIRED=1', file=sys.stderr)
        sys.exit(2)
    print('smoke: playwright not installed, skipped')
    sys.exit(0)

from mtv.loops import Loop             # noqa: E402
from mtv.server import App, serve       # noqa: E402
import op_sessions                      # noqa: E402

FAKE = os.path.join(HERE, 'fake_loop_server.py')
SHOTS = os.environ.get('SMOKE_SHOTS')     # a directory: screenshots of the search, budget and notifications checks
GOLDEN = os.path.join(HERE, 'golden')


# 'basic' is a 10km 0.2 loop, with status.get (tests/golden_status/rich.json, M114) and its version
# in serverInfo (M12); 'mixed' a 10km 0.1.0 one: status.report's text, a git describe for its version.
STATUS = {'basic': ['--status', os.path.join(HERE, 'golden_status', 'rich.json'), '--server-version', '0.2.0'],
          'mixed': ['--server-version', 'v0.1.0-4-g1a2b3c4']}


def fake_loop(fixture):
    return Loop(fixture, fixture, '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--read-only',
                                                  '--golden', os.path.join(GOLDEN, fixture)]
                + STATUS.get(fixture, []))

VIEWS = ['#/', '#/status', '#/goals', '#/metrics', '#/cycles', '#/issues', '#/schedules', '#/settings', '#/launch',
         '#/cycle/2', '#/cycle/3', '#/task/1-1-0000-0000', '#/issue/2', '#/schedules/backup', '#/sessions',
         '#/session/cycle3-worker1-cccc', '#/session/cycle1-worker1-cccc', '#/gates']
QUOTED = {'id': 'e9-\'q"<b>-0000', 'type': 'escalation', 'title': 'Quoted id', 'assigner_session': 'c-cur',
          'assigner_role': 'curator', 'assignee_role': 'operator', 'severity': 'high', 'status': 'open',
          'created_at': '2026-11-20T12:00:00Z', 'answered_at': None, 'resolved_at': None}
MIXED = ['#/', '#/metrics', '#/cycles', '#/cycle/1', '#/cycle/11', '#/session/cycle12-worker1-k']


def ops_loop(path):
    """A loop whose fake server has write tools and the operator sessions of op_sessions."""
    return Loop('ops', 'ops', '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--golden', os.path.join(GOLDEN, 'basic'),
                                              '--sessions', op_sessions.write(path)])


# A schedule's run (its role is the schedule's name), and schedules with last runs and markup in their
# fields, for check_schedules (the fake's --sessions file: tests/fake_loop_server.py).
RUN = {'name': 'schedule-nightly-3-q8w1', 'role': 'nightly', 'cycle': None, 'status': 'done', 'kind': None,
       'handle': None, 'working_directory': None,
       'started_at': '2024-03-01T02:30:00Z', 'ended_at': '2024-03-01T02:31:05Z', 'cost_usd': None, 'credits': None}
SCHEDULES = {
    'nightly': {'name': 'nightly', 'times': ['30 2 * * *'], 'timezone': 'Europe/Oslo',
                'prompt': 'prompts/<img src=x onerror=window.PWNED=1>.md', 'timeout': 600, 'enabled': True,
                'due_at': '2099-03-02T01:30:00Z', 'last_session': 'schedule-nightly-3-q8w1', 'created_at': '2024-02-01T00:00:00Z',
                'last_started_at': RUN['started_at'], 'last_ended_at': RUN['ended_at'], 'last_status': 'done'},
    'gone-run': {'name': 'gone-run', 'times': ['@cycles 5'], 'timezone': None, 'prompt': 'prompts/review.md',
                 'timeout': None, 'enabled': True, 'due_at': None, 'last_session': 'schedule-gone-run-1-z9z9',
                 'created_at': '2024-02-01T00:00:00Z', 'last_started_at': None, 'last_ended_at': None,
                 'last_status': None},
}


def check_schedules(p, tmp, fails, ro_port):
    """The Schedules page: read-only without buttons; with actions on, run now and edit, each asking
    first, and a link to the launch page for a new schedule; a schedule's run on its session page,
    linking to its schedule by its role."""
    path = op_sessions.write(os.path.join(tmp, 'sched.json'))
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    d['sessions']['schedule-nightly-3-q8w1'] = {'row': RUN, 'removed': True, 'log': {
        'exists': True, 'truncated': False, 'events': [{'k': 'text', 't': 'nightly: 12 files'}, {'k': 'say', 't': 'All green.'}]}}
    d['schedules'] = SCHEDULES
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(d, f)
    loop = Loop('sch', 'sch', '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--golden', os.path.join(GOLDEN, 'basic'),
                                              '--sessions', path])
    app = App({'allow_actions': True, 'operator': 'alice', 'state_dir': os.path.join(tmp, 'state-sch')}, [loop])
    httpd = serve(app, '127.0.0.1', 0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    b = p.chromium.launch()
    page = b.new_page()
    errors, dialogs = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and errors.append(m.text))
    page.on('dialog', lambda dg: (dialogs.append(dg.message), dg.accept()))

    def ok(where, cond, detail=''):
        if errors:
            fails.append(f'{where}: {errors[:]}')
            errors.clear()
        if not cond:
            fails.append(f'{where}: {detail}')
        print(f'  {"ok  " if cond else "FAIL"} {where}')

    def row(name):
        return page.locator(f'#schtab tr[data-n="{name}"]')

    try:
        page.goto(f'http://127.0.0.1:{ro_port}/?loop=basic#/schedules')
        page.wait_for_selector('#schtab', timeout=10000)
        ok('schedules: one row each, read-only without buttons or the operator session line',
           page.locator('#schtab tr[data-n]').count() == 2 and page.locator('main button.b').count() == 0
           and page.locator('#schnew').count() == 0)
        ok('schedules: times with their timezone, disabled, never run',
           'Europe/Oslo' in row('backup').inner_text() and 'disabled' in row('backup').inner_text()
           and 'never run' in row('backup').inner_text() and 'UTC' in row('auditor').inner_text(), row('backup').inner_text())
        ok('sidebar: a Schedules link', page.locator('#tree .it.top:has-text("Schedules")').count() == 1
           and page.locator('#tree :text("Audits")').count() == 0)
        page.goto(f'http://127.0.0.1:{ro_port}/?loop=v03#/schedules')
        page.wait_for_selector('#schno', timeout=10000)
        ok('schedules: a loop\'s 10km without them needs an update', 'needs a 10km update' in page.inner_text('#schno'))

        page.goto(f'http://127.0.0.1:{port}/#/schedules/nightly')
        page.wait_for_selector('#schtab tr[data-n="nightly"]', timeout=10000)
        n = row('nightly')
        ok('schedules: the linked row is marked', 'on' in (n.get_attribute('class') or '').split())
        ok('schedules: markup in a prompt is text', page.evaluate('!window.PWNED') and n.locator('img').count() == 0
           and '<img' in n.inner_text(), n.inner_html()[:300])
        ok('schedules: the last run links to its session, with its status and duration',
           n.locator('a[href="#/session/schedule-nightly-3-q8w1"]').count() == 1 and 'done' in n.inner_text()
           and '1m' in n.inner_text(), n.inner_text())
        ok('schedules: a last run whose record is gone', 'record removed' in row('gone-run').inner_text()
           and 'after cycles' in row('gone-run').inner_text(), row('gone-run').inner_text())
        page.goto(f'http://127.0.0.1:{port}/#/session/schedule-nightly-3-q8w1')
        # the link needs the schedules, the log its own read: both, on one rendering of the page (a re-render keeps the log)
        page.wait_for_function("() => !!document.querySelector('main a[href=\"#/schedules/nightly\"]')"
                               " && (document.querySelector('#alog .say') || {}).textContent === 'All green.'", timeout=10000)
        got = page.evaluate("() => [document.querySelectorAll('main a[href=\"#/schedules/nightly\"]').length,"
                            " document.querySelector('#alog').innerText]")
        ok('session page: a run links to its schedule, from its role, and shows its agent.log',
           got[0] == 1 and 'nightly: 12 files' in got[1], got)
        held = page.evaluate("() => { render(); return document.querySelector('#alog').innerText }")
        ok('session page: a re-render keeps the agent.log shown while it is read again', 'nightly: 12 files' in held, held)
        kept = page.evaluate("""async () => { const f = window.fetch;
            window.fetch = (u, o) => /\\/log\\?/.test(String(u)) ? Promise.resolve(new Response(JSON.stringify({error: 'boom', unavailable: true}),
                {status: 503, headers: {'Content-Type': 'application/json'}})) : f(u, o);
            try { await loadLog('schedule-nightly-3-q8w1') } finally { window.fetch = f }
            return [document.querySelector('#alog').innerText, Object.keys(LOGH)] }""")
        ok('session page: a failed read keeps the log shown; one session\'s log kept', 'nightly: 12 files' in kept[0]
           and kept[1] == ['sch|schedule-nightly-3-q8w1'], kept)
        asked = []
        listen = lambda r: '/schedules' in r.url and asked.append(r.url)
        page.on('request', listen)
        page.goto(f'http://127.0.0.1:{port}/#/session/cycle3-worker1-cccc')
        page.wait_for_selector('#alog .say', timeout=10000)        # loaded: its record, then its agent.log
        page.remove_listener('request', listen)
        ok('session page: a fixed role\'s reads no schedules and links to none',
           asked == [] and page.locator('main a[href^="#/schedules"]').count() == 0
           and 'schedule' not in page.inner_text('main .kv'), asked)
        page.goto(f'http://127.0.0.1:{port}/#/schedules')
        page.wait_for_selector('#schtab', timeout=10000)
        row('nightly').locator('a:has-text("its sessions")').click()
        page.wait_for_selector('main .seg button.on[data-v="nightly"]', timeout=10000)
        ok('schedules: its sessions, on the sessions page filtered by its role; roles: fixed, then schedules',
           page.evaluate('SF.role') == 'nightly'
           and page.evaluate("[...document.querySelectorAll('main .seg')][0].innerText.split(/\\s+/)")
           == ['all', 'planner', 'worker', 'curator', 'operator', 'auditor', 'backup', 'gone-run', 'nightly'],
           page.evaluate("[...document.querySelectorAll('main .seg')][0].innerText"))

        page.goto(f'http://127.0.0.1:{port}/#/schedules')
        page.wait_for_selector('#schtab', timeout=10000)
        lanes = page.evaluate("""lanes([{role: 'zeta', n: 'z'}, {role: 'nightly', n: 's'}, {role: 'worker', n: 'cycle1-worker2-a'},
            {role: 'operator', n: 'operator-alice-x'}, {role: 'gone-run', n: 'g'}, {role: 'planner', n: 'p'},
            {role: 'auditor', n: 'auditor1-x'}, {role: 'alpha', n: 'a'}, {role: 'worker', n: 'cycle1-worker1-a'}])""")
        ok('timeline lanes: fixed roles, the schedules, then other roles by name',
           lanes == ['planner', 'worker 1', 'worker 2', 'operator', 'auditor', 'gone-run', 'nightly', 'alpha', 'zeta'], lanes)
        asked = page.evaluate("""async () => { const c = window.confirm, f = window.fetch, seen = [], posts = [];
            window.confirm = m => { seen.push(m); return false };
            window.fetch = (u, o) => { if (o && o.method === 'POST') posts.push(u); return f(u, o) };
            try { await schRun('backup'); schEdit('backup'); SED.times = '@hourly'; await schSave() }
            finally { window.confirm = c; window.fetch = f; SED = null; render() }
            return {seen: seen.length, posts} }""")
        ok('run now and edit: declining posts nothing', asked == {'seen': 2, 'posts': []}, asked)
        dialogs.clear()
        row('backup').locator('button:has-text("run now")').click()
        page.wait_for_selector('#toast:has-text("due now")', timeout=10000)
        ok('run now: asks first, then runs schedules.run',
           len(dialogs) == 1 and dialogs[0].startswith('Run schedule backup once, now?')
           and '10km schedule run backup' in dialogs[0], dialogs)
        row('backup').locator('button:has-text("edit")').click()
        page.wait_for_selector('#schform #sf-times', timeout=10000)
        ok('edit: the form has the schedule\'s fields', page.input_value('#sf-times') == '30 2 * * *\n@cycles 5'
           and page.input_value('#sf-tz') == 'Europe/Oslo' and page.input_value('#sf-prompt') == 'prompts/backup.md'
           and page.input_value('#sf-timeout') == '600' and not page.is_checked('#sf-en'))
        page.fill('#sf-times', '@hourly')
        page.check('#sf-en')
        page.fill('#sf-tz', '')
        page.fill('#sf-timeout', '')
        dialogs.clear()
        page.click('#sf-save')
        page.wait_for_selector('#toast:has-text("changed")', timeout=10000)
        ok('edit: asks first, sending only what changed; blank timezone and time-out clear them (null)', len(dialogs) == 1 and 'Change schedule backup?' in dialogs[0]
           and '"enabled":true' in dialogs[0] and '"times":["@hourly"]' in dialogs[0] and 'run' not in dialogs[0].split('Runs:')[0]
           and 'next due from now' in dialogs[0] and '"timezone":null' in dialogs[0]
           and '"timeout":null' in dialogs[0] and "timeout: none (the role's)" in dialogs[0], dialogs)
        page.wait_for_function("() => { const r = document.querySelector('#schtab tr[data-n=\"backup\"]'); "
                               "return r && r.innerText.includes('@hourly') && r.innerText.includes('enabled') && r.innerText.includes('UTC') }", timeout=10000)
        ok('edit: the row shows the change, the form is gone', page.locator('#schform').count() == 0)
        page.click('#schnew a')
        page.wait_for_function("() => location.hash === '#/launch'", timeout=10000)
        ok('schedules: a new one is made in an operator session, the launch page', page.locator('#lb').count() == 1)
    finally:
        b.close()
        httpd.shutdown()
        app.close()


# An open backlog item whose title and severity carry markup, for check_issues: the severity control
# shows them as text.
MARKUP = {'id': 12, 'type': 'backlog', 'title': '<img src=x onerror=window.PWNED=1> markup', 'description': 'd',
          'assigner_session': None, 'assigner_role': 'operator', 'assignee_role': 'planner',
          'severity': '"><img src=x onerror=window.PWNED=2>', 'status': 'open', 'created_at': '2024-03-01T12:20:00Z',
          'answered_at': None, 'resolved_at': None}


def check_issues(p, tmp, fails, ro_port):
    """Issue management with actions on, for any issue (a backlog item here): the record's severity, urgent_if
    and assignee, sent by its update (issues.update, M117), and answer and resolve, each with a text and asking first; the issues
    list's severity control; a loop whose 10km lacks issues.update has it disabled with why; and,
    read-only, no controls."""
    path = op_sessions.write(os.path.join(tmp, 'issues.json'))
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    d['issues'].append(MARKUP)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(d, f)
    old = op_sessions.write(os.path.join(tmp, 'issues-old.json'))
    argv = lambda f, *x: [sys.executable, FAKE, 'mcp', '--golden', os.path.join(GOLDEN, 'basic'), '--sessions', f, *x]
    app = App({'allow_actions': True, 'operator': 'alice', 'state_dir': os.path.join(tmp, 'state-iss')},
              [Loop('iss', 'iss', '<ROOT>', argv=argv(path)),
               Loop('old', 'old', '<ROOT>', argv=argv(old, '--drop', 'issues.update', '--drop', 'issues.create'))])
    httpd = serve(app, '127.0.0.1', 0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    b = p.chromium.launch()
    page = b.new_page()
    errors, dialogs = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and errors.append(m.text))
    page.on('dialog', lambda dg: (dialogs.append(dg.message), dg.accept()))
    item = op_sessions.BACKLOG_ISSUE

    def ok(where, cond, detail=''):
        if errors:
            fails.append(f'{where}: {errors[:]}')
            errors.clear()
        if not cond:
            fails.append(f'{where}: {detail}')
        print(f'  {"ok  " if cond else "FAIL"} {where}')

    def stored():
        with open(path, encoding='utf-8') as f:
            return next(i for i in json.load(f)['issues'] if i['id'] == item)

    def buttons():
        return page.locator('#ictl button').all_text_contents()

    try:
        page.goto(f'http://127.0.0.1:{ro_port}/?loop=basic#/issue/3')
        page.wait_for_selector('main .crumb', timeout=10000)
        ok('issue page, read-only: no controls for a backlog item',
           page.locator('main select, main textarea, main button').count() == 0 and page.locator('#ictl').count() == 0)
        page.goto(f'http://127.0.0.1:{ro_port}/?loop=basic#/issue/2')
        page.wait_for_selector('main textarea#ans-2', timeout=10000)
        ok('issue page, read-only: an escalation to you keeps its box, disabled, and no severity control',
           page.is_disabled('textarea#ans-2') and page.locator('main select').count() == 0)
        page.goto(f'http://127.0.0.1:{port}/?loop=iss#/issue/{item}')
        page.wait_for_selector('#irec select#rec-sev', timeout=10000)
        ok('issue page: a backlog item has its record\'s controls, a text, answer and resolve',
           page.input_value('#rec-sev') == 'low' and page.is_enabled('#rec-sev') and page.input_value('#rec-who') == 'planner'
           and page.locator(f'textarea#ans-{item}').count() == 1 and buttons() == ['answer', 'resolve'], buttons())
        asked = page.evaluate("""async () => { const c = window.confirm, f = window.fetch, seen = [], posts = [];
            window.confirm = m => { seen.push(m); return false };
            window.fetch = (u, o) => { if (o && o.method === 'POST') posts.push(u); return f(u, o) };
            const id = document.querySelector('#rec-go').dataset.id;
            try { RD.severity = 'blocking'; await recSave(id);
                  document.querySelector('#ictl textarea').value = 'x'; await answerI(id); await answerI(id, 1) }
            finally { window.confirm = c; window.fetch = f; document.querySelector('#ictl textarea').value = ''; RD = null; render() }
            return {seen, posts, value: document.querySelector('#rec-sev').value} }""")
        ok('update, answer and resolve ask first; declining posts nothing and keeps the severity',
           len(asked['seen']) == 3 and asked['posts'] == [] and asked['value'] == 'low' and stored()['severity'] == 'low'
           and asked['seen'][1].startswith(f'Answer issue{item} for the planner?')
           and asked['seen'][2].startswith(f'Resolve issue{item}?'), asked)
        dialogs.clear()
        page.select_option('#rec-sev', 'high')
        page.click('#rec-go')
        page.wait_for_selector('#toast:has-text("updated")', timeout=10000)
        ok('update: asks first, naming the change and the command, then runs issues.update',
           len(dialogs) == 1 and 'severity: low → high' in dialogs[0]
           and f"msm issue update {item} '{{\"severity\":\"high\"}}'" in dialogs[0] and stored()['severity'] == 'high',
           (dialogs, stored()))
        page.wait_for_function("() => { const s = document.querySelector('#rec-sev'); return s && !s.disabled && s.value === 'high' }",
                               timeout=10000)
        ok('update: the page shows the new severity', page.input_value('#rec-sev') == 'high')
        held = page.evaluate("""() => { const f = window.fetch, c = window.confirm; window.POSTS = 0; window.confirm = () => true;
            window.fetch = (u, o) => { if (!(o && o.method === 'POST')) return f(u, o); window.POSTS++;
                return new Promise(ok => { window.RELEASE = () => ok(f(u, o)) }) };
            window.restore = () => { window.fetch = f; window.confirm = c };
            const id = document.querySelector('#rec-go').dataset.id; RD.severity = 'blocking'; window.P = recSave(id);
            RD.severity = 'low'; window.P2 = recSave(id);
            const t = document.querySelector('#ictl textarea'); t.value = 'x'; window.P3 = answerI(t.id.slice(4), 0); t.value = '';
            return {posts: window.POSTS, disabled: [...document.querySelectorAll('#ictl button, #irec select, #irec input, #irec button')].map(e => e.disabled)} }""")
        ok('pending: the issue\'s controls are disabled, and a second submission is ignored',
           held == {'posts': 1, 'disabled': [True] * 6}, held)
        page.evaluate(f"switchLoop('old'); go('issue', '{item}')")
        page.wait_for_function("() => S && LOOP === 'old' && document.querySelector('#ictl button') !== null", timeout=10000)
        ok("pending: switching loops mid-request leaves the other loop's controls enabled",
           buttons() == ['answer', 'resolve'] and page.is_enabled('#ictl button:has-text("answer")')
           and page.evaluate(f"PENDING.has('iss:{item}') && !pend('{item}')"))
        page.evaluate(f"switchLoop('iss'); go('issue', '{item}')")
        page.wait_for_function("() => S && LOOP === 'iss' && document.querySelector('#rec-sev') !== null", timeout=10000)
        ok('pending: back on its loop, the issue\'s controls are drawn disabled',
           page.is_disabled('#rec-sev') and page.is_disabled('#rec-go') and page.is_disabled('#ictl button:has-text("answer")'))
        left = page.evaluate("async () => { RELEASE(); await Promise.all([P, P2, P3]); restore(); return [PENDING.size, POSTS] }")
        page.wait_for_function("() => { const s = document.querySelector('#rec-sev'); return s && !s.disabled "
                               "&& s.value === 'blocking' }", timeout=10000)
        ok('done: the controls are enabled again and the page shows the loop\'s new severity',
           left == [0, 1] and stored()['severity'] == 'blocking' and page.is_enabled('#ictl button:has-text("answer")'), left)
        page.evaluate("""async () => { const f = window.fetch, c = window.confirm; window.confirm = () => true;
            window.fetch = (u, o) => o && o.method === 'POST' ? Promise.reject(new TypeError('network down')) : f(u, o);
            RD.severity = 'low';
            try { await recSave(document.querySelector('#rec-go').dataset.id) } finally { window.fetch = f; window.confirm = c } }""")
        page.wait_for_function("() => { const s = document.querySelector('#rec-sev'); return s && !s.disabled "
                               "&& s.value === 'low' }", timeout=10000)
        ok('a failed request: an error, the controls enabled, the edit kept to try again (the loop unchanged)',
           'network down' in page.inner_text('#toast') and stored()['severity'] == 'blocking')
        page.evaluate("() => { RD = null; render() }")
        flight = page.evaluate("""async () => { const f = window.fetch, during = [];
            const ctl = () => [...document.querySelectorAll('#ictl button, #irec select, #irec input, #irec button')].map(e => e.disabled);
            window.fetch = (u, o) => { if (o && o.method === 'POST') during.push(ctl()); return f(u, o) };
            const t = document.querySelector('#ictl textarea');
            try { t.value = 'FAIL'; await answerI(t.id.slice(4), 0) } finally { window.fetch = f }
            return {during, kept: t.value} }""")
        page.wait_for_function("() => " + "[...document.querySelectorAll('#ictl button, #irec select, #irec input, #irec button')].map(e => e.disabled)" + ".every(d => !d)", timeout=10000)
        ok('a refused answer: the controls disabled while it runs and enabled after, the text kept',
           flight == {'during': [[True] * 6], 'kept': 'FAIL'} and stored()['status'] == 'open', flight)
        page.fill(f'textarea#ans-{item}', '')
        page.select_option('#rec-sev', 'low')
        page.fill('#rec-urg', 'the gate fails twice')
        page.select_option('#rec-who', 'backup')
        declined = page.evaluate("""async () => { const c = window.confirm, seen = []; window.confirm = m => { seen.push(m); return false };
            try { await recSave(document.querySelector('#rec-go').dataset.id) } finally { window.confirm = c }
            render(); return [seen, document.querySelector('#rec-sev').value, document.querySelector('#rec-who').value] }""")
        ok('update declined: nothing sent; the three changes named, still there to change', stored()['severity'] == 'blocking'
           and declined[1:] == ['low', 'backup'] and 'urgent if: none → the gate fails twice' in declined[0][0]
           and 'assigned to: planner → backup' in declined[0][0], declined)
        page.evaluate("() => { RD = null; render() }")
        dialogs.clear()
        page.click('#ictl button:has-text("resolve")')
        page.wait_for_selector('#toast:has-text("resolution first")', timeout=10000)
        ok('resolve: a text is required, nothing asked', dialogs == [] and stored()['status'] == 'open')
        page.fill(f'textarea#ans-{item}', 'Leave config.env as it is')
        page.click('#ictl button:has-text("answer")')
        page.wait_for_function("() => document.querySelector('.fsm .now') && document.querySelector('.fsm .now').textContent === 'answered'",
                               timeout=10000)
        ok('answer: asks first, then the item is answered, and can only be resolved, its box empty',
           len(dialogs) == 1 and stored()['status'] == 'answered' and buttons() == ['resolve']
           and page.input_value(f'textarea#ans-{item}') == ''
           and 'comes back to you, who raised it' in dialogs[0], (dialogs, buttons()))
        page.fill(f'textarea#ans-{item}', 'Done')
        page.click('#ictl button:has-text("resolve")')
        page.wait_for_function("() => document.querySelector('.fsm .now') && document.querySelector('.fsm .now').textContent === 'resolved'",
                               timeout=10000)
        ok('resolve: the item is closed, with the operator, and has no controls left',
           stored()['resolution'] == 'Done\n\n(by alice via mtv)' and page.locator('#ictl').count() == 0, stored())
        page.goto(f'http://127.0.0.1:{port}/?loop=iss#/issues')
        page.wait_for_selector('main tr.r', timeout=10000)
        rows = page.evaluate("""() => [...document.querySelectorAll('main tr.r')].map(r => [r.dataset.a,
            r.querySelector('select.sevsel') ? r.querySelector('select.sevsel').value : null, r.cells[3].textContent])""")
        ok('issues list: open and answered rows have a severity control; closed ones the tag',
           all((sel is not None) == (st in ('open', 'answered')) for _, sel, st in rows) and any(s for _, s, _ in rows)
           and not any(a == str(item) and sel for a, sel, _ in rows), rows)
        sel = page.locator(f'main tr.r[data-a="{MARKUP["id"]}"] select.sevsel')
        ok('issues list: markup in a title and a severity is text', page.evaluate('!window.PWNED')
           and page.locator('main tr.r img').count() == 0 and sel.input_value() == MARKUP['severity'])
        sel.click()
        ok('issues list: the severity control opens no issue', page.evaluate('location.hash') == '#/issues')
        q = op_sessions.QUESTION_ISSUE
        page.goto(f'http://127.0.0.1:{port}/?loop=iss#/issue/{q}')
        page.wait_for_selector(f'textarea#ans-{q}', timeout=10000)
        page.evaluate(f"""() => {{ const f = window.fetch;
            window.fetch = (u, o) => o && o.method === 'POST' ? new Promise(ok => {{ window.RELEASE = () => ok(f(u, o)) }}) : f(u, o);
            window.restore = () => {{ window.fetch = f }};
            document.getElementById('ans-{q}').value = 'CC BY 4.0'; window.P = answerI('{q}', 0) }}""")
        page.evaluate(f"switchLoop('old'); go('issue', '{q}')")
        page.wait_for_function(f"() => S && LOOP === 'old' && document.getElementById('ans-{q}') !== null", timeout=10000)
        page.fill(f'textarea#ans-{q}', 'kept in old')
        r = page.evaluate("async () => { RELEASE(); await P; restore(); return PENDING.size }")
        with open(path, encoding='utf-8') as f:
            answered = next(i for i in json.load(f)['issues'] if i['id'] == q)['status']
        ok("an answer done after a loop switch clears its own box only, not the other loop's same-id issue",
           r == 0 and answered == 'answered' and page.input_value(f'textarea#ans-{q}') == 'kept in old',
           (r, answered, page.input_value(f'textarea#ans-{q}')))
        page.goto(f'http://127.0.0.1:{ro_port}/?loop=basic#/issues')
        page.wait_for_selector('main tr.r', timeout=10000)
        ok('read-only: no + backlog, new issue or follow up', page.locator('#newbl, #newiss').count() == 0)
        page.goto(f'http://127.0.0.1:{port}/?loop=iss#/')
        page.wait_for_selector('#newbl', timeout=10000)
        ok('sidebar: + backlog directly under + launch session, secondary',
           page.evaluate("() => { const b = document.querySelector('#newbl'); return b.parentNode.previousElementSibling.matches('button.launch') "
                         "&& b.classList.contains('sec') && !b.disabled }"))
        page.click('#newbl')
        page.wait_for_selector('#niform', timeout=10000)
        page.wait_for_function("() => document.querySelectorAll('#ni-who option').length >= 4", timeout=10000)   # + schedules
        who = page.locator('#ni-who option').evaluate_all('os => os.map(o => o.value)')
        ok('+ backlog: the form, a backlog item for the planner, low; for planner, curator or a schedule',
           page.evaluate('location.hash') == '#/newissue' and page.input_value('#ni-type') == 'backlog'
           and page.input_value('#ni-who') == 'planner' and page.input_value('#ni-sev') == 'low'
           and who[:2] == ['planner', 'curator'] and {'auditor', 'backup'} <= set(who), who)
        dialogs.clear()
        page.click('#ni-go')
        page.wait_for_selector('#toast:has-text("Give it a title")', timeout=10000)
        ok('new issue: a title is required, nothing asked', dialogs == [])
        title = '<img src=x onerror=window.PWNED=3> licence'
        page.fill('#ni-type', 'question')
        page.select_option('#ni-who', 'curator')
        page.select_option('#ni-sev', 'high')
        page.fill('#ni-title', title)
        page.fill('#ni-desc', 'Which one?')
        page.fill('#ni-urgent', 'a release is due')
        page.click('#ni-go')
        page.wait_for_function("() => /^#\\/issue\\/\\d+$/.test(location.hash) && document.querySelector('main h1') !== null", timeout=10000)
        with open(path, encoding='utf-8') as f:
            made = json.load(f)['issues'][-1]
        ok('new issue: asks first, naming the command, then opens the new issue\'s page',
           len(dialogs) == 1 and dialogs[0].startswith('Create a question for the curator?') and 'msm issue create' in dialogs[0]
           and page.evaluate('location.hash') == f"#/issue/{made['id']}"
           and (made['type'], made['title'], made['assignee_role'], made['severity'], made['description'], made['urgent_if'])
           == ('question', title, 'curator', 'high', 'Which one?', 'a release is due'), (dialogs, made))
        ok('new issue: its title, with markup, is text', page.inner_text('main h1') == title and page.evaluate('!window.PWNED')
           and page.locator('main img').count() == 0)
        page.goto(f'http://127.0.0.1:{port}/?loop=iss#/issues')
        page.wait_for_selector('#newiss', timeout=10000)
        page.click('#newiss')
        page.wait_for_selector('#niform', timeout=10000)
        ok('issues page: new issue opens the form, fresh', page.input_value('#ni-title') == ''
           and page.input_value('#ni-type') == 'backlog' and page.input_value('#ni-who') == 'planner')
        page.fill('#ni-title', 'FAIL')
        held = page.evaluate("""() => { const f = window.fetch, c = window.confirm; window.POSTS = 0; window.confirm = () => true;
            window.fetch = (u, o) => { if (!(o && o.method === 'POST')) return f(u, o); window.POSTS++;
                return new Promise(ok => { window.RELEASE = () => ok(f(u, o)) }) };
            window.restore = () => { window.fetch = f; window.confirm = c };
            window.P = niSave(); window.P2 = niSave();
            return {posts: POSTS, disabled: document.querySelector('#ni-go').disabled && document.querySelector('#ni-title').disabled} }""")
        ok('new issue: the form is disabled while it is made, and a second submission is ignored',
           held == {'posts': 1, 'disabled': True}, held)
        page.evaluate("async () => { RELEASE(); await Promise.all([P, P2]); restore() }")
        page.wait_for_function("() => { const b = document.querySelector('#ni-go'); return b && !b.disabled }", timeout=10000)
        ok('new issue refused: the form stays, enabled, with its fields', page.evaluate('location.hash') == '#/newissue'
           and page.input_value('#ni-title') == 'FAIL' and 'refused' in page.inner_text('#toast'))
        page.goto(f'http://127.0.0.1:{port}/?loop=iss#/issue/{op_sessions.QUESTION_ISSUE}')
        page.wait_for_selector('#followup', timeout=10000)
        page.click('#followup')
        page.wait_for_selector('#niform', timeout=10000)
        ok('follow up: a backlog item for the planner, its description naming the issue',
           page.input_value('#ni-type') == 'backlog' and page.input_value('#ni-who') == 'planner'
           and page.input_value('#ni-desc') == f'Follow-up to issue{op_sessions.QUESTION_ISSUE}: ' and page.input_value('#ni-title') == '')
        page.evaluate("switchLoop('old'); go('newissue')")
        page.wait_for_function("() => S && LOOP === 'old' && document.querySelector('#niform') !== null", timeout=10000)
        ok("follow up's form stays with its loop: another loop's New issue is a blank backlog form",
           page.input_value('#ni-desc') == '' and page.input_value('#ni-type') == 'backlog'
           and page.input_value('#ni-who') == 'planner' and page.input_value('#ni-title') == '', page.input_value('#ni-desc'))
        page.goto(f'http://127.0.0.1:{port}/?loop=old#/issues')
        page.wait_for_selector('#newiss', timeout=10000)
        ok('an older 10km: + backlog and new issue disabled, with why',
           page.is_disabled('#newbl') and 'issues.create' in (page.get_attribute('#newbl', 'title') or '')
           and page.is_disabled('#newiss') and 'issues.create' in (page.get_attribute('#newiss', 'title') or ''))
        page.goto(f'http://127.0.0.1:{port}/?loop=old#/newissue')
        page.wait_for_selector('#niform', timeout=10000)
        ok('an older 10km: the form says why, disabled', 'issues.create' in page.inner_text('#niro') and page.is_disabled('#ni-go'))
        page.goto(f'http://127.0.0.1:{port}/?loop=old#/issue/{item}')
        page.wait_for_selector('#irec #recro', timeout=10000)
        ok("an older 10km: the record's values as text, with why; answer and resolve stay",
           page.locator('#irec select, #irec input, #irec button').count() == 0 and 'issues.update' in page.inner_text('#recro')
           and page.is_disabled('#followup') and buttons() == ['answer', 'resolve'] and page.is_enabled('#ictl button:has-text("resolve")'))
        page.goto(f'http://127.0.0.1:{port}/?loop=old#/issues')
        page.wait_for_selector('main tr.r', timeout=10000)
        ok('an older 10km: the issues list has no severity control', page.locator('main select.sevsel').count() == 0)
    finally:
        b.close()
        httpd.shutdown()
        app.close()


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
        page.wait_for_selector('#sess tr.op [data-state]', timeout=10000)
        evil = page.evaluate("""() => md('hi \\u0000' + btoa('<img src=x onerror=alert(1)>') + '\\u0000 `<b>`')""")
        ok('md(): no raw HTML through its code-span marker', '<img' not in evil and '&lt;b&gt;' in evil, evil)
        ok('dashboard: no separate operator sessions box', page.locator('#ops').count() == 0
           and 'OPERATOR SESSIONS' not in page.locator('main h2').all_text_contents())
        ok('dashboard sessions: operator sessions with their state',
           page.locator('#sess tr.op').count() == 10 and page.locator('#sess tr.op [data-state]').count() == 10)
        fail = page.locator(f'#sess tr.op[data-a="{op_sessions.FAIL}"]')
        ok('dashboard sessions: an operator session\'s exit code, user and kind',
           'agent exited 3' in fail.inner_text() and 'alice' in fail.inner_text() and 'one-shot' in fail.inner_text(),
           fail.inner_text())
        ok('dashboard sessions: commits ahead and uncommitted',
           '↑2' in page.inner_text(f'#sess tr.op[data-a="{op_sessions.RUN}"]')
           and '2 uncommitted' in page.inner_text(f'#sess tr.op[data-a="{op_sessions.RUN}"]'))
        fail.click()
        page.wait_for_selector('#opstate', timeout=10000)
        ok('dashboard sessions: an operator session\'s row opens its page with its buttons',
           page.evaluate('location.hash') == f'#/session/{op_sessions.FAIL}'
           and page.locator('#opbtn button').all_text_contents() == ['stop agent', 'cancel session'])
        page.goto(f'http://127.0.0.1:{port}/#/')
        page.wait_for_selector('#sess tr.op [data-state]', timeout=10000)
        heads = page.locator('main h2').all_text_contents()
        ok('dashboard: sessions before repositories',
           heads.index('SESSIONS') < heads.index('REPOSITORIES') if 'SESSIONS' in heads and 'REPOSITORIES' in heads
           else False, repr(heads))
        ok('dashboard: an escalation title opens it', page.locator('.escb .t a[href*="#/issue/"]').count() > 0)
        ok('dashboard: other escalations as a table', page.locator('#oesc tr.r').count() > 0)
        side = page.inner_text('.escside')
        ok('needs you: the open escalations to the operator, headed Issue <id>',
           page.locator('.escside .esci').count() == 2 and 'Issue 2' in side and 'issue2' not in side
           and f'Issue {op_sessions.ESC_ISSUE}' in side and f'Issue {op_sessions.QUESTION_ISSUE}' not in side, side)
        ok('dashboard: an escalation box is headed Issue <id>',
           page.locator('.escb:has(textarea#ans-2) .m b').first.inner_text() == 'Issue 2')
        asked = page.evaluate("""async () => { const c = window.confirm, f = window.fetch, seen = [], posts = [];
            window.confirm = m => { seen.push(m); return false };
            window.fetch = (u, o) => { if (o && o.method === 'POST') posts.push(u); return f(u, o) };
            document.getElementById('ans-2').value = 'Closed';
            try { await answerI('2', 1) } finally { window.confirm = c; window.fetch = f;
                document.getElementById('ans-2').value = '' }
            return {seen, posts} }""")
        ok('resolve asks first, and declining posts nothing',
           len(asked['seen']) == 1 and asked['seen'][0].startswith('Resolve issue2?') and asked['posts'] == [], asked)
        n = page.evaluate("openEsc().length")
        page.wait_for_function("document.getElementById('favicon').href.startsWith('data:image/png')", timeout=5000)
        ok('tab: escalations to you in the title and as a dot on the icon',
           page.title().startswith(f'({n}) mtv') and n > 0, page.title())
        red = page.evaluate("""() => new Promise(ok => { const i = new Image(); i.onload = () => {
            const c = document.createElement('canvas'); c.width = c.height = 64; const g = c.getContext('2d');
            g.drawImage(i, 0, 0); ok(Array.from(g.getImageData(50, 14, 1, 1).data.slice(0, 3))) };
            i.src = document.getElementById('favicon').href })""")
        ok('tab: the dot is red for a blocking escalation', red == [229, 72, 77], red)
        page.evaluate("S.escalations = S.escalations.filter(x => x.assignee_role !== 'operator'); flag()")
        page.wait_for_function("!document.title.startsWith('(')", timeout=5000)
        page.wait_for_function("""() => new Promise(ok => { const i = new Image(); i.onload = () => {
            const c = document.createElement('canvas'); c.width = c.height = 64; const g = c.getContext('2d');
            g.drawImage(i, 0, 0); const d = g.getImageData(50, 14, 1, 1).data; ok(!(d[0] === 229 && d[1] === 72)) };
            i.src = document.getElementById('favicon').href })""", timeout=5000)
        ok('tab: the dot goes when no escalation is left', not page.title().startswith('(')
           and page.evaluate("document.getElementById('favicon').href.startsWith('data:image/png')"), page.title())
        page.goto(f'http://127.0.0.1:{port}/#/issues')
        page.wait_for_selector('#itypes', timeout=10000)
        types = page.locator('#itypes button').all_text_contents()
        ok("issues: the type filter offers the loop's other types", types == ['all', 'escalation', 'backlog', 'question'],
           types)
        page.click('#itypes button[data-v="question"]')
        page.wait_for_function("() => document.querySelectorAll('main tr.r').length === 1", timeout=10000)
        ok('issues: filtered by another type, rows led by the bare id', 'Which licence' in page.inner_text('main table')
           and page.inner_text('main tr.r td:first-child').strip() == str(op_sessions.QUESTION_ISSUE),
           page.inner_text('main tr.r td:first-child'))
        page.click('main tr.r')
        page.wait_for_selector(f'textarea#ans-{op_sessions.QUESTION_ISSUE}', timeout=10000)
        crumb = page.inner_text('.crumb')
        ok('issue page: #/issue/<id>, headed Issue <id>, with its type',
           page.evaluate('location.hash') == f'#/issue/{op_sessions.QUESTION_ISSUE}'
           and f'QUESTION Issue {op_sessions.QUESTION_ISSUE}' in crumb, crumb)
        page.fill(f'textarea#ans-{op_sessions.QUESTION_ISSUE}', 'CC BY 4.0')
        page.click('main button:has-text("answer")')
        page.wait_for_function("() => document.querySelector('#toast').textContent.includes('answered')", timeout=10000)
        with open(os.path.join(tmp, 'state-ops', 'actions.jsonl'), encoding='utf-8') as f:
            argv = json.loads(f.readlines()[-1])['argv']
        ok('issue page: answer sends the integer id', argv[:4] == ['msm', 'issue', 'update', str(op_sessions.QUESTION_ISSUE)],
           argv)
        page.goto(f'http://127.0.0.1:{port}/#/')
        page.wait_for_selector('#sess tr.op [data-state]', timeout=10000)
        page.reload()
        page.evaluate("localStorage.removeItem('mtv-tmode')")
        page.reload()
        page.wait_for_selector('th.tog', timeout=10000)
        before = page.inner_text('main')
        page.click('th.tog >> nth=0')
        page.wait_for_function("document.querySelector('.rt') !== null", timeout=10000)
        ok('dashboard: a start-time header toggles to how long ago', ' ago' in page.inner_text('main') and
           page.evaluate("localStorage.getItem('mtv-tmode')") == 'rel', before[:200])
        page.click('th.tog >> nth=0')
        page.wait_for_function("localStorage.getItem('mtv-tmode') === 'abs'", timeout=10000)
        for name, state in op_sessions.STATES.items():
            page.goto(f'http://127.0.0.1:{port}/#/session/{name}')
            page.wait_for_selector('#opstate', timeout=10000)
            got = page.get_attribute('#opstate', 'data-state')
            buttons = page.locator('#opbtn button').count()
            # closed ones are history (no actions); a done one waits for the Curator (cancel only); no
            # mark done: the agent marks its session done
            want = (0 if state in ('merged', 'removed', 'closed', 'cancelled') else 2 if name == op_sessions.TERMR
                    else 1 if state == 'done' else 2)   # done: cancel, and stop while its agent runs
            ok(f'ops session {state:10} {name}', got == state and buttons == want,
               f'state {got}, {buttons} buttons')
        kept = {}
        for name in (op_sessions.RUN, op_sessions.EXIT):    # what cancel's confirmation lists
            page.goto(f'http://127.0.0.1:{port}/#/session/{name}')
            page.wait_for_selector('#opstate', timeout=10000)
            kept[name] = page.evaluate(f'opBranches(OPS[{name!r}])')
        ok('ops cancel names the curated branch (curated_branch; main_branch from 10km 0.2.x)',
           kept == {op_sessions.RUN: [f'loop: {op_sessions.RUN} (2 commits not on trunk)', f'project: {op_sessions.RUN}'],
                    op_sessions.EXIT: [f'loop: {op_sessions.EXIT} (1 commit not on release)',
                                       f'project: {op_sessions.EXIT}']}, kept)
        unset = page.evaluate("opBranches({worktrees: {repos: [{repo: 'loop', branch: 'b', ahead: 1, curated_branch: ''},"
                              " {repo: 'project', branch: 'b', ahead: 2}]}})")   # unset (''); neither field
        ok('ops cancel, curated branch unset or not sent: says so',
           unset == ['loop: b (1 commit not on the curated branch)', 'project: b (2 commits not on the curated branch)'],
           unset)
        page.goto(f'http://127.0.0.1:{port}/#/session/{op_sessions.FAIL}')
        page.wait_for_selector('#opstate', timeout=10000)
        ok('ops one-shot exit code', page.text_content('#opstate') == 'agent exited 3', page.text_content('#opstate'))
        page.goto(f'http://127.0.0.1:{port}/#/session/{op_sessions.CANC}')
        page.wait_for_selector('#opcancel', timeout=10000)
        main = page.inner_text('main')
        ok('ops cancelled: kept branches, not merged',
           page.locator('#opbranches tr').count() == 3 and 'COMMITS ON THE CURATED BRANCH' not in main and 'merged' not in
           page.text_content('#opstate') and page.locator('#opbtn').count() == 0, main[:300])
        page.goto(f'http://127.0.0.1:{port}/#/launch')
        page.wait_for_selector('#lb', timeout=10000)
        ok('ops launch page, empty: launch disabled, and back, not cancel', page.is_disabled('#lb')
           and page.locator('main button', has_text='back').count() == 1
           and page.locator('main button', has_text='cancel').count() == 0)
        page.fill('#u', 'alice')
        page.fill('#msg', 'Fix the plan, then mark the session done')
        cmd = page.text_content('#lcmd')
        ok('ops launch page: the command', "10km session start alice --detach -- 'Fix the plan" in cmd, cmd)
        page.click('#lb')
        page.wait_for_selector('#opstate[data-state=running]', timeout=10000)
        ok('ops launch opens the new session', '#/session/operator-alice-' in page.url, page.url)
        page.click('#opbtn button:has-text("stop agent")')
        page.wait_for_selector('#opstate[data-state=exited]', timeout=15000)
        ok('ops stop agent: agent exited 143', page.text_content('#opstate') == 'agent exited 143')
        page.click('#opbtn button:has-text("cancel session")')
        page.wait_for_url(lambda u: u.endswith('#/'), timeout=10000)  # ?loop=ops#/
        ok('ops cancel: back on the dashboard', 'cancelled' in page.inner_text('main'))
        check_terminal(page, b, port, ok)
        page.goto(f'http://127.0.0.1:{ro_port}/#/launch')
        page.wait_for_selector('#lb', timeout=10000)
        ok('read-only launch page: disabled with the reason', page.is_disabled('#lb') and page.locator('#lro').count() == 1)
    except Exception as e:                      # a timeout: report it with the others
        ok('ops views', False, f'{type(e).__name__}: {e}')
    finally:
        b.close()
        httpd.shutdown()
        app.close()


XTERM = all(os.path.isfile(os.path.join(HERE, '..', 'mtv', 'static', 'vendor', f)) for f in ('xterm.js', 'xterm.css'))
SCREEN = """() => { const b = TERM && TERM.x && TERM.x.buffer.active; if (!b) return '';
    const out = []; for (let i = 0; i < b.length; i++) out.push(b.getLine(i).translateToString(true));
    return out.join('\\n'); }"""


LEASES = []   # (page url, status, body) of every terminal-lease reply, for a failed wait's report


def watch_leases(page):
    def on(r):
        if '/action/terminal-lease' in r.url:
            try:
                body = r.text()[:200]
            except Exception as e:  # noqa: BLE001: the page may be gone
                body = repr(e)
            LEASES.append((page.url, r.status, body))
    page.on('response', on)


def wait_writer(page, timeout=10000):
    """Wait for this tab to hold the terminal's writer lease; on a time-out, say why:
    the page's terminal state and the last lease replies."""
    try:
        page.wait_for_selector('#tmode[data-writer=true]', timeout=timeout)
    except Exception:
        state = page.evaluate("""() => ({tt: typeof TT === 'function' ? TT() : null,
            term: TERM ? {name: TERM.name, writer: TERM.writer, lease: TERM.lease, alive: TERM.alive,
                          code: TERM.code, closed: TERM.closed, x: !!TERM.x} : null,
            mode: (document.querySelector('#tmode') || {}).outerHTML || null, url: location.href})""")
        raise AssertionError(f'no writer lease: {state}; lease replies: {LEASES[-6:]}')


def check_terminal(page, browser, port, ok):
    """spec §4 task B: the interactive session's terminal against the fake agent, which echoes.
    With xterm.js bundled: type and see the echo, a second tab read-only until it takes over.
    Without it: the plain-text terminal, escapes stripped, no input."""
    url = f'http://127.0.0.1:{port}/#/session/'
    watch_leases(page)
    page.goto(url + op_sessions.TERM)
    page.wait_for_selector('#tagent[data-alive=true]', timeout=10000)
    if XTERM:
        wait_writer(page)
        page.click('#term')
        page.keyboard.type('echo hi')
        page.keyboard.press('Enter')
        page.wait_for_function(f'({SCREEN})().includes("helloecho hi")', timeout=10000)   # after the log's "$ hello"
        page.wait_for_function(f'/echo hi\\n\\$/.test(({SCREEN})())', timeout=10000)      # Enter: the next prompt
        ok('terminal: typing shows the echo', 'helloecho hi' in page.evaluate(SCREEN))
        fitted = """() => { const d = TERM && TERM.fit && TERM.fit.proposeDimensions();
            return d ? {cols: TERM.x.cols, rows: TERM.x.rows, want: [d.cols, d.rows]} : null; }"""
        try:      # the fit lands once the renderer has measured the box: wait for it, don't read it once
            page.wait_for_function(f'(() => {{ const f = ({fitted})(); return !!f && f.cols === f.want[0] && f.rows === f.want[1] }})()',
                                   timeout=10000)
        except Exception:
            pass
        fit = page.evaluate(fitted)
        ok('terminal: fitted by the fit addon', bool(fit) and [fit['cols'], fit['rows']] == fit['want'], repr(fit))
        page.reload()
        wait_writer(page, 4000)    # well inside LEASE_TTL (15 s)
        ok('terminal: a reload keeps the tab typing', True)
        other = browser.new_page()
        watch_leases(other)
        other.on('dialog', lambda d: d.accept())
        other.goto(url + op_sessions.TERM)
        other.wait_for_selector('#tmode[data-writer=false]', timeout=10000)
        ok('terminal: a second tab is read-only, with take over', other.is_visible('#ttake'))
        other.click('#ttake')
        wait_writer(other)
        page.wait_for_selector('#tmode[data-writer=false]', timeout=15000)    # at its next renewal
        ok('terminal: take over makes the first tab read-only', True)
        other.close()
    else:
        page.wait_for_function("(document.querySelector('#tplain')||{}).textContent.includes('$ hello')", timeout=10000)
        text = page.text_content('#tplain')
        ok('terminal without xterm.js: plain text, escapes stripped', 'fake agent\n$ hello' in text and '\x1b' not in text,
           repr(text))
        ok('terminal without xterm.js: the note, no input',
           'is missing' in page.text_content('#tnote') and not page.is_visible('#ttake'))
        print('  skip terminal typing: xterm.js is not in mtv/static/vendor/')
    page.goto(url + op_sessions.TERMX)
    page.wait_for_selector('#trestart', state='visible', timeout=10000)
    ok('terminal: exit code shown', 'exited with code 1' in page.text_content('#tagent'))
    page.click('#trestart')
    page.wait_for_selector('#tagent[data-alive=true]', timeout=15000)
    ok('terminal: restart agent', True)
    page.goto(url + op_sessions.TERMD)            # the agent marked its session done, then exited
    page.wait_for_selector('#opdone', timeout=10000)
    page.wait_for_selector('#tagent[data-alive=false]', timeout=10000)
    ok('done interactive session: waits for the Curator, read-only terminal, only cancel',
       not page.is_visible('#trestart') and not page.is_visible('#ttake')
       and 'session is done' in page.text_content('#tmode') and page.locator('#tmode[data-writer=false]').count() == 1
       and page.locator('#opbtn button').all_text_contents() == ['cancel session'])
    page.goto(url + op_sessions.TERMR)            # marked done, its agent still at its prompt
    page.wait_for_selector('#opdone', timeout=10000)
    if XTERM:
        wait_writer(page)
    ok('done interactive session, agent running: typing, stop agent and cancel, no restart',
       'may still be running' in page.text_content('#opdone') and not page.is_visible('#trestart')
       and page.locator('#opbtn button').all_text_contents() == ['stop agent', 'cancel session'])
    page.goto(url + op_sessions.ESC)              # done, with an open escalation and a backlog item naming it
    page.wait_for_selector('#opdone', timeout=10000)
    issues = page.inner_text('#opissues')
    ok('done session with open issues naming it: just done, the issues listed',
       page.get_attribute('#opstate', 'data-state') == 'done' and 'couldn' not in page.inner_text('main')
       and 'Merge conflict' in issues and 'Follow up' in issues
       and 'backlog' in issues and page.locator('#opissues .lrow').count() == 2
       and page.locator('#opbtn button').all_text_contents() == ['cancel session'], issues)
    # ids and names reach go(), act() and opAct() through data attributes: quotes arrive intact
    page.evaluate("window.go = (v, a) => { window.WENT = [v, a] }; window.opAct = (k, n) => { window.OPPED = [k, n] }")
    page.click('.lrow:has-text("Merge conflict")')
    page.click('#opbtn button:has-text("cancel session")')
    went = page.evaluate('[window.WENT, window.OPPED]')
    ok('an issue id and a session name reach the handlers intact',
       went == [['issue', str(op_sessions.ESC_ISSUE)], ['cancel', op_sessions.ESC]], went)
    page.goto(f'http://127.0.0.1:{port}/#/launch')
    page.click('#lk-term')
    page.fill('#u', 'alice')
    ok('interactive launch: the command', '--terminal --cols' in page.text_content('#lcmd'))
    page.click('#lb')
    page.wait_for_selector('#tagent[data-alive=true]', timeout=10000)
    ok('interactive launch opens the session with its terminal', '#/session/operator-alice-' in page.url, page.url)
    page.evaluate("setLK('one')")


def check_status(page, port, fails):
    """The status view from status.get on a 10km 0.2 loop, the text report on a 0.1.0 one, and
    each loop's 10km version in the sidebar and on the settings page."""
    def ok(where, cond, detail=''):
        print(f'  {"ok  " if cond else "FAIL"} {where}')
        if not cond:
            fails.append(f'{where}: {detail}')

    page.goto(f'http://127.0.0.1:{port}/?loop=basic#/status')
    page.wait_for_selector('#stver', timeout=10000)
    more = page.inner_text('#stesc [data-more=esc]')
    ok('status.get: escalations and "and N more"', 'and 3 more: 1 high, 2 low' in more
       and page.locator('#stesc .lrow').count() == 4, more)
    ok('status.get: sessions, active and waiting', page.locator('#stsess tr.r').count() == 3,
       page.inner_text('#stsess')[:300])
    hostile = page.evaluate("""() => ({tags: document.querySelectorAll('#stesc b:not(.mono), main img, #stcycle i').length,
        pwned: !!window.PWNED, text: document.querySelector('main').innerText})""")
    ok('status.get: titles, headlines and subjects shown as text', hostile['tags'] == 0 and not hostile['pwned']
       and '<b>"alpha\'s"</b>' in hostile['text'] and '<img src=x' in hostile['text'], hostile['tags'])
    counts = page.inner_text('#stans')
    ok('status.get: the other open issues by role and type, as text',
       'other open issues' in counts and '· to worker' in counts and '2 review <i>x</i>' in counts
       and '· unassigned' in counts and page.locator('#stans i').count() == 0, counts)
    ok('status.get: an escalation of another type shows its type',
       page.locator('#stesc .lrow .tag', has_text='question').count() == 1 and 'issue9' in page.inner_text('#stesc'))
    sch = page.inner_text('#stsched')
    ok('status.get format 3: the schedules, when due and their last runs',
       page.locator('#stsched .lrow').count() == 3 and 'disabled' in sch and 'due after cycles' in sch
       and 'never run' in sch and 'expired' in sch and 'audits' not in page.inner_text('#stans')
       and '2 open issues assigned' in sch and '1 open issue assigned' in sch, sch)
    page.click('#stsched .lrow >> nth=1')
    page.wait_for_function("() => location.hash === '#/schedules/backup'", timeout=10000)
    page.goto(f'http://127.0.0.1:{port}/?loop=basic#/status')
    page.wait_for_selector('#stver', timeout=10000)
    with open(os.path.join(HERE, 'golden_status', 'rich-v1.json'), encoding='utf-8') as f:
        v1 = page.evaluate('g => statusPage(g)', json.load(f))
    ok('status.get format 1 (10km 0.3.x): its counts and ESCn names', 'escalations to other roles' in v1
       and 'open backlog items' in v1 and '>ESC1</b>' in v1, v1[:200])
    st = page.inner_text('#stloop')
    ok('status view: no empty cycles (10km dropped them), not even format 1\'s',
       'empty cycles' not in st and 'empty cycles' not in v1, st)
    page.click('#stesc [data-more=esc] a')
    page.wait_for_function("() => location.hash === '#/issues'", timeout=10000)
    ok('status.get: "list them" lists every open issue to the operator',
       page.evaluate('[IF.type, IF.status, IF.op]') == ['all', 'open', 'to'])
    page.goto(f'http://127.0.0.1:{port}/?loop=basic#/status')
    page.wait_for_selector('#stver', timeout=10000)
    page.click('#stesc .lrow >> nth=0')
    page.wait_for_function("() => location.hash === '#/issue/2'", timeout=10000)   # R409: ESC1 is issue2
    page.goto(f'http://127.0.0.1:{port}/?loop=basic#/status')
    page.wait_for_selector('#stver', timeout=10000)
    ok('status.get: the 10km version', page.inner_text('#stver') == '10km 0.2.0 (a1b2c3d)', page.inner_text('#stver'))
    ver = page.inner_text('#ver')
    ok('sidebar: mtv and 10km versions', ver.startswith('mtv ') and ver.endswith(' · 10km 0.2.0 (a1b2c3d)'), ver)
    page.goto(f'http://127.0.0.1:{port}/?loop=mixed#/status')
    page.wait_for_function("() => (document.querySelector('#rep') || {}).textContent === 'loop: running\\n'",
                           timeout=10000)
    ok('status.report: the text report on a 10km 0.1.0 loop', page.locator('#stver').count() == 0)
    page.wait_for_function("() => document.querySelector('#ver').textContent.includes('v0.1.0-4-g1a2b3c4')",
                           timeout=10000)
    page.goto(f'http://127.0.0.1:{port}/?loop=mixed#/settings')
    page.wait_for_selector('#about', timeout=10000)
    page.wait_for_function("() => document.querySelector('main').innerText.includes('10km 0.2.0 (a1b2c3d)')",
                           timeout=10000)
    rows = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.sloop')].map(
        r => [r.dataset.id, (r.querySelector('.tkv') || {}).textContent || null]))""")
    ok('settings: each loop with its 10km version, under Loops',
       rows.get('mixed') == '10km v0.1.0-4-g1a2b3c4' and rows.get('basic') == '10km 0.2.0 (a1b2c3d)', rows)
    about = page.inner_text('#about')
    ok('settings: Versions shows only mtv\'s', about.startswith('mtv') and '10km' not in about, about)
    prose = page.evaluate("() => [...document.querySelectorAll('main .setrow:not(.sloop) small, main div.dim, main p')]"
                          ".map(e => e.textContent)")
    ok('settings: labels and values, no explanations', prose == [], prose)


DONE_ESC = {'id': 50, 'type': 'escalation', 'title': 'done: the goals are met', 'assigner_session': 'c-cur',
            'assigner_role': 'curator', 'assignee_role': 'operator', 'severity': 'blocking', 'status': 'open',
            'created_at': '2026-11-20T12:00:00Z', 'answered_at': None, 'resolved_at': None,
            'description': 'The loop is done.'}


def stopped_loops(tmp):
    """'sdone': 'basic' stopped because it is done, with the Curator's done escalation, a blocking one;
    'sblk': 'basic' stopped with reason blocked; 'snone' stopped with no reason. Each with status.get's loop stopped likewise."""
    out = []
    for lid, reason in (('sdone', 'done'), ('sblk', 'blocked'), ('snone', '')):
        with open(os.path.join(HERE, 'golden_status', 'rich.json'), encoding='utf-8') as f:
            st = json.load(f)
        st['loop'].update(stopped=True, reason=reason)
        sp, ip = os.path.join(tmp, lid + '-status.json'), os.path.join(tmp, lid + '-issues.json')
        with open(sp, 'w', encoding='utf-8') as f:
            json.dump(st, f)
        with open(ip, 'w', encoding='utf-8') as f:
            json.dump({'sessions': {}, 'issues': [DONE_ESC] if reason == 'done' else []}, f)
        out.append(Loop(lid, lid, '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--read-only', '--stopped', reason,
                                                  '--status', sp, '--sessions', ip,
                                                  '--golden', os.path.join(GOLDEN, 'basic')]))
    return out


def check_stopped(page, port, fails):
    """A stopped loop is green (--page-green) when its reason is done, red otherwise; running stays lime. The done
    escalation (blocking, to the operator, titled done…) is green; other blocking ones stay red."""
    def ok(where, cond, detail=''):
        print(f'  {"ok  " if cond else "FAIL"} {where}')
        if not cond:
            fails.append(f'{where}: {detail}')

    cls = lambda sel: page.get_attribute(sel, 'class') or ''
    cyc = '#tree .it:has-text("loop stopped") .led, #tree .it:has-text("cycle 3") .led'
    for lid, want, led in (('sdone', 'green', 'isdone'), ('sblk', 'red', 'blocking'), ('snone', 'red', 'blocking'),
                           ('basic', 'lime', 'active')):
        page.goto(f'http://127.0.0.1:{port}/?loop={lid}#/')
        page.wait_for_selector('#loopst', timeout=10000)
        big, dot = cls('#loopst'), page.locator(cyc).first.get_attribute('class') or ''
        ok(f'{lid}: the LOOP box and the sidebar\'s cycle are {want}',
           want in big.split() and 'amber' not in big and led in dot.split(), (big, dot))
        if lid == 'sdone':
            green = page.evaluate("() => [getComputedStyle(document.querySelector('#loopst')).color, "
                                  "getComputedStyle(document.querySelector('.escb:has(textarea#ans-50)')).borderTopColor, "
                                  "getComputedStyle(document.body).getPropertyValue('--page-green').trim()]")
            ok('done is the theme\'s green, --page-green', green[2] != '' and green[0] == green[1], green)
        if lid == 'sdone':
            box = cls('.escb:has(textarea#ans-50)')
            side = page.locator('.escside .esci:has-text("Issue 50")').first.get_attribute('class') or ''
            dot = page.locator('.escside .esci:has-text("Issue 50") .led').get_attribute('class') or ''
            red = cls('.escb:has(textarea#ans-2)')
            tag = cls('.escb:has(textarea#ans-50) .m .tag')
            ok('the done escalation is green in its box and in Needs you; other blocking ones stay red',
               'isdone' in box.split() and 'blocking' not in box.split() and 'isdone' in side.split()
               and 'isdone' in tag.split()
               and 'isdone' in dot.split() and 'blocking' in red.split(), (box, side, dot, red))
        if lid == 'sdone':
            dots = page.evaluate("""() => { const all = S.escalations, L0 = S.loop, done = all.find(x => x.id === 50),
                    blk = all.find(x => x.id === 2), high = Object.assign({}, blk, {id: 7, severity: 'high'}),
                    v03 = Object.assign({}, done, {id: 'd9-0000', title: 'done: ESC9: the goals are met'});
                S.loop = Object.assign({}, L0, {stopped: false, reason: null});   // a running loop
                const dot = es => { S.escalations = es; flag(); return ICONSET };
                const green = getComputedStyle(document.body).getPropertyValue('--page-green').trim();
                const r = {both: dot([blk, done]), done: dot([done]), doneHigh: dot([done, high]), v03: dot([v03]),
                           high: dot([high]), green, title: document.title};
                S.escalations = all; S.loop = L0; flag(); return r }""")
            ok('tab: on a running loop the dot is green for the done escalation; red wins over green, green over amber',
               dots['green'] != '' and dots['both'] == '#e5484d' and dots['done'] == dots['green']
               and dots['doneHigh'] == dots['green'] and dots['v03'] == dots['green'] and dots['high'] == '#f2a93b'
               and dots['title'].startswith('(1) '), dots)
            idle = page.evaluate("""() => { const all = S.escalations, L0 = S.loop;
                const dot = (stopped, reason) => { S.escalations = []; S.loop = Object.assign({}, L0, {stopped, reason});
                    flag(); return ICONSET };
                const green = getComputedStyle(document.body).getPropertyValue('--page-green').trim();
                const r = {done: dot(true, 'done'), blocked: dot(true, 'blocked'), none: dot(true, null),
                           running: dot(false, null), green};
                S.escalations = all; S.loop = L0; flag(); return r }""")
            ok('tab: with no escalation, a loop stopped done has a green dot, otherwise stopped red, running none',
               idle['done'] == idle['green'] != '' and idle['blocked'] == '#e5484d' and idle['none'] == '#e5484d'
               and idle['running'] == '', idle)
            first = page.evaluate("""() => { const all = S.escalations, L0 = S.loop, done = all.find(x => x.id === 50),
                    blk = all.find(x => x.id === 2);
                const dot = (reason, es) => { S.escalations = es; S.loop = Object.assign({}, L0, {stopped: true, reason});
                    flag(); return ICONSET };
                const r = {doneBlk: dot('done', [blk]), blockedDone: dot('blocked', [done]),
                           green: getComputedStyle(document.body).getPropertyValue('--page-green').trim()};
                S.escalations = all; S.loop = L0; flag(); return r }""")
            ok("tab: a stopped loop's colour comes before the escalations'",
               first['doneBlk'] == first['green'] and first['blockedDone'] == '#e5484d', first)
            page.wait_for_function("""() => new Promise(ok => { const i = new Image(); i.onload = () => {
                const c = document.createElement('canvas'); c.width = c.height = 64; const g = c.getContext('2d');
                g.drawImage(i, 0, 0); const d = g.getImageData(50, 14, 1, 1).data; ok(!(d[0] === 229 && d[1] === 72)) };
                i.src = document.getElementById('favicon').href })""", timeout=5000)   # back to green: stopped done
        if lid != 'basic':
            page.goto(f'http://127.0.0.1:{port}/?loop={lid}#/status')
            page.wait_for_selector('#ststate', timeout=10000)
            ok(f'{lid}: the status view\'s state is {want}', want in cls('#ststate').split(), cls('#ststate'))


def check_sidebar(page, port, fails):
    """The sidebar collapses to a strip and expands again, kept per browser (localStorage), and the
    page stays usable at a narrow width."""
    def ok(where, cond, detail=''):
        print(f'  {"ok  " if cond else "FAIL"} {where}')
        if not cond:
            fails.append(f'{where}: {detail}')

    page.goto(f'http://127.0.0.1:{port}/?loop=basic#/')
    page.wait_for_selector('#tree .it', timeout=10000)
    ok('sidebar: expanded by default', page.get_attribute('#sidetog', 'aria-expanded') == 'true'
       and page.is_visible('#tree'))
    page.click('#sidetog')
    page.wait_for_function("() => document.querySelector('.app').classList.contains('coll')", timeout=10000)
    w = page.evaluate("document.querySelector('.side').getBoundingClientRect().width")
    ok('sidebar: collapses to a strip with only its toggle', w < 60 and not page.is_visible('#tree')
       and not page.is_visible('.launch') and page.is_visible('#sidetog')
       and page.evaluate("localStorage.getItem('mtv-side')") == 'collapsed', w)
    page.reload()
    page.wait_for_selector('main h1', timeout=10000)
    ok('sidebar: collapsed after a reload', page.evaluate("document.querySelector('.app').classList.contains('coll')")
       and page.get_attribute('#sidetog', 'aria-expanded') == 'false')
    page.set_viewport_size({'width': 480, 'height': 900})
    fit = page.evaluate("() => ({over: document.documentElement.scrollWidth - innerWidth, "
                        "main: document.querySelector('main').getBoundingClientRect().width})")
    ok('sidebar: collapsed at a narrow width, the page fits', fit['over'] <= 0 and fit['main'] > 400, fit)
    page.click('#sidetog')
    page.wait_for_function("() => !document.querySelector('.app').classList.contains('coll')", timeout=10000)
    got = page.evaluate("() => ({tree: !!document.querySelector('#tree').offsetParent, side: localStorage.getItem('mtv-side'), "
                        "main: document.querySelector('main').getBoundingClientRect().top, "
                        "bottom: document.querySelector('.side').getBoundingClientRect().bottom})")
    ok('sidebar: expands again, at a narrow width above the page', got['tree'] and got['side'] == 'open'
       and got['main'] >= got['bottom'] - 1, got)
    page.set_viewport_size({'width': 1280, 'height': 720})


def check_search(page, port, fails):
    """The sidebar's search: issues, sessions and cycles of the shown loop, grouped by kind, each row linking to its
    page; cycles matched by headline or report (cycles.list's q); the query and the results shown as text."""
    def ok(where, cond, detail=''):
        print(f'  {"ok  " if cond else "FAIL"} {where}')
        if not cond:
            fails.append(f'{where}: {detail}')

    page.goto(f'http://127.0.0.1:{port}/?loop=basic#/')
    page.wait_for_selector('#tree .it', timeout=10000)
    page.fill('#gsearch', 'cycle')
    page.wait_for_selector('#sr-cycles tr.r', timeout=10000)
    page.wait_for_selector('#sr-sessions tr.r', timeout=10000)
    page.wait_for_selector('#sr-issues .dim, #sr-issues tr.r', timeout=10000)
    got = page.evaluate("""() => ({hash: location.hash, cycles: document.querySelectorAll('#sr-cycles tr.r').length,
        sessions: document.querySelectorAll('#sr-sessions tr.r').length, marks: document.querySelectorAll('#sr-sessions mark').length,
        heads: [...document.querySelectorAll('main h2')].map(h => h.textContent)})""")
    ok('search: results grouped by kind, at #/search/<q>, matches marked',
       got['hash'] == '#/search/cycle' and got['cycles'] == 3 and got['sessions'] >= 1 and got['marks'] >= got['sessions']
       and [h.split(' ·')[0] for h in got['heads']] == ['ISSUES', 'SESSIONS', 'CYCLES'], got)
    page.fill('#gsearch', 'Curated')
    page.wait_for_function("() => location.hash === '#/search/Curated' && document.querySelectorAll('#sr-cycles tr.r').length === 2",
                           timeout=10000)
    ok('search: cycles by their report too, case-insensitive',
       page.locator('#sr-sessions .dim:has-text("No matches")').count() == 1)
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, 'search.png'))
    page.go_back()
    page.wait_for_function("() => location.hash === '#/'", timeout=10000)
    page.go_forward()
    page.wait_for_selector('#sr-cycles tr.r', timeout=10000)
    ok('search: one history entry for a search, not one per keystroke', page.evaluate('location.hash') == '#/search/Curated')
    page.click('#sr-cycles tr.r >> nth=0')
    page.wait_for_function("() => location.hash === '#/cycle/2'", timeout=10000)
    page.go_back()
    page.wait_for_selector('#sr-cycles tr.r', timeout=10000)
    ok('search: back to the results, the box shows the query', page.input_value('#gsearch') == 'Curated')
    page.fill('#gsearch', 'license')
    page.wait_for_selector('#sr-issues tr.r', timeout=10000)
    page.click('#sr-issues tr.r')
    page.wait_for_function("() => location.hash === '#/issue/2'", timeout=10000)
    hostile = '<img src=x onerror=window.PWNED=1>"\''
    page.fill('#gsearch', hostile)
    page.press('#gsearch', 'Enter')
    page.wait_for_selector('#sr-issues .dim, #sr-issues tr.r', timeout=10000)
    page.wait_for_selector('#sr-cycles .dim, #sr-cycles tr.r', timeout=10000)
    h1 = page.inner_text('main h1')
    ok('search: the query is text, never markup', hostile in h1 and page.locator('main img').count() == 0
       and not page.evaluate('!!window.PWNED'), h1)
    marks = page.evaluate("[hl('İstanbul cycle', 'CYCLE'), hl('a.b A.B ab', '.b'), hl('x<y', '<')]")
    ok('search: marks at the text\'s own positions, the query taken literally, escaped',
       marks == ['İstanbul <mark>cycle</mark>', 'a<mark>.b</mark> A<mark>.B</mark> ab', 'x<mark>&lt;</mark>y'], marks)
    page.fill('#gsearch', '')
    page.wait_for_selector('#srnone', timeout=10000)
    ok('search: an empty box, an empty search page', page.evaluate('location.hash') == '#/search')


# Counts the page's requests of /api/<loop>/status, as they are made (window.STATUS_ASKED).
COUNT_STATUS = """(() => { window.STATUS_ASKED = 0; const f = window.fetch;
  window.fetch = (u, o) => { if (/^\\/api\\/[^/]+\\/status$/.test(String(u))) STATUS_ASKED++; return f(u, o) } })()"""
BUDGET = {'valid': True, 'error': None, 'source': 'config.json', 'total': 40, 'spent': 24, 'unit': 'dollars',
          'percent': 60, 'dollars_not_counted': False}


def check_budget(p, tmp, fails, port):
    """The budget on Cost and metrics, on 'basic' (cycles of $8 each, the third open; $8 in the last 24 hours and $24
    since its first activity 49.5 hours ago, with the clock fixed half an hour after its last hour), with a budget of $40:
    spent, left, per cycle, per day and when it runs out; and a loop without one."""
    def ok(where, cond, detail=''):
        print(f'  {"ok  " if cond else "FAIL"} {where}')
        if not cond:
            fails.append(f'{where}: {detail}')

    with open(os.path.join(HERE, 'golden_status', 'rich.json'), encoding='utf-8') as f:
        st = json.load(f)
    st['budget'] = BUDGET
    sp = os.path.join(tmp, 'budget-status.json')
    with open(sp, 'w', encoding='utf-8') as f:
        json.dump(st, f)
    loop = Loop('bud', 'bud', '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--read-only', '--status', sp,
                                              '--golden', os.path.join(GOLDEN, 'basic')])
    app = App({'allow_actions': False, 'state_dir': os.path.join(tmp, 'state-bud')}, [loop])
    httpd = serve(app, '127.0.0.1', 0)
    bport = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    b = p.chromium.launch()
    page = b.new_page()
    page.add_init_script(COUNT_STATUS)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    try:
        page.clock.set_fixed_time(1795168800 + 1800)       # basic's last hour bucket, plus half an hour
        page.goto(f'http://127.0.0.1:{bport}/#/metrics')
        page.wait_for_function("() => { const b = document.querySelector('#budget'); return b && b.innerText.includes('runs out')"
                               " && !b.innerText.includes('…') }", timeout=10000)
        txt = page.inner_text('#budget')
        want = ['$24.00 of $40.00', 'left\n$16.00', '$8.00 (the last 2 closed cycles with spend)',
                '$8.00 · $8.17 a day', '$24.00 · $11.64 a day', 'in about 1d9h', "(at the last 7 days' rate)",
                'cycles left\nabout 2']
        ok('budget: spent, left, per cycle, per day and when it runs out', all(w in txt for w in want) and not errors,
           [w for w in want if w not in txt] + errors + [txt])
        calc = page.evaluate("""() => { const B = {unit: 'credits', total: 100, spent: 100}, hr = {keys: [0], buckets: [{credits: 0}]};
            const o = {now: 7200, first: 0, open: null};
            return {reached: budgetCalc(B, null, hr, o).eta, none: budgetCalc(Object.assign({}, B, {spent: 50}), null, hr, o).eta,
                    young: budgetCalc(Object.assign({}, B, {spent: 50}), null, {keys: [0], buckets: [{credits: 5}]}, {now: 600, first: 0}).eta,
                    credits: budgetCalc(Object.assign({}, B, {spent: 50}), {keys: [1, 2], buckets: [{credits: 5, cost: 9}, {credits: 0}]},
                                        {keys: [0, 3600], buckets: [{credits: 1}, {credits: 1}]}, o)} }""")
        c = calc['credits']
        ok('budget: reached; not enough data without spend or under an hour; credits never mixed with dollars',
           calc['reached'] == 0 and calc['none'] is None and calc['young'] is None and c['perCycle'] == 5
           and c['cycles'] == 1 and c['week'] == 2 and abs(c['r7'] - 24) < 1e-9 and abs(c['eta'] - 50 / 24 * 86400) < 1e-6, calc)
        if SHOTS:
            page.screenshot(path=os.path.join(SHOTS, 'budget.png'))
        box = page.evaluate("() => { C[LOOP + '|bud:h'] = {data: {error: 'metrics: boom'}, gen: GEN}; return budgetBox() }")
        ok('budget: a failed hourly metrics request shows its error', box.count('metrics: boom') == 2, box)
        page.goto(f'http://127.0.0.1:{port}/?loop=mixed#/metrics')
        page.wait_for_selector('#budno', timeout=10000)
        asked = page.evaluate("() => { const n = STATUS_ASKED; BUD.k = null; render(); return [n, STATUS_ASKED] }")
        ok("budget: a loop whose 10km has no status.get, asked once", 'needs a 10km update' in page.inner_text('#budno')
           and asked == [1, 1], asked)
        page.goto(f'http://127.0.0.1:{port}/?loop=fresh#/metrics')
        page.wait_for_selector('#budno', timeout=10000)
        ok('budget: a loop without status.get, the same', 'needs a 10km update' in page.inner_text('#budno'))
    finally:
        b.close()
        httpd.shutdown()
        app.close()


RECORD_ISSUE = {'id': 30, 'type': 'backlog', 'title': 'Tidy the release notes', 'description': 'Group them by area.',
                'assigner_session': None, 'assigner_role': 'operator', 'assignee_role': 'planner', 'severity': 'low',
                'urgent_if': None, 'status': 'open', 'resolution': None, 'created_at': '2026-11-20T12:00:00Z',
                'answered_at': None, 'resolved_at': None, 'branch': None}
MANY_GATES = [{'session': f'cycle{i}-worker1-zz', 'cycle': i, 'repo': 'proj', 'command': 'make test', 'rc': 1, 'killed': False,
               'started_at': '2026-11-22T10:00:00Z', 'ended_at': '2026-11-22T10:01:00Z', 'secs': 60.0, 'log_tail': 'FAILED',
               'log_truncated': False} for i in range(25, 0, -1)]      # 25 failed runs, newest first: two pages and a bit
HEALTH_NOW = 1795392000              # the page's clock in check_health: 2026-11-23T00:00:00Z
BACKOFF = [{'role': 'worker', 'strikes': 3, 'held_until': '2026-11-23T00:05:00Z', 'limit': 8},   # held: 5 minutes left
           {'role': 'planner', 'strikes': 1, 'held_until': None, 'limit': 8}]
LOW_DISK = {'load': [6.5, 4.25, 3.0], 'cpus': 4, 'mem_total': 8 * 2 ** 30, 'mem_available': 2 * 2 ** 30,
            'disk_total': 100 * 10 ** 9, 'disk_free': 8 * 10 ** 9,              # 8% free: under 10%, so low
            'cpu': {'busy': 1000, 'total': 4000}, 'cpu_step': {'busy': 25, 'total': 100}}   # 25% CPU between readings


def check_health(p, tmp, fails):
    """Loop health with --allow-actions (the page's clock fixed at HEALTH_NOW): the launch backoff banner (a held role
    with its time left, one not held); the host monitor, graphed from readings kept in the page, at most HOST_MAX, and
    amber for a low disk; the Gate failures page and a cycle's own failed runs, their log tails as text; setting the
    budget, asked first with its command; a loop stopped at the strike limit, resumed from the banner (which ends the
    streaks); and a loop whose 10km has none of these."""
    def ok(where, cond, detail=''):
        if errors:
            fails.append(f'{where}: {errors[:]}')
            errors.clear()
        print(f'  {"ok  " if cond else "FAIL"} {where}')
        if not cond:
            fails.append(f'{where}: {detail}')

    with open(os.path.join(HERE, 'golden_status', 'rich.json'), encoding='utf-8') as f:
        st = json.load(f)
    st['budget'] = BUDGET
    loops, files = [], {}
    for lid, fixture, extra, data in (
            ('alpha', 'basic', [], {'launch_backoff': BACKOFF, 'host': LOW_DISK, 'issues': [RECORD_ISSUE]}),
            ('beta', 'fresh', ['--stopped', 'launch backoff: 8 strikes of worker in a row'],
             {'launch_backoff': [{'role': 'worker', 'strikes': 8, 'held_until': None, 'limit': 8}], 'gates': MANY_GATES}),
            ('old', 'basic', ['--pre-m118', '--narrow'], {})):
        sp, fp = os.path.join(tmp, lid + '-hstatus.json'), os.path.join(tmp, lid + '-health.json')
        with open(sp, 'w', encoding='utf-8') as f:
            json.dump(st, f)
        with open(fp, 'w', encoding='utf-8') as f:
            json.dump(dict({'sessions': {}, 'issues': []}, **data), f)
        files[lid] = fp
        loops.append(Loop(lid, lid, '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--golden', os.path.join(GOLDEN, fixture),
                                                    '--sessions', fp, '--status', sp, '--status-writes'] + extra))
    app = App({'allow_actions': True, 'operator': 'alice', 'state_dir': os.path.join(tmp, 'state-health')}, loops)
    httpd = serve(app, '127.0.0.1', 0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    b = p.chromium.launch()
    page = b.new_page(viewport={'width': 1400, 'height': 1000})
    errors, dialogs = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and errors.append(m.text))
    page.on('dialog', lambda dg: (dialogs.append(dg.message), dg.accept()))
    hosts = []                              # the page's host.stats requests, by loop
    page.on('request', lambda r: r.url.endswith('/host') and hosts.append(urllib.parse.urlparse(r.url).path.split('/')[2]))
    try:
        page.clock.set_fixed_time(HEALTH_NOW)
        page.goto(f'http://127.0.0.1:{port}/?loop=alpha#/')
        page.wait_for_selector('#backoff', timeout=10000)
        txt = page.inner_text('#backoff')
        ok('dashboard: no loop root in the header', page.inner_text('main .crumb') == 'DASHBOARD')
        ok('backoff: each role with strikes, of the limit; a held one with its time left',
           'worker: 3 of 8 strikes, held until' in txt and '(5m left)' in txt and 'planner: 1 of 8 strikes, not held' in txt
           and page.locator('#bostop').count() == 0, txt)
        page.wait_for_selector('#host #chHostDisk canvas', timeout=10000)
        h = page.evaluate("""() => ({load: document.querySelector('#hload').innerText, mem: document.querySelector('#hmem').innerText,
            onereading: !document.querySelector('#hcpu'), disk: document.querySelector('#hdisk').className, dtext: document.querySelector('#hdisk').innerText,
            free: document.querySelector('#hfree').innerText, avail: document.querySelector('#hmem').nextElementSibling.innerText,
            low: !!document.querySelector('#hlow') && document.querySelector('#hlow').innerText,
            charts: ['chHostLoad', 'chHostMem', 'chHostDisk'].every(id => document.querySelector('#' + id + ' canvas'))})""")
        ok('dashboard: no host caption', page.locator('#host .cap').count() == 0 and 'host.stats' not in page.inner_text('main'))
        ok('host: one reading, so load on its CPUs; memory used, a low disk in amber, each graphed',
           h['onereading'] and h['load'].startswith('6.50') and 'on 4 CPUs' in h['load'] and h['mem'] == '6.0 GiB used of 8.0 GiB · 75% used'
           and h['avail'] == '2.0 GiB available (25%)' and h['dtext'] == '85.7 GiB used of 93.1 GiB · 92% used'
           and h['free'] == '7.5 GiB free (8%)' and 'amber' in h['disk'].split() and 'under 10% or 4.7 GiB free' in h['low']
           and h['charts'], h)
        n = page.evaluate("async () => { const n = HOST[LOOP].length; await hostPoll(true); await hostPoll(true); return [n, HOST[LOOP].length] }")
        ok('host: each reading is a point, kept in the page', n[1] == n[0] + 2, n)
        c = page.evaluate("""() => ({lead: document.querySelector('#hcpu').innerText, load: document.querySelector('#hload').innerText,
            h2: document.querySelector('#host h2').textContent, series: echarts.getInstanceByDom(document.querySelector('#chHostLoad'))
                .getOption().series[0].data.map(d => d[1]),
            reset: (() => { const a = {cpu: {busy: 50, total: 100}}; return [cpuPct(a, {cpu: {busy: 40, total: 200}}),
                cpuPct(a, {cpu: {busy: 60, total: 100}}), cpuPct(a, {cpu: null}), cpuPct({}, a), cpuPct(a, {cpu: {busy: 75, total: 200}})] })()})""")
        ok('host: CPU % from two readings leads, graphed 0-100; the load second; resets skipped',
           c['lead'] == '25% CPU' and c['load'] == 'load 6.50 on 4 CPUs · 1, 5, 15 min: 6.50 · 4.25 · 3.00' and c['h2'] == 'CPU'
           and c['series'] == [25, 25] and c['reset'] == [None, None, None, None, 25], c)
        if SHOTS:
            page.locator('#host').screenshot(path=os.path.join(SHOTS, 'health-cpu.png'))
        kept = page.evaluate("""() => { const P = HOST[LOOP], x = P[P.length - 1];
            hostAdd(LOOP, Object.assign({}, x, {at: x.at + 10, cpu: {busy: 0, total: 0}})); hostRedraw();   // counters reset
            const after = [document.querySelector('#host h2').textContent, document.querySelector('#hcpu').innerText];
            HOST.zz = []; const add = (at, b, t) => { hostAdd('zz', {at, cpu: {busy: b, total: t}}); return HOST.zz[HOST.zz.length - 1].cpu_pct };
            return {after, gap: [add(1000, 0, 0), add(1000 + 4 * HOST_EVERY, 10, 40), add(1000 + 9 * HOST_EVERY, 20, 80)]} }""")
        ok('host: a reset point keeps the CPU box; no CPU % across a pause of polling',
           kept['after'] == ['CPU', '25% CPU'] and kept['gap'] == [None, 25, None], kept)
        cap = page.evaluate("() => { const x = HOST[LOOP][0]; for (let i = 1; i <= HOST_MAX + 10; i++) hostAdd(LOOP, Object.assign({}, x, {at: 2e9 + i}));"
                            " hostRedraw(); return [HOST[LOOP].length, HOST_MAX, document.querySelectorAll('#host canvas').length] }")
        ok('host: at most HOST_MAX points', cap[0] == cap[1] and cap[2] >= 3, cap)
        n0 = len(hosts)
        page.evaluate("async () => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});"
                      " await hostPoll(true); await hostPoll(); delete document.hidden;"
                      " go('metrics'); await hostPoll(true); await hostPoll(); go('dash') }")
        ok('host: never read while the page is hidden, nor off the dashboard', len(hosts) == n0, hosts[n0:])
        page.evaluate("() => { history.pushState(null, '', loopURL('beta', '#/')); switchLoop('beta', true) }")
        page.wait_for_function("() => LOOP === 'beta' && S && HOST.beta && HOST.beta.length", timeout=10000)
        page.evaluate("() => { history.pushState(null, '', loopURL('alpha', '#/')); switchLoop('alpha', true) }")
        page.wait_for_function("() => LOOP === 'alpha' && S && document.querySelector('#host canvas')", timeout=10000)
        page.evaluate("async () => { await load(); await hostPoll() }")
        ok("host: each loop's own interval: switching loops forces no reading",
           hosts[n0:] == ['beta'] and page.evaluate('HOST.alpha.length') == cap[1], hosts[n0:])
        if SHOTS:
            page.screenshot(path=os.path.join(SHOTS, 'health-dashboard.png'), full_page=True)
        page.click('#tree .it:has-text("Gate failures")')
        page.wait_for_selector('#gtab', timeout=10000)
        g = page.evaluate("""() => ({h1: document.querySelector('main h1').textContent, rows: document.querySelectorAll('#gtab tr.gl').length,
            heads: [...document.querySelectorAll('#gtab th')].map(h => h.textContent.replace(' ⇄', '')),
            pre: document.querySelectorAll('main pre').length, killed: document.querySelectorAll('#gtab .tag.expired').length,
            more: !!document.querySelector('#gmore'), main: document.querySelector('main').innerText,
            links: [...document.querySelectorAll('#gtab a')].map(a => a.getAttribute('href'))})""")
        ok('gates: a compact list of the latest failed runs, newest first, without logs or a load more for 3',
           g['h1'] == 'The latest 3 failed gate runs' and g['rows'] == 3 and g['pre'] == 0 and g['killed'] == 1
           and g['heads'] == ['when', 'cycle', 'session', 'repo', 'command', 'result'] and not g['more']
           and 'gates.jsonl' not in g['main'] and '#/session/cycle3-worker1-cccc' in g['links'] and '#/cycle/3' in g['links'], g)
        if SHOTS:
            page.screenshot(path=os.path.join(SHOTS, 'health-gates.png'), full_page=True)
        page.goto(f'http://127.0.0.1:{port}/?loop=alpha#/session/cycle3-worker1-cccc')
        page.wait_for_selector('#sgates', timeout=10000)
        sg = page.evaluate("""() => { const t = document.querySelector('#sgates').parentNode;
            return {h2: document.querySelector('#sgates').textContent, pre: [...t.querySelectorAll('pre.gtail')].map(p => p.textContent),
                    tags: t.querySelectorAll('pre b').length, gone: t.querySelectorAll('tr.glog .dim').length,
                    heads: [...t.querySelectorAll('th')].map(h => h.textContent.replace(' ⇄', ''))} }""")
        ok("gates: a session's page lists its own, with their logs as text",
           sg['h2'] == 'FAILED GATE RUNS · 2' and len(sg['pre']) == 1 and '<b>AssertionError</b>' in sg['pre'][0] and sg['tags'] == 0
           and sg['gone'] == 1 and sg['heads'] == ['when', 'cycle', 'repo', 'command', 'result', 'took'], sg)
        if SHOTS:
            page.screenshot(path=os.path.join(SHOTS, 'health-session-gates.png'), full_page=True)
        page.goto(f'http://127.0.0.1:{port}/?loop=beta#/gates')
        page.wait_for_selector('#gmore', timeout=10000)
        first = page.locator('#gtab tr.gl').count()
        new = dict(MANY_GATES[0], session='cycle26-worker1-zz', cycle=26)      # a run fails before load more
        with open(files['beta'], encoding='utf-8') as f:
            d = json.load(f)
        d['gates'] = [new] + d['gates']
        with open(files['beta'], 'w', encoding='utf-8') as f:
            json.dump(d, f)
        asked = []
        page.on('request', lambda r: '/gates' in r.url and asked.append(urllib.parse.urlparse(r.url).query))
        page.click('#gmore')
        page.wait_for_function("() => document.querySelectorAll('#gtab tr.gl').length === 26", timeout=10000)
        sess = page.evaluate("[...document.querySelectorAll('#gtab tr.gl td:nth-child(3)')].map(t => t.textContent)")
        ok('gates: 20, then 20 more, read in one request; a run failing meanwhile shows once', first == 20
           and page.locator('#gmore').count() == 0 and sess == ['cycle26-worker1-zz'] + [r['session'] for r in MANY_GATES]
           and asked and set(asked) == {'pages=2'} and page.inner_text('main h1') == 'The latest 26 failed gate runs', (first, asked, sess[:3]))
        page.goto(f'http://127.0.0.1:{port}/?loop=alpha#/issue/30')
        page.wait_for_selector('#irec #rec-go', timeout=10000)
        rec = page.evaluate("""() => ({who: [...document.querySelectorAll('#rec-who option')].map(o => o.textContent),
            sel: document.querySelector('#rec-who').value, ictl: !!document.querySelector('#ictl select')})""")
        ok('issue record: severity, urgent_if and "assigned to" (the roles and schedules, the current one chosen)',
           rec['who'] == ['planner', 'curator', 'operator', 'auditor (schedule)', 'backup (schedule)'] and rec['sel'] == 'planner'
           and not rec['ictl'] and page.input_value('#rec-sev') == 'low' and page.input_value('#rec-urg') == '', rec)
        dialogs.clear()
        page.select_option('#rec-sev', 'high')
        page.fill('#rec-urg', 'the release slips')
        page.select_option('#rec-who', 'backup')
        page.click('#rec-go')
        page.wait_for_function("() => { const i = issueRec('30'); return i && i.assignee_role === 'backup' && document.querySelector('#rec-who')"
                               " && document.querySelector('#rec-who').value === 'backup' && !document.querySelector('#rec-go').disabled }",
                               timeout=10000)
        ok('issue record: one update, asked first with the command, then the loop\'s values',
           len(dialogs) == 1 and "msm issue update 30 '{\"severity\":\"high\",\"urgent_if\":\"the release slips\",\"assignee_role\":\"backup\"}'"
           in dialogs[0] and page.input_value('#rec-sev') == 'high' and page.input_value('#rec-urg') == 'the release slips'
           and 'Assigned to the backup' not in page.inner_text('main'), dialogs)
        if SHOTS:
            page.screenshot(path=os.path.join(SHOTS, 'health-issue.png'), full_page=True)
        refused = page.evaluate("""async () => { const f = window.fetch, c = window.confirm, seen = []; window.confirm = m => { seen.push(m); return true };
            RD.urgent_if = '  the release slips again ';   // the draft, set here: a re-render can't race a typed value
            window.fetch = (u, o) => o && o.method === 'POST' ? Promise.resolve(new Response(JSON.stringify({code: 1, out: '', err: 'msm: refused',
                argv: ['msm']}), {headers: {'Content-Type': 'application/json'}})) : f(u, o);
            try { await recSave('30') } finally { window.fetch = f; window.confirm = c } render();
            return [seen, document.querySelector('#rec-urg').value] }""")
        ok('issue record: a refused update keeps the edits; urgent_if compared trimmed, and sent trimmed',
           refused[1] == '  the release slips again ' and len(refused[0]) == 1
           and '"urgent_if":"the release slips again"' in refused[0][0], refused)
        same = page.evaluate("async () => { const c = window.confirm, seen = []; window.confirm = m => { seen.push(m); return false };"
                             " RD.urgent_if = ' the release slips '; try { await recSave('30') } finally { window.confirm = c } return seen }")
        clear = page.evaluate("async () => { const c = window.confirm, seen = []; window.confirm = m => { seen.push(m); return false };"
                              " RD.urgent_if = ''; try { await recSave('30') } finally { window.confirm = c } RD = null; render(); return seen }")
        ok('issue record: urgent_if unchanged but for spaces is no change; cleared is sent as null',
           same == [] and len(clear) == 1 and '{"urgent_if":null}' in clear[0] and 'none (cleared)' in clear[0], (same, clear))
        page.goto(f'http://127.0.0.1:{port}/?loop=old#/issue/3')
        page.wait_for_selector('#recro', timeout=10000)
        ok("issue record on an older 10km: severity only, the others as values, with why", page.locator('#rec-sev').count() == 1
           and page.locator('#rec-urg, #rec-who').count() == 0 and 'needs a 10km update' in page.inner_text('#recro'))
        cut = page.evaluate("() => gateRows([{session: 's<i>', cycle: 3, repo: 'r', command: '<x>', rc: 1, killed: false, ended_at: null,"
                            " started_at: null, secs: null, log_tail: 'end <i>', log_truncated: true}])")
        ok('gates: a cut log tail is marked, every field escaped', '<span class="dim">… </span>end &lt;i&gt;' in cut
           and '&lt;x&gt;' in cut and '<i>' not in cut, cut)
        nums = page.evaluate("[120, 12.5, 0.000001, 1e-7, 0.0001, 2.5e-5, 1e21].map(pyNum)")
        ok("budget: the dialog's number as the server passes it on", nums == ['120', '12.5', '1e-06', '1e-07', '0.0001', '2.5e-05', '1e+21'], nums)
        page.goto(f'http://127.0.0.1:{port}/?loop=alpha#/cycle/3')
        page.wait_for_selector('#cgates', timeout=10000)
        ok("gates: a cycle's page lists its own", page.inner_text('#cgates') == 'FAILED GATE RUNS · 2'
           and page.locator('.gtab tr.gr').count() == 2)
        page.goto(f'http://127.0.0.1:{port}/?loop=alpha#/cycle/2')
        page.wait_for_function("() => C[LOOP + '|g:2'] && C[LOOP + '|g:2'].data", timeout=10000)
        ok('gates: none on a cycle without failed runs', page.locator('#cgates').count() == 0)
        page.goto(f'http://127.0.0.1:{port}/?loop=alpha#/metrics')
        page.wait_for_selector('#bud-total', timeout=10000)
        dialogs.clear()
        stuck = page.evaluate("async () => { BUD.k = null; BUD.dk = null; render(); history.pushState(null, '', loopURL('beta', '#/'));"
                              " view = 'dash'; switchLoop('beta', true); await new Promise(r => { const t = setInterval(() => {"
                              " if (!BUD.busy) { clearInterval(t); r() } }, 20) }); return BUD.k }")
        page.evaluate("() => { history.pushState(null, '', loopURL('alpha', '#/metrics')); view = 'metrics'; switchLoop('alpha', true) }")
        page.wait_for_selector('#bud-total[data-loop="alpha"]', timeout=10000)
        ok("budget: an answer that comes for a loop no longer shown is asked again on coming back", stuck is None, stuck)
        page.fill('#bud-total', '0')
        page.click('#bud-go')
        page.fill('#bud-total', '120')
        page.click('#bud-go')
        page.wait_for_function("() => ((document.querySelector('#budspent') || {}).innerText || '').includes('$120.00')",
                               timeout=10000)
        ok('budget: a number above 0, asked first with the command, then read again',
           len(dialogs) == 1 and 'Set the budget of alpha to $120.00?' in dialogs[0] and 'previous total ($40.00)' in dialogs[0]
           and 'Runs: 10km config set budget.total 120' in dialogs[0], dialogs)
        if SHOTS:
            page.locator('#budget').screenshot(path=os.path.join(SHOTS, 'health-budget.png'))
        page.fill('#bud-total', '77')
        page.evaluate("() => { history.pushState(null, '', loopURL('beta', '#/metrics')); view = 'metrics'; arg = null;"
                      " switchLoop('beta', true) }")
        page.wait_for_selector('#bud-total[data-loop="beta"]', timeout=10000)
        page.evaluate("() => render()")
        ok("budget: a total typed for one loop doesn't carry over to another",
           page.input_value('#bud-total') == '' and page.get_attribute('#bud-total', 'data-loop') == 'beta')
        dialogs.clear()
        page.goto(f'http://127.0.0.1:{port}/?loop=beta#/')
        page.wait_for_selector('#bostop', timeout=10000)
        h1, txt = page.inner_text('main h1'), page.inner_text('#backoff')
        ok('backoff: stopped at the strike limit, the reason shown, resume at hand',
           'stopped: launch backoff: 8 strikes of worker in a row' in h1 and 'worker: 8 of 8 strikes, not held' in txt
           and page.locator('#backoff .bo.red').count() == 1 and page.is_enabled('#boresume'), (h1, txt))
        if SHOTS:
            page.screenshot(path=os.path.join(SHOTS, 'health-stopped.png'))
        page.click('#boresume')
        page.wait_for_function("() => (document.querySelector('#backoff') || {innerText: ''}).innerText.includes('no strikes now')",
                               timeout=10000)
        ok('backoff: resume asks first, saying it ends every streak; then no strikes',
           len(dialogs) == 1 and "ends every role's streak of launch strikes (worker: 8)" in dialogs[0]
           and 'Runs: 10km resume' in dialogs[0], dialogs)
        page.goto(f'http://127.0.0.1:{port}/?loop=old#/')
        page.wait_for_selector('#loopst', timeout=10000)
        page.wait_for_function("() => S && S.features", timeout=10000)
        ok('older 10km: no backoff banner, host monitor or Gate failures link',
           page.locator('#backoff, #host, #gatesb').count() == 0 and page.locator('#tree .it:has-text("Gate failures")').count() == 0)
        page.goto(f'http://127.0.0.1:{port}/?loop=old#/gates')
        page.wait_for_selector('#gno', timeout=10000)
        ok('older 10km: the Gate failures page says it needs a 10km update', 'needs a 10km update' in page.inner_text('#gno'))
        page.goto(f'http://127.0.0.1:{port}/?loop=old#/cycle/3')
        page.wait_for_selector('main h2:has-text("CURATOR")', timeout=10000)
        ok('older 10km: no gate failures on a cycle page', page.locator('#cgates').count() == 0
           and not page.evaluate("Object.keys(C).some(k => k.includes('|g:'))"))
        page.goto(f'http://127.0.0.1:{port}/?loop=old#/metrics')
        page.wait_for_selector('#budro', timeout=10000)
        ok('older 10km: the budget control is off, with why', page.is_disabled('#bud-go') and 'budget.set' in page.inner_text('#budro'))
    finally:
        b.close()
        httpd.shutdown()
        app.close()


# A stub of the browser's Notification: records each one; its permission is the page's localStorage 'stub-perm'
# (default 'default'), and requestPermission grants it.
NOTIFY_STUB = """(() => { window.NOTES = []; window.ASKED = 0;
  class N { constructor(t, o) { this.title = t; Object.assign(this, o || {}); this.closed = false; NOTES.push(this) }
    close() { this.closed = true }
    static get permission() { return localStorage.getItem('stub-perm') || 'default' }
    static requestPermission() { ASKED++; localStorage.setItem('stub-perm', 'granted'); return Promise.resolve('granted') } }
  window.Notification = N })()"""
NEW_ESC = {'type': 'escalation', 'assigner_session': 'c-cur', 'assigner_role': 'curator', 'assignee_role': 'operator',
           'severity': 'blocking', 'status': 'open', 'created_at': '2026-11-20T12:30:00Z', 'answered_at': None,
           'resolved_at': None, 'description': 'Which way?'}


def check_notify(p, tmp, fails):
    """Desktop notifications (a stub Notification, no real prompt): off by default, turned on in Settings (asking for
    permission then); none for the state at load; one per new blocking escalation to the operator, on the shown loop
    and on another one, and one per stop; clicking one opens its loop and escalation."""
    def ok(where, cond, detail=''):
        if errors:
            fails.append(f'{where}: {errors[:]}')
            errors.clear()
        print(f'  {"ok  " if cond else "FAIL"} {where}')
        if not cond:
            fails.append(f'{where}: {detail}')

    files = {}
    loops = []
    for lid in ('alpha', 'beta'):
        files[lid] = (os.path.join(tmp, lid + '-n.json'), os.path.join(tmp, lid + '-token'))
        with open(files[lid][0], 'w', encoding='utf-8') as f:
            json.dump({'sessions': {}, 'issues': []}, f)
        with open(files[lid][1], 'w', encoding='utf-8') as f:
            f.write('t0')
        loops.append(Loop(lid, lid, '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--read-only', '--golden',
                                                    os.path.join(GOLDEN, 'basic'), '--sessions', files[lid][0],
                                                    '--token-file', files[lid][1]]))
    app = App({'allow_actions': False, 'state_dir': os.path.join(tmp, 'state-n')}, loops)
    httpd = serve(app, '127.0.0.1', 0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def escalate(lid, id, title):
        path, token = files[lid]
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        d['issues'].append(dict(NEW_ESC, id=id, title=title))
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(d, f)
        with open(token, 'w', encoding='utf-8') as f:
            f.write(f't{id}')

    b = p.chromium.launch()
    page = b.new_page()
    page.add_init_script(NOTIFY_STUB)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and errors.append(m.text))
    notes = "() => NOTES.map(n => [n.title, n.body, n.tag])"
    try:
        page.goto(f'http://127.0.0.1:{port}/?loop=alpha#/settings')
        page.wait_for_selector('#nstate', timeout=10000)
        ok('notifications: off by default, no permission asked', page.inner_text('#nstate') == 'off'
           and page.evaluate('ASKED') == 0 and page.inner_text('#ntog') == 'turn on')
        page.click('#ntog')
        page.wait_for_function("() => document.querySelector('#nstate').textContent === 'on'", timeout=10000)
        page.wait_for_function("() => NSEEN.alpha && NSEEN.beta", timeout=10000)
        if SHOTS:
            page.locator('#nrow').screenshot(path=os.path.join(SHOTS, 'notify-setting.png'))
        ok('notifications: turned on asks for permission once, kept per browser',
           page.evaluate('ASKED') == 1 and page.evaluate("localStorage.getItem('mtv-notify')") == 'on'
           and page.evaluate(notes) == [])
        page.reload()
        page.wait_for_function("() => NSEEN.alpha && NSEEN.beta", timeout=10000)
        ok('notifications: none for the state at load (its blocking escalation, issue2)',
           page.evaluate(notes) == [] and page.inner_text('#nstate') == 'on')
        escalate('alpha', 60, 'Pick a <b>database</b>')
        page.evaluate("async () => { await load(); await load() }")          # the page's own refresh may get there first
        page.wait_for_function("() => NOTES.length >= 1", timeout=10000)
        page.evaluate("async () => { await load(); await notePoll() }")
        got = page.evaluate(notes)
        ok('notifications: a new blocking escalation on the shown loop, once',
           got == [['mtv · alpha: blocking escalation', 'Issue 60: Pick a <b>database</b>', 'mtv-alpha|60']], got)
        escalate('beta', 61, 'done: the goals are met')
        page.evaluate("async () => { await notePoll(); await notePoll() }")
        page.wait_for_function("() => NOTES.length >= 2", timeout=10000)
        page.evaluate("async () => { await load(); await notePoll() }")
        got = page.evaluate(notes)
        ok("notifications: another loop's, from its live state; the done escalation says so",
           len(got) == 2 and got[1] == ['mtv · beta: done', 'Issue 61: done: the goals are met', 'mtv-beta|61'], got)
        got = page.evaluate(f"""() => {{ const d = Object.assign({{}}, S, {{loop: Object.assign({{}}, S.loop, {{stopped: 1, reason: 'blocked'}})}});
            notice('alpha', d); notice('alpha', d); return ({notes})() }}""")
        ok('notifications: a running loop that stops, once, with its reason',
           len(got) == 3 and got[2] == ['mtv · alpha: loop stopped', 'Reason: blocked', 'mtv-alpha|stop'], got)
        page.evaluate("NOTES[1].onclick()")
        page.wait_for_function("() => new URLSearchParams(location.search).get('loop') === 'beta' && location.hash === '#/issue/61'"
                               " && (document.querySelector('main h1') || {}).textContent === 'done: the goals are met'",
                               timeout=10000)
        ok('notifications: a click opens its loop and escalation', page.evaluate('NOTES[1].closed && LOOP') == 'beta')
        page.goto(f'http://127.0.0.1:{port}/?loop=beta#/settings')
        page.wait_for_selector('#ntog', timeout=10000)
        page.click('#ntog')
        page.wait_for_function("() => document.querySelector('#nstate').textContent === 'off'", timeout=10000)
        escalate('alpha', 62, 'Another one')
        got = page.evaluate("async () => { const n = NOTES.length; await load(); await notePoll(); await load(); await notePoll(); return NOTES.length - n }")
        ok('notifications: none once turned off', got == 0 and page.evaluate("localStorage.getItem('mtv-notify')") == 'off', got)
    finally:
        b.close()
        httpd.shutdown()
        app.close()


def main():
    tmp = tempfile.mkdtemp(prefix='mtv-smoke-')
    try:
        # 'v03': 'basic' on 10km 0.3.x (uuid issue ids, ESCn in titles; the fake's --v03)
        # and an escalation whose (string) id has quotes and markup: the page must pass it intact
        v03_issues = os.path.join(tmp, 'v03.json')
        with open(v03_issues, 'w', encoding='utf-8') as f:
            json.dump({'sessions': {}, 'issues': [dict(QUOTED, description='Quoted.'),
                                                  dict(DONE_ESC, id='d9-0000', title='done: ESC9: the goals are met')]}, f)
        v03 = Loop('v03', 'v03', '<ROOT>', argv=[sys.executable, FAKE, 'mcp', '--read-only', '--v03',
                                                 '--golden', os.path.join(GOLDEN, 'basic'), '--sessions', v03_issues])
        loops = [fake_loop('basic'), fake_loop('mixed'), fake_loop('fresh'), v03] + stopped_loops(tmp)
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
                    const empty = [...m.querySelectorAll('[id^=ch]')].filter(d => !d.querySelector('canvas') && !(d.id === 'chRole' && d.textContent.includes('No usage recorded yet'))).map(d => d.id);
                    return {loading: m.innerText.includes('Loading…'), empty, h1: (m.querySelector('h1') || {}).textContent,
                            cycles: m.innerText.includes('empty cycles')};   // gone from 10km; a 0.3.x loop still sends them
                }""")
                where = f'{loop} {h}'
                if errors:
                    fails.append(f'{where}: {errors[:]}')
                    errors.clear()
                if bad['loading'] or bad['empty'] or bad['cycles']:
                    fails.append(f'{where}: {bad}')
                print(f'  ok  {where:40} {bad["h1"]!r:.60}' if not (bad['loading'] or bad['empty'] or bad['cycles'])
                      else f'  FAIL {where}')

            page.goto(f'http://127.0.0.1:{port}/')
            for h in VIEWS:
                visit('basic', h)
            page.goto(f'http://127.0.0.1:{port}/?loop=basic#/session/cycle3-worker1-cccc')
            page.wait_for_selector('#alog .say', timeout=10000)
            no_done = page.locator('main button:has-text("done")').count() == 0
            print(f'  {"ok  " if no_done else "FAIL"} an agent\'s session page: no session done button')
            if not no_done:
                fails.append('agent session page: a session done button')
            ok_md = page.locator('#alog .say .md').count() > 0 and page.locator('#alog .tool .md').count() == 0
            print(f'  {"ok  " if ok_md else "FAIL"} agent.log: say and result as markdown, tools as text')
            empty = page.evaluate("""() => { const h = [...document.querySelectorAll('h2')].find(e => e.textContent.trim() === 'USAGE');
                const kv = h && h.nextElementSibling; if (!kv || !kv.classList.contains('kv')) return null;
                return [...kv.children].filter((e, i) => i % 2 === 1 && e.textContent.trim() === '—').length; }""")
            print(f'  {"ok  " if empty == 0 else "FAIL"} session usage: no fields without data')
            if empty != 0:
                fails.append(f'session usage: {empty} empty fields (None: no USAGE block)')
            # a kiro run with neither dollars nor credits: no cost line at all
            page.goto(f'http://127.0.0.1:{port}/?loop=mixed#/session/cycle12-worker1-k')
            page.wait_for_selector('h2:has-text("USAGE")', timeout=10000)
            usage = page.evaluate("""() => { const h = [...document.querySelectorAll('h2')].find(e => e.textContent.trim() === 'USAGE');
                return h && h.nextElementSibling ? h.nextElementSibling.textContent : ''; }""")
            ok_k = '$0.00' not in usage and 'cost' not in usage
            print(f'  {"ok  " if ok_k else "FAIL"} session usage: no cost when no run reports one')
            if not ok_k:
                fails.append('kiro usage: ' + usage[:200])
            if not ok_md:
                fails.append('agent.log markdown: ' + page.inner_html('#alog')[:300])
            for by in ('month', 'day', 'hour', 'cycle'):
                page.evaluate(f"setMB('{by}')")
                page.wait_for_timeout(800)
                if errors:
                    fails.append(f'metrics {by}: {errors[:]}')
                    errors.clear()
            check_status(page, port, fails)
            check_search(page, port, fails)
            check_sidebar(page, port, fails)
            check_stopped(page, port, fails)
            for h in ('#/', '#/issues', '#/issue/e1-0000'):
                visit('v03', h)
            page.goto(f'http://127.0.0.1:{port}/?loop=v03#/issue/e1-0000')
            page.wait_for_selector('main .crumb', timeout=10000)
            crumb, side = page.inner_text('main .crumb'), page.inner_text('.escside')
            ok_03 = 'ESCALATION ESC1' in crumb and 'ESC1' in side and page.locator('.escside .esci.on').count() == 1
            print(f'  {"ok  " if ok_03 else "FAIL"} 10km 0.3.x: uuid issue ids, named ESCn')
            done03 = page.locator('.escside .esci:has-text("the goals are met") .led').get_attribute('class') or ''
            print(f'  {"ok  " if "isdone" in done03.split() else "FAIL"} 10km 0.3.x: a "done: ESCn:" escalation is green')
            if 'isdone' not in done03.split():
                fails.append(f'10km 0.3.x done escalation: {done03!r}')
            if not ok_03:
                fails.append(f'10km 0.3.x issues: {crumb!r} {side!r}')
            page.evaluate("window.go0 = go; window.go = (v, a) => { window.WENT = [v, a] }")
            page.click('.escside .esci:has-text("Quoted id")')
            went = page.evaluate('window.WENT')
            page.evaluate('window.go = window.go0')
            page.goto(f'http://127.0.0.1:{port}/?loop=v03#/issue/' + urllib.parse.quote(QUOTED['id'], safe=''))
            page.wait_for_selector('main textarea', timeout=10000)
            found = page.evaluate('id => !!document.getElementById("ans-" + id) && document.querySelector("main h1").textContent',
                                  QUOTED['id'])
            ok_q = went == ['issue', QUOTED['id']] and found == 'Quoted id'
            print(f'  {"ok  " if ok_q else "FAIL"} 10km 0.3.x: an issue id with quotes reaches the handlers and its page intact')
            if not ok_q:
                fails.append(f'quoted issue id: {went!r} {found!r}')
            for h in MIXED:
                visit('mixed', h)
            visit('mixed', '#/metrics')
            role = page.evaluate("""() => { const o = echarts.getInstanceByDom(document.getElementById('chRole')).getOption();
                return {series: o.series.map(x => [x.name, x.data.map(d => d.value)]), cats: o.yAxis[0].data,
                        title: document.querySelector('#chRole').parentNode.querySelector('h2').textContent} }""")
            cr = dict(role['series']).get('credits') or []
            w = role['cats'].index('worker') if 'worker' in role['cats'] else -1
            if not (w >= 0 and len(cr) > w and cr[w] == 35.5 and 'bars in' not in role['title']):
                fails.append(f'mixed #/metrics: cost by role should show the worker\'s credits as a bar: {role}')
            else:
                print('  ok   metrics: cost by role shows credits as bars')
            visit('fresh', '#/')
            visit('fresh', '#/metrics')
            b.close()
            check_sessions(p, tmp, fails, port)
            check_schedules(p, tmp, fails, port)
            check_issues(p, tmp, fails, port)
            check_budget(p, tmp, fails, port)
            check_health(p, tmp, fails)
            check_notify(p, tmp, fails)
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
