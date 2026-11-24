"""Unit tests: config, actions, loops and the HTTP server, against fake `10km mcp`
servers (tests/fake_loop_server.py, answering from tests/golden/). Standard library only.

    python3 -m unittest discover -s tests
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
sys.path.insert(0, HERE)

from mtv import client, config, loops                               # noqa: E402
from mtv.actions import Actions, build                              # noqa: E402
from mtv.client import Backoff                                      # noqa: E402
from mtv.loops import Loop, LoopUnavailable, from_config, server_env, unwrap  # noqa: E402
from mtv.server import App, serve                                   # noqa: E402

FAKE = os.path.join(HERE, 'fake_loop_server.py')
GOLDEN = os.path.join(HERE, 'golden')


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='mtv-test-')
        self.record = os.path.join(self.tmp, 'calls.jsonl')
        self.die = os.path.join(self.tmp, 'die')
        self.token = os.path.join(self.tmp, 'token')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def script(self, path, body):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('#!/bin/sh\n' + body + '\n')
        os.chmod(path, 0o755)
        return path

    def fake_10km(self, bindir, fixture='basic', *extra):
        """<bindir>/10km: runs the fake server for a golden fixture ('$@' is `mcp [--read-only]`)."""
        args = ' '.join(f'"{a}"' for a in ('--golden', os.path.join(GOLDEN, fixture), '--record', self.record,
                                            '--die-file', self.die, '--token-file', self.token) + extra)
        return self.script(os.path.join(bindir, '10km'), f'exec "{sys.executable}" "{FAKE}" "$@" {args}')

    def loop_root(self, name, fixture='basic', *extra):
        """A loop root whose central/loop/bin/10km is the fake server."""
        root = os.path.join(self.tmp, name)
        self.fake_10km(os.path.join(root, 'central', 'loop', 'bin'), fixture, *extra)
        return root

    def calls(self, tool=None):
        if not os.path.exists(self.record):
            return []
        with open(self.record) as f:
            out = [json.loads(l) for l in f if l.strip()]
        return [c for c in out if 'tool' in c and (tool is None or c['tool'] == tool)]

    def starts(self):
        if not os.path.exists(self.record):
            return []
        with open(self.record) as f:
            return [c for c in map(json.loads, f) if 'start' in c]


class TestConfig(Tmp):
    def test_load_and_roots(self):
        p = os.path.join(self.tmp, 'c.json')
        with open(p, 'w') as f:
            json.dump({'loops': [{'name': 'My Loop', 'root': '/x/a'}, '/x/b'], 'port': '9000'}, f)
        cfg = config.load(p, roots=['/x/b', '/x/c'])
        self.assertEqual([l['id'] for l in cfg['loops']], ['my-loop', 'b', 'c'])   # dedupe, slug
        self.assertEqual(cfg['port'], 9000)
        self.assertFalse(cfg['read_only'])

    def test_errors(self):
        p = os.path.join(self.tmp, 'c.json')
        for body, msg in (('{', 'not valid JSON'), ('[]', 'JSON object'), ('{"lops": []}', 'unknown settings'),
                          ('{"loops": [{"name": "x"}]}', 'needs a "root"')):
            with open(p, 'w') as f:
                f.write(body)
            with self.assertRaises(config.ConfigError) as e:
                config.load(p)
            self.assertIn(msg, str(e.exception))
        with self.assertRaises(config.ConfigError):
            config.load(os.path.join(self.tmp, 'missing.json'))

    def test_duplicate_names(self):
        cfg = config.load(None, [os.path.join(self.tmp, 'a', 'x'), os.path.join(self.tmp, 'b', 'x')])
        self.assertEqual([l['id'] for l in cfg['loops']], ['x', 'x-2'])


class TestActions(unittest.TestCase):
    """Actions become write-tool calls (M58-M66), with 0.1's checks and argv."""

    def test_allow_list(self):
        a = build('resume', {})
        self.assertEqual((a.tool, a.arguments, a.argv, a.writes), ('loop.resume', {}, ['10km', 'resume'], True))
        self.assertEqual(build('start', {}).tool, 'loop.start')
        self.assertEqual(build('dispatch', {}).tool, 'loop.dispatch')
        st = build('status', {})
        self.assertEqual((st.tool, st.writes), ('status.report', False))
        k = build('pause', {'now': 1, 'reason': 'x'})                       # M63
        self.assertEqual((k.tool, k.arguments, k.argv), ('loop.kill', {'reason': 'x'}, ['10km', 'pause', '--now', 'x']))
        s = build('pause', {'reason': ''})
        self.assertEqual((s.tool, s.arguments), ('loop.stop', {}))
        self.assertIsNone(build('rm -rf', {}))
        self.assertIsNone(build('answer', {'id': 'e1'}))                    # needs a resolution (M62)
        self.assertIsNone(build('answer', {'id': 'e1', 'resolution': '  '}))
        self.assertIsNone(build('backlog', {'title': ' '}))
        self.assertIsNone(build('session-done', {}))
        self.assertEqual(build('session-done', {'name': 'n'}).arguments, {'name': 'n'})

    def test_answer_passes_operator(self):
        a = build('answer', {'id': 'e1', 'resolution': 'Yes', 'operator': 'alice'})   # M60: 10km appends
        self.assertEqual((a.tool, a.arguments), ('issues.answer', {'id': 'e1', 'resolution': 'Yes', 'operator': 'alice'}))
        self.assertEqual(a.argv[:4], ['msm', 'issue', 'update', 'e1'])
        self.assertEqual(json.loads(a.argv[4]), {'status': 'answered', 'resolution': 'Yes'})
        r = build('resolve', {'id': 'e1', 'resolution': 'Done'})
        self.assertEqual((r.tool, r.arguments), ('issues.resolve', {'id': 'e1', 'resolution': 'Done'}))

    def test_backlog(self):
        b = build('backlog', {'title': 't', 'severity': 'weird'})
        self.assertEqual(b.tool, 'issues.create_backlog')
        self.assertEqual(b.arguments, {'title': 't', 'description': '', 'severity': 'low'})
        self.assertEqual(json.loads(b.argv[3])['assignee_role'], 'planner')

    def test_not_available(self):
        for cmd, p in (('doctor', {}), ('metrics', {'cycle': '3'}), ('stop', {}), ('session-start', {'user': 'u'})):
            a = build(cmd, p)
            self.assertIsNone(a.tool, cmd)
            self.assertTrue(a.unavailable, cmd)
        self.assertEqual(build('metrics', {'cycle': '3'}).argv, ['10km', 'metrics', '--cycle', '3'])
        self.assertIsNone(build('session-start', {}))


class TestLoops(Tmp):
    def test_unwrap(self):                                                   # M41
        self.assertEqual(unwrap('loop.schema', {'user_version': 2, 'supported': True, 'missing': {}}), [2, True, {}])
        self.assertEqual(unwrap('audits.list', {'rows': [1]}), [1])
        self.assertEqual(unwrap('docs.get', {'name': 'GOALS', 'text': 'g'}), 'g')
        self.assertEqual(unwrap('repos.status', {'repos': []}), [])
        self.assertEqual(unwrap('loop.live', {'a': 1}), {'a': 1})

    def test_server_argv(self):
        self.assertEqual(client.server_argv('/l/a'), ['/l/a/central/loop/bin/10km', 'mcp'])
        self.assertEqual(client.server_argv('/l/a', read_only=True), ['/l/a/central/loop/bin/10km', 'mcp', '--read-only'])
        self.assertEqual(client.server_argv('/l/a', tenkm='/src/10km'), ['/src/10km/bin/10km', 'mcp'])
        self.assertEqual(client.server_argv('/h/loop', ['docker', 'exec', '-i', 'b'], tenkm='/src/10km'),
                         ['docker', 'exec', '-i', 'b', '/h/loop/central/loop/bin/10km', 'mcp'])  # tenkm: local only

    def test_server_env(self):                                               # M29: the operator
        base = {'PATH': '/bin', 'LOOP_SESSION': 's', 'LOOP_ROOT': '/other', 'MSM_DB': 'd', 'USAGE_LOG': 'u',
                'MSM_LOG': 'm', 'MTV_TOKEN': 't', 'MY_TOKEN': 't2', 'HOME': '/h'}
        env = server_env('/l/a', drop=('MY_TOKEN',), base=base)
        self.assertEqual(env, {'PATH': '/bin', 'HOME': '/h'})
        self.assertEqual(server_env('/l/a', tenkm='/src/10km', base=base)['LOOP_ROOT'], '/l/a')
        self.assertNotIn('LOOP_ROOT', server_env('/l/a', tenkm='/src/10km', exec_prefix=['ssh'], base=base))

    def test_from_config(self):
        cfg = config.load(None, ['/l/a'])
        self.assertTrue(from_config(cfg)[0].read_only)                       # actions off: --read-only
        self.assertIn('--read-only', from_config(cfg)[0].argv)
        cfg['allow_actions'] = True
        self.assertEqual(from_config(cfg)[0].argv, ['/l/a/central/loop/bin/10km', 'mcp'])
        cfg['read_only'] = True
        self.assertIn('--read-only', from_config(cfg)[0].argv)
        cfg.update(read_only=False, tenkm='/src/10km', token_env='MY_TOKEN')
        os.environ['MY_TOKEN'] = 'x'
        try:
            lp = from_config(cfg)[0]
        finally:
            del os.environ['MY_TOKEN']
        self.assertEqual(lp.argv, ['/src/10km/bin/10km', 'mcp'])
        self.assertEqual(lp.env['LOOP_ROOT'], '/l/a')
        self.assertNotIn('MY_TOKEN', lp.env)

    def test_server_started_as_operator(self):
        root = self.loop_root('alpha')
        os.environ.update(LOOP_SESSION='agent-session', MTV_TOKEN='secret')
        try:
            lp = Loop('alpha', 'alpha', root)
        finally:
            del os.environ['LOOP_SESSION'], os.environ['MTV_TOKEN']
        try:
            self.assertEqual(lp.call('loop.live')['loop']['current_cycle'], 3)
        finally:
            lp.close()
        st = self.starts()[0]
        self.assertEqual(st['start'][0], 'mcp')
        for k in ('LOOP_SESSION', 'MTV_TOKEN', 'MSM_DB'):
            self.assertNotIn(k, st['env']['keys'])

    def test_one_client_per_loop(self):
        lp = Loop('alpha', 'alpha', self.loop_root('alpha'))
        try:
            ths = [threading.Thread(target=lp.call, args=('loop.live',)) for _ in range(5)]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
            lp.call('cycles.list', {'offset': 0, 'limit': 50})
        finally:
            lp.close()
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(len(self.calls('loop.live')), 5)

    def test_old_tenkm(self):
        root = os.path.join(self.tmp, 'old')
        self.script(os.path.join(root, 'central', 'loop', 'bin', '10km'),
                    'echo "usage: 10km <command>" >&2; exit 1')
        lp = Loop('old', 'old', root)
        with self.assertRaises(LoopUnavailable) as e:
            lp.call('loop.live')
        msg = str(e.exception)
        self.assertIn('needs a 10km update', msg)
        self.assertIn(f'git -C {root}/central/loop fetch origin && git -C {root}/central/loop merge origin/main', msg)
        lp.close()

    def test_version_mismatch(self):
        lp = Loop('x', 'x', self.loop_root('x', 'basic', '--supported', '2099-01-01'))
        with self.assertRaises(LoopUnavailable) as e:
            lp.call('loop.live')
        self.assertIn('2099-01-01', str(e.exception))
        self.assertIn('2026-07-28', str(e.exception))
        lp.close()

    def test_missing_read_tool(self):
        lp = Loop('x', 'x', self.loop_root('x', 'basic', '--drop', 'repos.status'))
        with self.assertRaises(LoopUnavailable) as e:
            lp.call('loop.live')
        self.assertIn('repos.status', str(e.exception))
        self.assertIn('needs a 10km update', str(e.exception))
        lp.close()

    def test_restart_with_backoff(self):
        lp = Loop('alpha', 'alpha', self.loop_root('alpha'), backoff=Backoff(first=0.3, cap=60))
        try:
            lp.call('loop.live')
            open(self.die, 'w').close()
            with self.assertRaises(LoopUnavailable) as e:                    # the server crashes mid-call
                lp.call('loop.live')
            self.assertIn('exited', str(e.exception))
            os.remove(self.die)
            with self.assertRaises(LoopUnavailable) as e:                    # waiting: the reason, at once
                lp.call('loop.live')
            self.assertIn('retries in', str(e.exception))
            time.sleep(0.4)
            self.assertEqual(lp.call('loop.live')['loop']['current_cycle'], 3)   # restarted
            self.assertEqual(len(self.starts()), 2)
        finally:
            lp.close()

    def test_cant_start(self):
        lp = Loop('gone', 'gone', os.path.join(self.tmp, 'gone'))
        with self.assertRaises(LoopUnavailable) as e:
            lp.call('loop.live')
        self.assertIn("can't start", str(e.exception))
        lp.close()


class TestServer(Tmp):
    def start(self, token=None, allow=False, open_access=False, read_only=False, extra=()):
        self.loops = [Loop('basic', 'basic', self.loop_root('basic', 'basic', *extra), read_only=read_only),
                      Loop('mixed', 'mixed', self.loop_root('mixed', 'mixed'), read_only=read_only),
                      Loop('gone', 'gone', os.path.join(self.tmp, 'gone'))]
        self.state = os.path.join(self.tmp, 'state')
        cfg = {'allow_actions': allow, 'operator': 'tester', 'read_only': read_only}
        self.app = App(cfg, self.loops, Actions(self.state), token, open_access)
        self.httpd = serve(self.app, '127.0.0.1', 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        if getattr(self, 'httpd', None):
            self.httpd.shutdown()
            self.httpd.server_close()
            self.app.close()
        super().tearDown()

    def req(self, path, data=None, headers=None, method=None):
        r = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, dict(e.headers), e.read()

    def json(self, path):
        code, _, body = self.req(path)
        self.assertEqual(code, 200, (path, body))
        return json.loads(body)

    def post(self, name, body, headers=None, loop='basic'):
        h = {'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{self.port}'}
        h.update(headers or {})
        code, _, b = self.req(f'/api/{loop}/action/{name}', json.dumps(body).encode(), h)
        return code, json.loads(b)

    def golden(self, fixture, stem):
        with open(os.path.join(GOLDEN, fixture, stem + '.json')) as f:
            return json.load(f)

    def test_pages_and_api(self):
        self.start()
        code, h, body = self.req('/')
        self.assertEqual(code, 200)
        self.assertIn(b'/static/vendor/echarts.min.js', body)
        self.assertEqual(self.req('/static/vendor/echarts.min.js')[0], 200)
        self.assertEqual(self.req('/static/../server.py')[0], 404)
        ls = self.json('/api/loops')['loops']
        self.assertEqual([l['id'] for l in ls], ['basic', 'mixed', 'gone'])
        self.assertEqual(ls[0]['escalations'], 1)                           # open, to the operator
        self.assertEqual(ls[0]['schema'], {'version': 2, 'supported': True, 'missing': {}})   # M41 unwrapped
        self.assertEqual((ls[0]['current_cycle'], ls[0]['phase']), (3, 'execute'))
        self.assertIn('error', ls[2])
        self.assertEqual(self.req('/api/basic/cycle?id=999')[0], 404)        # isError: unknown id (M46)
        self.assertEqual(self.req('/api/basic/cycle?id=abc')[0], 404)
        self.assertEqual(self.req('/api/basic/task?id=nope')[0], 404)
        self.assertEqual(self.req('/api/basic/session')[0], 404)
        self.assertEqual(self.req('/api/nope/live')[0], 404)
        self.assertEqual(self.req('/api/basic/nope')[0], 404)

    def test_routes_return_01_shapes(self):
        """Routes give what mtv 0.1 gave (the golden files), M41 wrappers removed."""
        self.start()
        self.assertEqual(self.json('/api/basic/audits'), self.golden('basic', 'audits.list'))
        self.assertEqual(self.json('/api/mixed/cycle?id=2'),
                         dict(self.golden('mixed', 'cycles.get-2'), imported=True))   # M73
        self.assertEqual(self.json('/api/basic/task?id=1-1-0000-0000'), self.golden('basic', 'tasks.get-1-1-0000-0000'))
        self.assertEqual(self.json('/api/basic/issue?id=e1-0000')['severity'], 'blocking')
        self.assertIn('GREEN', self.json('/api/basic/audit?id=1')['summary'])
        self.assertIsNone(self.json('/api/basic/session?name=cycle1-worker1-cccc')['session'])   # usage only
        log = self.json('/api/basic/log?session=cycle3-worker1-cccc')
        self.assertEqual([e['k'] for e in log['events']], ['text', 'say', 'tool', 'result'])
        self.assertEqual(self.json('/api/basic/log?session=../etc'), {'exists': False, 'events': []})
        docs = self.json('/api/basic/docs')
        self.assertEqual(sorted(docs), ['GOALS', 'LEARNINGS', 'PLAN'])
        self.assertTrue(all(isinstance(v, str) for v in docs.values()))
        self.assertEqual(self.json('/api/basic/metrics?by=month'), self.golden('basic', 'metrics.buckets-month'))
        self.assertEqual(self.json('/api/basic/timeline'), self.golden('basic', 'sessions.timeline'))
        self.assertEqual(self.json('/api/mixed/cycles')['total'], 12)
        st = self.json('/api/basic/status')
        self.assertEqual((st['code'], st['out'], st['argv']), (0, 'loop: running\n', ['10km', 'status']))
        live = self.json('/api/basic/live')
        self.assertEqual(live['loop'], self.golden('basic', 'loop.live')['loop'])
        self.assertEqual(live['repos'], self.golden('basic', 'loop.live')['repos'])

    def test_routes_call_tools_with_limits(self):
        """Each route's tool and the explicit limits of 0.1 (10km's tests/mcpcalls.py MTV_LIMITS)."""
        self.start()
        cases = [
            ('cycles', 'cycles.list', {'offset': 0, 'limit': 50}),
            ('cycles?q=work&offset=50&limit=50', 'cycles.list', {'offset': 50, 'limit': 50, 'q': 'work'}),
            ('cycles?offset=x', 'cycles.list', {'offset': 0, 'limit': 50}),
            ('cycles?limit=9999', 'cycles.list', {'offset': 0, 'limit': 500}),
            ('issues?type=all&status=all&q=&offset=0&limit=50', 'issues.list',
             {'type': 'all', 'status': 'all', 'offset': 0, 'limit': 50}),
            ('issues?type=escalation&status=open&assignee_role=operator&offset=0&limit=50', 'issues.list',
             {'type': 'escalation', 'status': 'open', 'assignee_role': 'operator', 'offset': 0, 'limit': 50}),
            ('issues?assigner_role=operator&severity=high&q=lic', 'issues.list',
             {'assigner_role': 'operator', 'severity': 'high', 'q': 'lic', 'offset': 0, 'limit': 50}),
            ('audits', 'audits.list', {'limit': 500}),
            ('cycle?id=2', 'cycles.get', {'id': 2}),
            ('task?id=1-1-0000-0000', 'tasks.get', {'id': '1-1-0000-0000'}),
            ('issue?id=e1-0000', 'issues.get', {'id': 'e1-0000'}),
            ('audit?id=1', 'audits.get', {'id': 1}),
            ('session?name=cycle3-worker1-cccc', 'sessions.get', {'name': 'cycle3-worker1-cccc'}),
            ('log?session=cycle3-worker1-cccc', 'sessions.log', {'name': 'cycle3-worker1-cccc', 'tail_bytes': 2000000}),
            ('timeline', 'sessions.timeline', {'from': 0, 'limit': 3000}),
            ('timeline?from=10&to=20', 'sessions.timeline', {'from': 10, 'to': 20, 'limit': 3000}),
            ('metrics', 'metrics.buckets', {'by': 'cycle', 'from': 0}),
            ('metrics?by=hour', 'metrics.buckets', {'by': 'hour', 'from': 0}),
            ('metrics?by=day', 'metrics.buckets', {'by': 'day', 'from': 0}),
            ('metrics?by=bogus', 'metrics.buckets', {'by': 'cycle', 'from': 0}),
            ('status', 'status.report', {}),
        ]
        for path, tool, args in cases:
            before = len(self.calls())
            self.json('/api/basic/' + path)
            new = self.calls()[before:]
            self.assertEqual([(c['tool'], c['arguments']) for c in new], [(tool, args)], path)
        before = len(self.calls())
        self.json('/api/basic/docs')
        self.assertEqual([(c['tool'], c['arguments']) for c in self.calls()[before:]],
                         [('docs.get', {'name': n}) for n in ('GOALS', 'PLAN', 'LEARNINGS')])
        before = len(self.calls())
        self.json('/api/basic/log?session=../etc')
        self.assertEqual(self.calls()[before:], [])

    def test_live_etag(self):                                                # M37-M39
        self.start()
        code, h, body = self.req('/api/basic/live')
        self.assertEqual(code, 200)
        d = json.loads(body)
        self.assertEqual(d['actions']['enabled'], False)
        self.assertEqual([l['id'] for l in d['loops']], ['basic', 'mixed', 'gone'])
        self.assertEqual(self.calls('loop.changes')[0]['arguments'], {})
        self.assertEqual(self.req('/api/basic/live', headers={'If-None-Match': h['ETag']})[0], 304)
        self.assertEqual(self.calls('loop.changes')[-1]['arguments'], {'since': 't0'})
        self.assertEqual(len(self.calls('loop.live')), 1)                   # unchanged: not rebuilt
        with open(self.token, 'w') as f:
            f.write('t1')
        self.assertEqual(self.req('/api/basic/live', headers={'If-None-Match': h['ETag']})[0], 304)
        self.assertEqual(len(self.calls('loop.live')), 2)                   # changed: rebuilt, same data
        self.app.forget(self.app.loops['basic'])
        self.assertEqual(self.req('/api/basic/live', headers={'If-None-Match': h['ETag']})[0], 304)

    def test_unavailable_loop(self):
        self.start()
        code, _, body = self.req('/api/gone/live')
        self.assertEqual(code, 503)
        d = json.loads(body)
        self.assertTrue(d['unavailable'])
        self.assertIn("can't start", d['error'])
        self.assertEqual(self.req('/api/gone/cycles')[0], 503)

    def test_old_tenkm_shown(self):
        self.start()
        root = os.path.join(self.tmp, 'old')
        self.script(os.path.join(root, 'central', 'loop', 'bin', '10km'), 'echo "usage: 10km" >&2; exit 1')
        old = Loop('old', 'old', root)
        self.app.loops['old'] = old
        self.app.order.append('old')
        code, _, body = self.req('/api/old/live')
        self.assertEqual(code, 503)
        self.assertIn('needs a 10km update', json.loads(body)['error'])
        self.assertIn('merge origin/main', json.loads(body)['error'])
        self.assertIn('needs a 10km update', self.json('/api/loops')['loops'][-1]['error'])

    def test_read_only(self):
        self.start(allow=True, read_only=True)
        self.json('/api/basic/live')
        self.assertEqual(self.starts()[0]['start'], ['mcp', '--read-only'] + self.starts()[0]['start'][2:])
        st = self.json('/api/basic/live')['actions']
        self.assertFalse(st['enabled'])
        self.assertIn('--read-only', st['reason'])
        code, d = self.post('resume', {})
        self.assertEqual(code, 403)
        self.assertEqual(self.calls('loop.resume'), [])

    def test_missing_write_tool(self):
        self.start(allow=True, extra=('--drop', 'loop.kill'))
        st = self.json('/api/basic/live')['actions']
        self.assertFalse(st['enabled'])
        self.assertIn('loop.kill', st['reason'])
        self.assertEqual(self.post('resume', {})[0], 403)

    def test_actions_off_and_allow_list(self):
        self.start()
        post = lambda name, body, h=None: self.req(f'/api/basic/action/{name}', json.dumps(body).encode(),
                                                   dict({'Content-Type': 'application/json'}, **(h or {})))
        self.assertEqual(post('resume', {})[0], 403)                         # actions off
        self.assertEqual(post('rm', {})[0], 400)
        self.assertEqual(post('resume', {}, {'Origin': 'http://evil.example'})[0], 403)
        self.assertEqual(self.req('/api/basic/action/resume', b'not json')[0], 400)
        self.assertEqual(self.calls('loop.resume'), [])
        self.assertEqual(self.starts(), [])                                  # refused before any call
        self.assertFalse(os.path.exists(os.path.join(self.state, 'actions.jsonl')))

    def test_actions_on(self):
        self.start(allow=True)
        self.assertTrue(self.json('/api/basic/live')['actions']['enabled'])
        self.assertNotIn('--read-only', self.starts()[0]['start'])
        code, r = self.post('answer', {'id': 'e1-0000', 'resolution': 'MIT'})
        self.assertEqual(code, 200)
        self.assertEqual(r['code'], 0)
        self.assertEqual(r['argv'][:4], ['msm', 'issue', 'update', 'e1-0000'])
        self.assertEqual(self.calls('issues.answer')[-1]['arguments'],
                         {'id': 'e1-0000', 'resolution': 'MIT', 'operator': 'tester'})   # M60: 10km appends
        self.post('resolve', {'id': 'e2-0000', 'resolution': 'ok'})
        self.assertEqual(self.calls('issues.resolve')[-1]['arguments']['operator'], 'tester')
        self.post('pause', {'reason': 'operator', 'now': 1})
        self.assertEqual(self.calls('loop.kill')[-1]['arguments'], {'reason': 'operator'})
        self.post('pause', {'reason': 'operator'})
        self.assertEqual(self.calls('loop.stop')[-1]['arguments'], {'reason': 'operator'})
        for cmd, tool in (('resume', 'loop.resume'), ('start', 'loop.start'), ('dispatch', 'loop.dispatch')):
            self.assertEqual(self.post(cmd, {})[0], 200)
            self.assertEqual(len(self.calls(tool)), 1, tool)
        self.post('session-done', {'name': 'cycle3-worker1-cccc'})
        self.assertEqual(self.calls('sessions.done')[-1]['arguments'], {'name': 'cycle3-worker1-cccc'})
        self.post('backlog', {'title': 'T', 'description': 'D', 'severity': 'high'})
        self.assertEqual(self.calls('issues.create_backlog')[-1]['arguments'],
                         {'title': 'T', 'description': 'D', 'severity': 'high'})
        code, r = self.post('answer', {'id': 'e1-0000', 'resolution': 'FAIL'})   # the command fails (M34)
        self.assertEqual(code, 200)
        self.assertEqual((r['code'], r['err']), (1, 'msm: refused'))
        code, r = self.post('session-start', {'user': 'alice'})            # PH5: not available yet
        self.assertEqual(code, 501)
        self.assertIn('not available yet', r['error'])
        code, r = self.post('metrics', {})
        self.assertEqual(code, 501)
        self.assertEqual(self.post('status', {})[1]['code'], 0)
        with open(os.path.join(self.state, 'actions.jsonl')) as f:
            log = [json.loads(l) for l in f]
        self.assertEqual(len(log), 10)                                       # every write-tool call, not status
        first = log[0]
        self.assertEqual(sorted(first), ['argv', 'at', 'code', 'err', 'loop', 'operator', 'root', 'secs'])
        self.assertEqual((first['loop'], first['operator'], first['code'], first['err']),
                         ('basic', 'tester', 0, None))
        self.assertEqual(json.loads(first['argv'][4]), {'status': 'answered', 'resolution': 'MIT'})
        self.assertEqual(log[1]['argv'][:4], ['msm', 'issue', 'update', 'e2-0000'])
        self.assertEqual(log[2]['argv'], ['10km', 'pause', '--now', 'operator'])
        self.assertEqual((log[-1]['code'], log[-1]['err']), (1, 'msm: refused'))

    def test_action_on_unavailable_loop(self):
        self.start(allow=True)
        code, r = self.post('resume', {}, loop='gone')
        self.assertEqual(code, 503)
        self.assertTrue(r['unavailable'])
        with open(os.path.join(self.state, 'actions.jsonl')) as f:
            rec = json.loads(f.readline())
        self.assertEqual((rec['loop'], rec['argv'], rec['code']), ('gone', ['10km', 'resume'], None))
        self.assertIn("can't start", rec['err'])

    def test_token(self):
        self.start(token='s3cret')
        self.assertEqual(self.req('/api/loops')[0], 401)
        self.assertEqual(self.req('/api/loops', headers={'Authorization': 'Bearer nope'})[0], 401)
        self.assertEqual(self.req('/api/loops', headers={'Authorization': 'Bearer s3cret'})[0], 200)
        code, h, _ = self.req('/?token=s3cret')
        self.assertEqual(code, 200)
        self.assertIn('mtv_token=s3cret', h.get('Set-Cookie', ''))
        self.assertEqual(self.req('/api/loops', headers={'Cookie': 'mtv_token=s3cret'})[0], 200)

    def test_open_access(self):
        self.start(open_access=True)
        self.assertTrue(self.app.open_access)
        self.assertIsNone(self.app.token)
        self.assertEqual(self.req('/api/loops')[0], 200)
        self.assertNotIn('Set-Cookie', self.req('/?token=' + 'x')[1])

    def test_no_token_not_local_refused(self):
        self.start()
        self.app.token = None
        H = type(self.httpd.RequestHandlerClass.__name__, (self.httpd.RequestHandlerClass,), {})
        h = H.__new__(H)
        h.client_address = ('10.0.0.5', 1)
        h.headers = {}
        self.assertFalse(h.authed({}))         # no token and not local: refused
        self.app.open_access = True
        self.assertTrue(h.authed({}))          # --no-token: served


if __name__ == '__main__':
    unittest.main()
