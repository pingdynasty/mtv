"""Unit tests: config, actions, loops and the HTTP server, against fake `10km mcp`
servers (tests/fake_loop_server.py, answering from tests/golden/). Standard library only.

    python3 -m unittest discover -s tests
"""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HERE, '..'))
sys.path.insert(0, HERE)

from mtv import __version__ as mtv_version, client, config, loops   # noqa: E402
from mtv.actions import Actions, build, issue_id                    # noqa: E402
from mtv.client import Backoff                                      # noqa: E402
from mtv.loops import Loop, LoopUnavailable, from_config, schedule, server_env, unwrap  # noqa: E402
from mtv.server import STATE_LABELS, App, op_state, op_user, serve  # noqa: E402

# Never the operator's own settings (~/.config/mtv/config.json): a path that can't exist.
os.environ['MTV_CONFIG'] = os.path.join(os.devnull, 'config.json')
import op_sessions                                                  # noqa: E402

FAKE = os.path.join(HERE, 'fake_loop_server.py')
FAKE_EXEC = os.path.join(HERE, 'fake_exec.py')
INSIDE = '/home/monkey/loop'                     # a container loop's root, as the container sees it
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

    def write(self, data):
        p = os.path.join(self.tmp, 'c.json')
        with open(p, 'w') as f:
            json.dump(data, f)
        return p

    def test_exec_loops(self):
        dk = ['docker', 'exec', '-i', 'beta']
        cfg = config.load(self.write({'loops': [
            {'name': 'alpha', 'root': '~/loops/alpha'},
            {'name': 'beta', 'exec': dk, 'root': '~/loop'},          # as written: no ~ expansion
            {'exec': dk, 'root': 'rel/loop'},                        # not made absolute, not checked
            {'exec': ['ssh', 'host'], 'root': '/srv/loop/'},
        ], 'tenkm': '/src/10km'}))
        a, b, c, d = cfg['loops']
        self.assertEqual(a, {'name': 'alpha', 'root': os.path.expanduser('~/loops/alpha'), 'id': 'alpha'})
        self.assertNotIn('exec', a)                                  # without exec: unchanged
        self.assertEqual(b, {'name': 'beta', 'root': '~/loop', 'exec': dk, 'id': 'beta'})
        self.assertEqual((c['root'], c['name']), ('rel/loop', 'loop'))
        self.assertEqual((d['root'], d['name']), ('/srv/loop/', 'loop'))
        self.assertEqual([l['id'] for l in cfg['loops']], ['alpha', 'beta', 'loop', 'loop-2'])
        lb = from_config(dict(cfg, allow_actions=True))[1]          # exec passed through; tenkm doesn't apply
        self.assertEqual(lb.exec_prefix, dk)
        self.assertEqual(lb.argv, dk + ['~/loop/central/loop/bin/10km', 'mcp'])
        self.assertNotIn('LOOP_ROOT', lb.env)

    def test_exec_duplicates(self):
        dk = ['docker', 'exec', '-i', 'beta']
        cfg = config.load(self.write({'loops': [
            {'exec': dk, 'root': INSIDE}, {'name': 'again', 'exec': dk, 'root': INSIDE},   # same loop
            {'exec': ['docker', 'exec', '-i', 'gamma'], 'root': INSIDE},              # another container
            INSIDE,                                                                    # a local loop
        ]}))
        self.assertEqual([(l['root'], l.get('exec')) for l in cfg['loops']],
                         [(INSIDE, dk), (INSIDE, ['docker', 'exec', '-i', 'gamma']), (INSIDE, None)])

    def test_exec_errors(self):
        for loop, msg in (({'exec': [], 'root': '/l'}, '"exec" must be a non-empty list'),
                          ({'exec': 'docker exec -i beta', 'root': '/l'}, '"exec" must be a non-empty list'),
                          ({'exec': ['docker', 3], 'root': '/l'}, 'non-empty strings'),
                          ({'exec': ['docker', ''], 'root': '/l'}, 'non-empty strings'),
                          ({'exec': ['docker']}, 'needs a "root"'),
                          ({'exec': ['docker'], 'root': ['/l']}, '"root" must be a string'),
                          ({'exec': ['docker'], 'root': '/l', 'name': 7}, '"name" must be a string')):
            with self.assertRaises(config.ConfigError) as e:
                config.load(self.write({'loops': [{'root': '/x/a'}, loop]}))
            self.assertTrue(str(e.exception).startswith('loops[1]: '), e.exception)
            self.assertIn(msg, str(e.exception), loop)


class TestActions(unittest.TestCase):
    """Actions become write-tool calls (M58-M60, M62-M65, M83), with 0.1's checks and argv."""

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
        self.assertIsNone(build('backlog', {'title': 't'}))                  # removed: agents add backlog items
        self.assertIsNone(build('session-done', {'name': 'n'}))              # removed: agents mark sessions done

    def test_answer_passes_operator(self):
        a = build('answer', {'id': 'e1', 'resolution': 'Yes', 'operator': 'alice'})   # M60: 10km appends
        self.assertEqual((a.tool, a.arguments), ('issues.answer', {'id': 'e1', 'resolution': 'Yes', 'operator': 'alice'}))
        self.assertEqual(a.argv[:4], ['msm', 'issue', 'update', 'e1'])
        self.assertEqual(json.loads(a.argv[4]), {'status': 'answered', 'resolution': 'Yes'})
        r = build('resolve', {'id': 'e1', 'resolution': 'Done'})
        self.assertEqual((r.tool, r.arguments), ('issues.resolve', {'id': 'e1', 'resolution': 'Done'}))

    def test_issue_ids(self):
        """R409: an integer, from a number, digits or issue<digits>; 10km 0.3.x's uuids as they are."""
        for v, want in ((12, 12), ('12', 12), (' 7 ', 7), ('issue12', 12), (3.0, 3), ('e1-0000', 'e1-0000'),
                        ('5d6c-uuid', '5d6c-uuid'), (0, None), ('0', None), (-1, None), ('-1', None), (True, None),
                        (None, None), ('', None), (1.5, None), ('\uff11', '\uff11'), ('issue\uff11', 'issue\uff11')):
            with self.subTest(v=v):
                self.assertEqual(issue_id(v), want)
        a = build('answer', {'id': '12', 'resolution': 'Yes'})
        self.assertEqual((a.arguments['id'], a.argv[3]), (12, '12'))
        self.assertIsNone(build('resolve', {'id': 0, 'resolution': 'Yes'}))
        self.assertIsNone(build('resolve', {'id': True, 'resolution': 'Yes'}))

    def test_issue_severity_action(self):
        """M117: issues.update(id, severity), whitelisted fields only; an integer id, a severity of the enum."""
        a = build('issue-severity', {'id': '10', 'severity': 'high', 'operator': 'alice', 'status': 'resolved',
                                     'resolution': 'x'})                    # only id and severity are passed
        self.assertEqual((a.tool, a.arguments, a.writes, a.drives), ('issues.update', {'id': 10, 'severity': 'high'},
                                                                     True, False))
        self.assertEqual(a.argv[:4], ['msm', 'issue', 'update', '10'])
        self.assertEqual(json.loads(a.argv[4]), {'severity': 'high'})
        self.assertEqual(build('issue-severity', {'id': 'issue3', 'severity': 'blocking'}).arguments,
                         {'id': 3, 'severity': 'blocking'})
        for p in ({}, {'id': 10}, {'severity': 'low'}, {'id': 10, 'severity': 'urgent'}, {'id': 10, 'severity': 'HIGH'},
                  {'id': 10, 'severity': ['low']}, {'id': 0, 'severity': 'low'}, {'id': True, 'severity': 'low'},
                  {'id': 'e1-0000', 'severity': 'low'}, {'id': 1.5, 'severity': 'low'}):
            self.assertIsNone(build('issue-severity', p), p)

    def test_issue_update_action(self):
        a = build('issue-update', {'id': '7', 'severity': 'low', 'urgent_if': '  ', 'assignee_role': ' backup ', 'x': 1})
        self.assertEqual((a.tool, a.arguments), ('issues.update', {'id': 7, 'severity': 'low', 'urgent_if': None,
                                                                   'assignee_role': 'backup'}))
        self.assertEqual(json.loads(a.argv[4]), {'severity': 'low', 'urgent_if': None, 'assignee_role': 'backup'})
        self.assertEqual(build('issue-update', {'id': 7, 'urgent_if': None}).arguments, {'id': 7, 'urgent_if': None})
        for p in ({'id': 7}, {'id': 7, 'severity': None}, {'id': 7, 'assignee_role': ''}, {'id': 0, 'severity': 'low'},
                  {'id': 7, 'urgent_if': 3}, {'id': 7, 'assignee_role': ['planner']}, {'id': 7, 'assignee_role': None}):
            self.assertIsNone(build('issue-update', p), p)

    def test_budget_set_action(self):
        """M119: budget.set(total), a JSON number above 0 and finite only, passed on as given; argv as 10km's."""
        a = build('budget-set', {'total': 120, 'operator': 'alice', 'unit': 'credits'})
        self.assertEqual((a.tool, a.arguments, a.argv, a.writes, a.drives),
                         ('budget.set', {'total': 120}, ['10km', 'config', 'set', 'budget.total', '120'], True, False))
        self.assertEqual(build('budget-set', {'total': 12.5}).argv[-1], '12.5')
        self.assertEqual(build('budget-set', {'total': 50.0}).argv[-1], '50.0')
        self.assertEqual([build('budget-set', {'total': v}).argv[-1] for v in (0.000001, 2.5e-05, 1e21, 10 ** 20)],
                         ['1e-06', '2.5e-05', '1e+21', '100000000000000000000'])   # as the page's pyNum words them
        for p in ({}, {'total': 0}, {'total': -1}, {'total': '100'}, {'total': True}, {'total': None}, {'total': [5]},
                  {'total': float('inf')}, {'total': float('nan')}, {'total': -0.0}, {'total': 10 ** 400}):
            self.assertIsNone(build('budget-set', p), p)

    def test_issue_create_action(self):
        """issues.create: type, title and assignee_role required, severity of the enum (default low), optional
        description and urgent_if; only those, within ISSUE_LIMITS; never the operator."""
        a = build('issue-create', {'type': ' backlog ', 'title': ' Tidy ', 'assignee_role': 'planner', 'severity': 'high',
                                   'description': 'Line 1\n', 'urgent_if': ' ', 'operator': 'alice', 'status': 'resolved',
                                   'assigner_role': 'worker'})
        want = {'type': 'backlog', 'title': 'Tidy', 'assignee_role': 'planner', 'description': 'Line 1\n', 'severity': 'high'}
        self.assertEqual((a.tool, a.arguments, a.writes, a.drives), ('issues.create', want, True, False))
        self.assertEqual(a.argv[:3], ['msm', 'issue', 'create'])
        self.assertEqual(json.loads(a.argv[3]), want)
        self.assertEqual(build('issue-create', {'type': 'question', 'title': 't', 'assignee_role': 'backup',
                                                'urgent_if': 'the build fails'}).arguments,
                         {'type': 'question', 'title': 't', 'assignee_role': 'backup', 'urgent_if': 'the build fails',
                          'severity': 'low'})
        ok = {'type': 'backlog', 'title': 't', 'assignee_role': 'planner'}
        for bad in ({'title': ' '}, {'type': ''}, {'assignee_role': None}, {'title': 3}, {'severity': 'urgent'},
                    {'severity': None}, {'description': ['x']}, {'urgent_if': 5}, {'title': 'x' * 301},
                    {'type': 'x' * 65}, {'description': 'x' * 20001}, {'urgent_if': 'x' * 2001}):
            self.assertIsNone(build('issue-create', dict(ok, **bad)), bad)
        for k in ('type', 'title', 'assignee_role'):
            self.assertIsNone(build('issue-create', {x: v for x, v in ok.items() if x != k}), k)

    def test_not_available(self):
        for cmd, p in (('doctor', {}), ('stop', {})):
            a = build(cmd, p)
            self.assertIsNone(a.tool, cmd)
            self.assertTrue(a.unavailable, cmd)

    def test_metrics_is_not_available(self):          # metrics.report is gone; the page shows the figures
        a = build('metrics', {'cycle': '3'})
        self.assertEqual((a.tool, a.writes), (None, False))
        self.assertIn('no MCP tool', a.unavailable)

    def test_session_actions(self):
        """spec §4: launch is sessions.start_one_shot (M89), message required; stop and cancel (M83)."""
        a = build('session-start', {'user': 'alice', 'message': 'Fix the plan'})
        self.assertEqual((a.tool, a.arguments, a.writes, a.drives, a.unavailable),
                         ('sessions.start_one_shot', {'user': 'alice', 'message': 'Fix the plan'}, True, True, None))
        self.assertEqual(a.argv, ['10km', 'session', 'start', 'alice', '--detach', '--', 'Fix the plan'])
        for p in ({}, {'user': 'alice'}, {'user': 'alice', 'message': '  '}, {'message': 'm'},
                  {'user': 'alice', 'noagent': True}):
            self.assertIsNone(build('session-start', p), p)                   # no session without an agent
        for cmd, tool, verb in (('session-stop', 'sessions.stop_agent', 'stop'),
                                ('session-cancel', 'sessions.cancel', 'cancel')):
            a = build(cmd, {'name': 'operator-alice-x'})
            self.assertEqual((a.tool, a.arguments, a.argv, a.writes, a.drives),
                             (tool, {'name': 'operator-alice-x'}, ['10km', 'session', verb, 'operator-alice-x'],
                              True, False))
            self.assertIsNone(build(cmd, {}))

    def test_terminal_actions(self):
        """spec §4 task B: the interactive start and restart (M96), typing and resizing (M98, M99)."""
        a = build('session-start-interactive', {'user': 'alice', 'cols': 100, 'rows': 30})
        self.assertEqual((a.tool, a.arguments, a.drives, a.logged),
                         ('sessions.start_interactive', {'user': 'alice', 'cols': 100, 'rows': 30}, True, True))
        self.assertEqual(a.argv, ['10km', 'session', 'start', 'alice', '--terminal', '--cols', '100', '--rows', '30'])
        self.assertEqual(build('session-start-interactive', {'user': 'alice'}).arguments,
                         {'user': 'alice', 'cols': 120, 'rows': 36})
        for p in ({}, {'user': ' '}, {'user': 'a', 'cols': 0}, {'user': 'a', 'rows': 1001}, {'user': 'a', 'cols': '80'},
                  {'user': 'a', 'cols': True}):
            self.assertIsNone(build('session-start-interactive', p), p)
        r = build('session-restart', {'name': 'operator-alice-x'})
        self.assertEqual((r.tool, r.arguments, r.argv, r.drives, r.logged),
                         ('sessions.restart_interactive', {'name': 'operator-alice-x'},
                          ['10km', 'session', 'run', 'operator-alice-x', '--terminal'], True, True))
        w = build('terminal-write', {'name': 'n', 'data': 'aGk=', 'lease': 'x'})
        self.assertEqual((w.tool, w.arguments, w.drives, w.logged),
                         ('sessions.terminal_write', {'name': 'n', 'data': 'aGk='}, True, False))   # not logged
        self.assertNotIn('aGk=', w.argv)                                    # keystrokes never in argv
        z = build('terminal-resize', {'name': 'n', 'cols': 80, 'rows': 24})
        self.assertEqual((z.tool, z.arguments, z.logged), ('sessions.terminal_resize',
                                                            {'name': 'n', 'cols': 80, 'rows': 24}, False))
        for cmd, p in (('terminal-write', {'name': 'n'}), ('terminal-write', {'data': 'aGk='}),
                       ('terminal-resize', {'name': 'n', 'cols': 80}), ('session-restart', {})):
            self.assertIsNone(build(cmd, p), (cmd, p))


    def test_schedule_actions(self):
        """M116: run now and changes (times, prompt, timezone, timeout, enabled), each one tool call; never create."""
        r = build('schedule-run', {'name': ' backup '})
        self.assertEqual((r.tool, r.arguments, r.argv, r.writes, r.drives),
                         ('schedules.run', {'name': 'backup'}, ['10km', 'schedule', 'run', 'backup'], True, False))
        u = build('schedule-update', {'name': 'backup', 'times': ['0 7 * * 1', ' ', '@cycles 5 '], 'timezone': '',
                                      'timeout': 60, 'enabled': True, 'operator': 'alice'})   # operator: not passed
        want = {'times': ['0 7 * * 1', '@cycles 5'], 'timezone': None, 'timeout': 60, 'enabled': True}   # '': UTC
        self.assertEqual((u.tool, u.arguments, u.drives), ('schedules.update', dict(want, name='backup'), False))
        self.assertEqual(u.argv[:4], ['msm', 'schedule', 'update', 'backup'])
        self.assertEqual(json.loads(u.argv[4]), want)
        self.assertEqual(build('schedule-update', {'name': 'x', 'prompt': ' prompts/r.md ', 'run': 'y'}).arguments,
                         {'name': 'x', 'prompt': 'prompts/r.md'})                   # run: ignored (gone from 10km)
        for cmd, p in (('schedule-run', {}), ('schedule-run', {'name': ' '}),
                       ('schedule-create', {'name': 'x', 'times': ['@daily'], 'prompt': 'p.md'}),    # no such action
                       ('schedule-update', {'name': 'x', 'run': 'script id'}),                       # not a field
                       ('schedule-update', {'name': 'x', 'prompt': ' '}), ('schedule-update', {'name': 'x', 'prompt': 3}),
                       ('schedule-update', {'times': ['@daily']}),                                   # no name
                       ('schedule-update', {'name': 'x'}), ('schedule-update', {'name': 'x', 'enabled': None}),  # nothing
                       ('schedule-update', {'name': 'x', 'times': [' ']}), ('schedule-update', {'name': 'x', 'times': '@daily'}),
                       ('schedule-update', {'name': 'x', 'timeout': 0}), ('schedule-update', {'name': 'x', 'timeout': True}),
                       ('schedule-update', {'name': 'x', 'timeout': '60'}), ('schedule-update', {'name': 'x', 'enabled': 1}),
                       ('schedule-update', {'name': 'x', 'timezone': 3})):
            self.assertIsNone(build(cmd, p), (cmd, p))


class TestLoops(Tmp):
    def test_schedule_row(self):
        """loops.schedule: the one place that reads 10km's schedule fields (M115)."""
        r = schedule({'name': 'backup', 'times': '["@daily"]', 'enabled': 0, 'extra': 1})
        self.assertEqual(r, dict(dict.fromkeys(loops.SCHEDULE_FIELDS), name='backup', times=['@daily'], enabled=False))
        self.assertEqual(schedule({'times': ['@hourly'], 'enabled': True})['times'], ['@hourly'])
        self.assertEqual(schedule({'times': 'not json'})['times'], ['not json'])
        self.assertEqual(schedule({'times': None})['times'], [])
        self.assertEqual(schedule(None)['enabled'], False)

    def test_unwrap(self):                                                   # M41
        self.assertEqual(unwrap('loop.schema', {'user_version': 2, 'supported': True, 'missing': {}}), [2, True, {}])
        self.assertEqual(unwrap('schedules.list', {'rows': [1]}), {'rows': [1]})  # a new tool: as it is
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


class TestExecLoops(Tmp):
    """Container loops: the server runs through the exec prefix (tests/fake_exec.py
    standing in for `docker exec -i beta`), the loop's root being INSIDE, a path that
    doesn't exist on the host; fake_exec maps it to a temporary directory."""

    def setUp(self):
        super().setUp()
        self.host = self.loop_root('beta')
        self.execs = os.path.join(self.tmp, 'execs.jsonl')

    def prefix(self, *extra):
        return [sys.executable, FAKE_EXEC, '--map', f'{INSIDE}={self.host}', '--record', self.execs, *extra,
                'beta']

    def loop(self, *extra, **kw):
        cfg = {'loops': [{'id': 'beta', 'name': 'beta', 'root': INSIDE, 'exec': self.prefix(*extra)}],
               'allow_actions': True, 'tenkm': '/src/10km'}               # tenkm: not for exec loops
        cfg.update(kw)
        return from_config(cfg, backoff=Backoff(first=0.3, cap=60))[0]

    def exec_runs(self):
        if not os.path.exists(self.execs):
            return []
        with open(self.execs) as f:
            return [json.loads(l) for l in f]

    def test_argv_and_env(self):
        self.assertFalse(os.path.exists(INSIDE))
        os.environ.update(LOOP_SESSION='agent-session', LOOP_ROOT='/other', MSM_DB='/other/db', MTV_TOKEN='s')
        try:
            lp = self.loop()
        finally:
            for k in ('LOOP_SESSION', 'LOOP_ROOT', 'MSM_DB', 'MTV_TOKEN'):
                del os.environ[k]
        try:
            self.assertEqual(lp.argv, self.prefix() + [f'{INSIDE}/central/loop/bin/10km', 'mcp'])
            self.assertEqual(lp.call('loop.live')['loop']['current_cycle'], 3)
        finally:
            lp.close()
        run, = self.exec_runs()
        self.assertEqual(run['exec'], ['beta', f'{INSIDE}/central/loop/bin/10km', 'mcp'])
        for k in ('LOOP_SESSION', 'LOOP_ROOT', 'MSM_DB', 'MTV_TOKEN'):           # nothing of the host's loop
            self.assertNotIn(k, run['env'])
        st, = self.starts()
        self.assertEqual(st['start'][0], 'mcp')
        self.assertIsNone(st['env']['LOOP_ROOT'])

    def test_read_only_through_exec(self):
        for lp in (self.loop(read_only=True), self.loop(allow_actions=False)):
            try:
                lp.call('loop.live')
                self.assertEqual(lp.missing_write_tools(), list(loops.WRITE_TOOLS))
            finally:
                lp.close()
        self.assertEqual([r['exec'][-2:] for r in self.exec_runs()], [['mcp', '--read-only']] * 2)
        self.assertEqual([s['start'][:2] for s in self.starts()], [['mcp', '--read-only']] * 2)

    def test_old_tenkm_through_exec(self):
        self.script(os.path.join(self.host, 'central', 'loop', 'bin', '10km'),
                    'echo "usage: 10km <command>" >&2; exit 1')
        lp = self.loop()
        try:
            with self.assertRaises(LoopUnavailable) as e:
                lp.call('loop.live')
        finally:
            lp.close()
        msg = str(e.exception)
        self.assertIn('needs a 10km update', msg)
        dk = ' '.join(self.prefix())
        self.assertIn(f'{dk} git -C {INSIDE}/central/loop fetch origin && '
                      f'{dk} git -C {INSIDE}/central/loop merge origin/main', msg)   # run through exec
        self.assertNotIn(self.host, msg.replace(f'{INSIDE}={self.host}', ''))      # no host path of the loop
        self.assertIn('its last error: usage: 10km <command>', msg)

    def test_exec_fails(self):
        """A stopped container: docker exits 1 before stdout, as an old 10km does (mtv
        keys on the exit); the reason also names the exec command and its error."""
        lp = self.loop('--down')
        try:
            with self.assertRaises(LoopUnavailable) as e:
                lp.call('loop.live')
        finally:
            lp.close()
        msg = str(e.exception)
        self.assertIn('needs a 10km update', msg)
        self.assertIn('the exec command', msg)
        self.assertIn('its last error: Error response from daemon: container beta is not running', msg)

    def test_restart_through_exec(self):
        lp = self.loop()
        try:
            lp.call('loop.live')
            open(self.die, 'w').close()
            with self.assertRaises(LoopUnavailable) as e:
                lp.call('loop.live')
            self.assertIn('exited', str(e.exception))
            os.remove(self.die)
            with self.assertRaises(LoopUnavailable) as e:
                lp.call('loop.live')
            self.assertIn('retries in', str(e.exception))
            time.sleep(0.4)
            self.assertEqual(lp.call('loop.live')['loop']['current_cycle'], 3)
        finally:
            lp.close()
        self.assertEqual(len(self.exec_runs()), 2)                           # restarted through exec
        self.assertEqual(len(self.starts()), 2)


class TestServer(Tmp):
    def start(self, token=None, allow=False, open_access=False, read_only=False, extra=(), sessions=False):
        self.sessions = op_sessions.write(os.path.join(self.tmp, 'sessions.json'))
        self.loops = [Loop('basic', 'basic', self.loop_root('basic', 'basic', '--sessions', self.sessions, *extra),
                           read_only=read_only),
                      Loop('mixed', 'mixed', self.loop_root('mixed', 'mixed'), read_only=read_only),
                      Loop('gone', 'gone', os.path.join(self.tmp, 'gone'))]
        self.state = os.path.join(self.tmp, 'state')
        cfg = {'allow_actions': allow, 'allow_sessions': sessions, 'operator': 'tester', 'read_only': read_only}
        self.app = App(cfg, self.loops, Actions(self.state), token, open_access)
        self.httpd = serve(self.app, '127.0.0.1', 0)
        self.port = self.httpd.server_address[1]
        # A short poll so that tearDown's shutdown() returns at once rather than after up to 0.5 s.
        threading.Thread(target=self.httpd.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()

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
        self.assertIn(b'/static/favicon.svg', body)
        self.assertEqual(self.req('/static/favicon.svg')[0], 200)
        self.assertEqual(self.req('/static/../server.py')[0], 404)
        ls = self.json('/api/loops')['loops']
        self.assertEqual([l['id'] for l in ls], ['basic', 'mixed', 'gone'])
        self.assertEqual(ls[0]['escalations'], 2)        # loop.live's open escalations to the operator
        self.assertEqual(ls[0]['schema'], {'version': 5, 'supported': True, 'missing': {}})   # M41 unwrapped
        self.assertEqual((ls[0]['current_cycle'], ls[0]['phase']), (3, 'execute'))
        self.assertIn('error', ls[2])
        self.assertEqual(self.req('/api/basic/cycle?id=999')[0], 404)        # isError: unknown id (M46)
        self.assertEqual(self.req('/api/basic/cycle?id=abc')[0], 404)
        self.assertEqual(self.req('/api/basic/task?id=nope')[0], 404)
        for bad in ('e1-0000', '0', '-2', '999', ''):                       # R409: ids are integers from 1
            self.assertEqual(self.req('/api/basic/issue?id=' + bad)[0], 404, bad)
        self.assertEqual(self.req('/api/basic/session')[0], 404)
        self.assertEqual(self.req('/api/nope/live')[0], 404)
        self.assertEqual(self.req('/api/basic/nope')[0], 404)

    def test_routes_return_01_shapes(self):
        """Routes give what mtv 0.1 gave (the golden files), M41 wrappers removed."""
        self.start()
        self.assertEqual(self.req('/api/basic/audits')[0], 404)              # gone: schedules replace them
        self.assertEqual(self.req('/api/basic/audit?id=1')[0], 404)
        self.assertEqual(self.json('/api/mixed/cycle?id=2'),
                         dict(self.golden('mixed', 'cycles.get-2'), imported=True))   # M73
        self.assertEqual(self.json('/api/basic/task?id=1-1-0000-0000'), self.golden('basic', 'tasks.get-1-1-0000-0000'))
        self.assertEqual(self.json('/api/basic/issue?id=2'),                 # R409: numbered, ESC1 is 2
                         dict(self.golden('basic', 'issues.get-e1-0000'), id=2))
        self.assertEqual(self.json('/api/basic/issue?id=issue2')['id'], 2)   # as 10km names it in text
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
        before = len(self.calls())
        live = self.json('/api/basic/live')
        self.assertEqual([c['tool'] for c in self.calls()[before:] if c['tool'].startswith('issues.')], [])
        self.assertEqual([e['id'] for e in live['escalations']], [2, 4, op_sessions.ESC_ISSUE])   # loop.live's
        loop = {k: v for k, v in self.golden('basic', 'loop.live')['loop'].items() if k != 'empty_cycles'}
        self.assertEqual(live['loop'], loop)     # M41: after 10km 0.3 the loop has no empty_cycles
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
            ('schedules', 'schedules.list', {}),                                     # M115
            ('cycle?id=2', 'cycles.get', {'id': 2}),
            ('task?id=1-1-0000-0000', 'tasks.get', {'id': '1-1-0000-0000'}),
            ('issue?id=2', 'issues.get', {'id': 2}),                              # R409: an integer
            ('issue?id=issue2', 'issues.get', {'id': 2}),
            ('session?name=cycle3-worker1-cccc', 'sessions.get', {'name': 'cycle3-worker1-cccc'}),
            ('log?session=cycle3-worker1-cccc', 'sessions.log', {'name': 'cycle3-worker1-cccc', 'tail_bytes': 2000000}),
            ('timeline', 'sessions.timeline', {'from': 0, 'limit': 3000}),
            ('sessions', 'sessions.search', {'offset': 0, 'limit': 50}),                # M113: History
            ('sessions?role=worker&status=done&closed=true&q=w1&cycle=3&offset=50', 'sessions.search',
             {'role': 'worker', 'status': 'done', 'closed': True, 'q': 'w1', 'cycle': 3, 'offset': 50, 'limit': 50}),
            ('sessions?closed=bogus&cycle=x', 'sessions.search', {'offset': 0, 'limit': 50}),
            ('sessions?schedule=backup&role=backup', 'sessions.search',                   # a schedule's role;
             {'role': 'backup', 'offset': 0, 'limit': 50}),                                 # no schedule filter
            ('timeline?from=10&to=20', 'sessions.timeline', {'from': 10, 'to': 20, 'limit': 3000}),
            ('metrics', 'metrics.buckets', {'by': 'cycle', 'from': 0}),
            ('metrics?by=hour', 'metrics.buckets', {'by': 'hour', 'from': 0}),
            ('metrics?by=day', 'metrics.buckets', {'by': 'day', 'from': 0}),
            ('metrics?by=bogus', 'metrics.buckets', {'by': 'cycle', 'from': 0}),
            ('status', 'status.report', {}),
            ('worktrees?name=operator-alice-run1', 'sessions.worktrees',             # M84: explicit limits
             {'name': 'operator-alice-run1', 'max_commits': 50, 'max_files': 200}),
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
        for bad in ('../etc', '', 'a%20b', 'x;rm'):                            # validated as /api/log does
            self.assertEqual(self.req('/api/basic/worktrees?name=' + bad)[0], 404, bad)
            self.assertEqual(self.req('/api/basic/opsession?name=' + bad)[0], 404, bad)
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

    def test_metrics_action_answers_not_available(self):
        self.start(allow=True)
        code, r = self.post('metrics', {'cycle': 3})
        self.assertNotEqual(code, 200)
        self.assertIn('no MCP tool', r['error'])
        self.assertFalse(self.calls('metrics.report'))

    def test_missing_write_tool(self):
        self.start(allow=True, extra=('--drop', 'loop.kill'))
        st = self.json('/api/basic/live')['actions']
        self.assertFalse(st['enabled'])
        self.assertIn('loop.kill', st['reason'])
        self.assertEqual(self.post('resume', {})[0], 403)

    def test_tools_mtv_no_longer_calls(self):
        """A server without sessions.done keeps its actions: mtv doesn't call it (nor issues.create_backlog, gone)."""
        self.start(allow=True, extra=('--drop', 'sessions.done'))
        self.assertTrue(self.json('/api/basic/live')['actions']['enabled'])

    def add_to_file(self, **kw):
        """Add to the fake's --sessions file: sessions (name -> entry) and schedules (name -> row)."""
        with open(self.sessions) as f:
            d = json.load(f)
        for k, v in kw.items():
            d.setdefault(k, {}).update(v)
        with open(self.sessions, 'w') as f:
            json.dump(d, f)

    def schedule(self, name):
        """A schedule's row on the Schedules page (/api/<loop>/schedules)."""
        return next(r for r in self.json('/api/basic/schedules')['rows'] if r['name'] == name)

    def test_schedules(self):
        """M115: the Schedules page's rows, loop.live's schedules, and a schedule's run on its session."""
        self.start()
        rows = self.json('/api/basic/schedules')['rows']
        self.assertEqual([r['name'] for r in rows], ['auditor', 'backup'])
        self.assertEqual(rows[1], self.golden('basic', 'schedules.get-backup'))
        self.assertEqual(rows[0], self.golden('basic', 'schedules.get-auditor'))
        self.assertEqual(self.req('/api/basic/schedule?name=auditor')[0], 404)  # no such route: the page lists them
        live = self.json('/api/basic/live')
        self.assertEqual([(r['name'], r['enabled']) for r in live['schedules']], [('auditor', True), ('backup', False)])
        self.assertNotIn('audits', live)
        self.assertNotIn('audits', live['counts'])
        run = {'name': 'schedule-backup-1-x7k2', 'role': 'backup', 'cycle': None, 'status': 'done', 'kind': None,
               'handle': None, 'working_directory': None,
               'started_at': '2024-03-01T02:30:00Z', 'ended_at': '2024-03-01T02:31:00Z'}
        self.add_to_file(sessions={'schedule-backup-1-x7k2': {'row': run, 'removed': True}},
                         schedules={'backup': dict(rows[1], last_session='schedule-backup-1-x7k2', last_status='done',
                                                   last_started_at=run['started_at'], last_ended_at=run['ended_at'])})
        self.assertEqual(self.json('/api/basic/schedules')['rows'][1]['last_status'], 'done')
        got = self.json('/api/basic/session?name=schedule-backup-1-x7k2')['session']
        self.assertEqual((got['role'], got['kind']), ('backup', None))             # a schedule's run: its role
        self.assertNotIn('schedule', self.json('/api/basic/session?name=cycle3-worker1-cccc')['session'])

    def test_schedules_on_an_older_10km(self):
        """A loop's 10km without schedules (0.4): the page says it needs an update; nothing else changes."""
        self.start(allow=True, extra=('--drop', 'schedules.list', '--drop', 'schedules.get', '--drop', 'schedules.run'))
        r = self.json('/api/basic/schedules')
        self.assertEqual(r['rows'], [])
        self.assertIn('needs a 10km update', r['unsupported'])
        st = self.json('/api/basic/live')['actions']
        self.assertTrue(st['enabled'])                                     # the other actions stay
        self.assertFalse(st['schedules']['enabled'])
        self.assertIn('schedules.run', st['schedules']['reason'])
        code, d = self.post('schedule-run', {'name': 'backup'})
        self.assertEqual(code, 403)
        self.assertIn('schedules.run', d['error'])
        self.assertEqual(self.calls('schedules.run'), [])

    def test_schedule_actions(self):
        """M116 with --allow-actions: run now and changes; no create; only times, prompt, timezone, timeout, enabled."""
        self.start(allow=True)
        self.assertEqual(self.json('/api/basic/live')['actions']['schedules'], {'enabled': True, 'reason': ''})
        code, r = self.post('schedule-run', {'name': 'backup'})
        self.assertEqual((code, r['code'], r['argv']), (200, 0, ['10km', 'schedule', 'run', 'backup']))
        self.assertEqual(self.calls('schedules.run')[-1]['arguments'], {'name': 'backup'})
        self.assertEqual(self.schedule('backup')['due_at'], '2024-03-01T12:30:00Z')
        code, r = self.post('schedule-update', {'name': 'backup', 'enabled': True, 'times': ['@hourly']})
        self.assertEqual((code, r['code']), (200, 0))
        self.assertEqual(self.calls('schedules.update')[-1]['arguments'],
                         {'name': 'backup', 'enabled': True, 'times': ['@hourly']})
        got = self.schedule('backup')
        self.assertEqual((got['enabled'], got['times'], got['prompt']), (True, ['@hourly'], 'prompts/backup.md'))
        for name, body in (('schedule-update', {'name': 'backup', 'run': 'script rm -rf /'}),
                           ('schedule-create', {'name': 'x', 'times': ['@daily'], 'prompt': 'p.md'}),
                           ('schedule-update', {'name': 'backup'})):                  # changes nothing
            self.assertEqual(self.post(name, body)[0], 400, body)
        self.assertEqual(self.calls('schedules.create'), [])
        self.assertEqual(len(self.calls('schedules.update')), 1)
        code, r = self.post('schedule-update', {'name': 'backup', 'timezone': None, 'timeout': None})   # R58: clear
        self.assertEqual((code, r['code']), (200, 0))
        self.assertEqual(self.calls('schedules.update')[-1]['arguments'], {'name': 'backup', 'timezone': None,
                                                                           'timeout': None})
        got = self.schedule('backup')
        self.assertEqual((got['timezone'], got['timeout']), (None, None))
        self.assertEqual(self.post('schedule-update', {'name': 'backup', 'prompt': 'prompts/other.md'})[1]['code'], 0)
        self.assertEqual(self.schedule('backup')['prompt'], 'prompts/other.md')
        code, r = self.post('schedule-run', {'name': 'nope'})                  # 10km refuses: isError
        self.assertEqual(code, 200)
        self.assertIsNone(r['code'])
        self.assertIn('no schedule', r['err'])
        self.assertEqual(self.post('schedule-run', {'name': 'backup'},
                                   {'Origin': 'http://evil.example'})[0], 403)        # cross-origin
        with open(os.path.join(self.state, 'actions.jsonl')) as f:
            log = [json.loads(l) for l in f]
        self.assertEqual([l['argv'][:3] for l in log], [['10km', 'schedule', 'run'], ['msm', 'schedule', 'update'],
                                                        ['msm', 'schedule', 'update'], ['msm', 'schedule', 'update'],
                                                        ['10km', 'schedule', 'run']])

    def test_schedules_without_their_write_tools(self):
        """A server that reads schedules but lacks schedules.update: no schedule actions, the others stay."""
        self.start(allow=True, extra=('--drop', 'schedules.update'))
        st = self.json('/api/basic/live')['actions']
        self.assertTrue(st['enabled'])
        self.assertEqual(st['schedules'], {'enabled': False, 'reason': "The loop's MCP server lacks schedules.update: "
                                                                       'it needs a 10km update.'})
        self.assertEqual(len(self.json('/api/basic/schedules')['rows']), 2)
        self.assertEqual(self.post('schedule-run', {'name': 'backup'})[0], 403)
        self.assertEqual(self.post('resume', {})[0], 200)
        self.assertEqual(self.calls('schedules.run'), [])

    def test_schedule_actions_off(self):
        self.start()
        st = self.json('/api/basic/live')['actions']['schedules']
        self.assertFalse(st['enabled'])
        self.assertEqual(self.post('schedule-run', {'name': 'backup'})[0], 403)
        self.assertEqual(self.calls('schedules.run'), [])

    def file_issue(self, iid):
        """An issue of the fake's --sessions file, as the issue page reads it."""
        return self.json(f'/api/basic/issue?id={iid}')

    def test_issue_management(self):
        """Any issue, not only the operator's escalations: severity (M117), answer and resolve, with the operator."""
        self.start(allow=True)
        self.assertEqual(self.json('/api/basic/live')['actions']['severity'], {'enabled': True, 'reason': ''})
        b = op_sessions.BACKLOG_ISSUE                                          # a backlog item for the planner
        code, r = self.post('issue-severity', {'id': b, 'severity': 'blocking'})
        self.assertEqual((code, r['code'], r['argv'][:4]), (200, 0, ['msm', 'issue', 'update', str(b)]))
        self.assertEqual(self.calls('issues.update')[-1]['arguments'], {'id': b, 'severity': 'blocking'})   # no operator
        self.assertEqual(self.file_issue(b)['severity'], 'blocking')
        for body in ({'id': b, 'severity': 'urgent'}, {'id': b}, {'id': 'x-1', 'severity': 'low'}):
            self.assertEqual(self.post('issue-severity', body)[0], 400, body)
        self.assertEqual(len(self.calls('issues.update')), 1)
        code, r = self.post('answer', {'id': b, 'resolution': 'Keep config.env as it is'})
        self.assertEqual((code, r['code']), (200, 0))
        self.assertEqual(self.calls('issues.answer')[-1]['arguments'],
                         {'id': b, 'resolution': 'Keep config.env as it is', 'operator': 'tester'})
        self.assertEqual(self.file_issue(b)['status'], 'answered')
        code, r = self.post('resolve', {'id': b, 'resolution': 'Done'})
        self.assertEqual((code, r['code']), (200, 0))
        got = self.file_issue(b)
        self.assertEqual((got['status'], got['resolution']), ('resolved', 'Done\n\n(by tester via mtv)'))
        self.assertEqual(self.post('resolve', {'id': b, 'resolution': ' '})[0], 400)   # a text is required
        self.assertEqual(self.post('issue-severity', {'id': b, 'severity': 'low'},
                                   {'Origin': 'http://evil.example'})[0], 403)          # cross-origin
        with open(os.path.join(self.state, 'actions.jsonl')) as f:
            log = [json.loads(l) for l in f]
        self.assertEqual([json.loads(l['argv'][4]) for l in log],
                         [{'severity': 'blocking'}, {'status': 'answered', 'resolution': 'Keep config.env as it is'},
                          {'status': 'resolved', 'resolution': 'Done'}])
        self.assertEqual({l['operator'] for l in log}, {'tester'})

    def test_issue_create(self):
        """issues.create from the page: the new issue, numbered after the loop's, read back by its page."""
        self.start(allow=True)
        self.assertEqual(self.json('/api/basic/live')['actions']['create'], {'enabled': True, 'reason': ''})
        code, r = self.post('issue-create', {'type': 'backlog', 'title': 'Follow up', 'assignee_role': 'planner',
                                             'description': 'Follow-up to issue10: tidy', 'severity': 'high',
                                             'assigner_role': 'curator'})
        self.assertEqual((code, r['code'], r['argv'][:3]), (200, 0, ['msm', 'issue', 'create']))
        self.assertEqual(self.calls('issues.create')[-1]['arguments'],
                         {'type': 'backlog', 'title': 'Follow up', 'assignee_role': 'planner',
                          'description': 'Follow-up to issue10: tidy', 'severity': 'high'})   # whitelisted only
        new = json.loads(r['out'])
        got = self.json(f"/api/basic/issue?id={new['id']}")
        self.assertEqual((got['title'], got['assigner_role'], got['assignee_role'], got['status'], got['severity']),
                         ('Follow up', 'operator', 'planner', 'open', 'high'))
        self.assertEqual(new['id'], 12)                                   # after the golden 1-4 and the file's 9-11
        for body in ({'type': 'backlog', 'title': ' ', 'assignee_role': 'planner'},
                     {'type': 'backlog', 'title': 't', 'assignee_role': 'planner', 'severity': 'urgent'}):
            self.assertEqual(self.post('issue-create', body)[0], 400, body)
        code, r = self.post('issue-create', {'type': 'backlog', 'title': 'FAIL', 'assignee_role': 'planner'})
        self.assertEqual((code, r['code'], r['err']), (200, 1, 'msm: refused'))
        self.assertEqual(self.post('issue-create', {'type': 'backlog', 'title': 't', 'assignee_role': 'planner'},
                                   {'Origin': 'http://evil.example'})[0], 403)
        self.assertEqual(len(self.calls('issues.create')), 2)
        with open(os.path.join(self.state, 'actions.jsonl')) as f:
            log = [json.loads(l) for l in f]
        self.assertEqual([l['argv'][:3] for l in log], [['msm', 'issue', 'create']] * 2)

    def test_issue_create_on_an_older_10km(self):
        """A server without issues.create: creating is off with why; the other actions, severity included, stay."""
        self.start(allow=True, extra=('--drop', 'issues.create'))
        st = self.json('/api/basic/live')['actions']
        self.assertTrue(st['enabled'] and st['severity']['enabled'])
        self.assertEqual(st['create'], {'enabled': False, 'reason': "The loop's MCP server lacks issues.create: "
                                                                    'it needs a 10km update.'})
        code, r = self.post('issue-create', {'type': 'backlog', 'title': 't', 'assignee_role': 'planner'})
        self.assertEqual(code, 403)
        self.assertIn('issues.create', r['error'])
        self.assertEqual(self.calls('issues.create'), [])

    def test_issue_severity_on_an_older_10km(self):
        """A server without issues.update (10km 0.5): the severity control is off with why; answer and resolve stay."""
        self.start(allow=True, extra=('--drop', 'issues.update'))
        st = self.json('/api/basic/live')['actions']
        self.assertTrue(st['enabled'])
        self.assertEqual(st['severity'], {'enabled': False, 'reason': "The loop's MCP server lacks issues.update: "
                                                                      'it needs a 10km update.'})
        code, r = self.post('issue-severity', {'id': op_sessions.BACKLOG_ISSUE, 'severity': 'high'})
        self.assertEqual(code, 403)
        self.assertIn('issues.update', r['error'])
        self.assertEqual(self.calls('issues.update'), [])
        self.assertEqual(self.post('resolve', {'id': op_sessions.BACKLOG_ISSUE, 'resolution': 'Done'})[1]['code'], 0)

    def set_backoff(self, rows):
        """The fake's launch_backoff (M118), in its --sessions file; the loop's token changes with it."""
        with open(self.sessions) as f:
            d = json.load(f)
        d['launch_backoff'] = rows
        with open(self.sessions, 'w') as f:
            json.dump(d, f)
        with open(self.token, 'w') as f:
            f.write('t-backoff-%d' % len(rows))

    def test_loop_health_reads(self):
        """M118, M120, M121: launch_backoff in the live view, failed gate runs (with explicit limits; a cycle's
        own), the host's figures; the features the page shows them by."""
        self.start()
        live = self.json('/api/basic/live')
        self.assertEqual((live['features'], live['launch_backoff']), ({'gates': True, 'host': True}, []))
        golden = self.golden('basic', 'gates.failures')['rows']
        g = self.json('/api/basic/gates')                                   # the page: no logs, one more asked
        self.assertEqual(g, {'rows': [{k: v for k, v in r.items() if k not in ('log_tail', 'log_truncated')}
                                      for r in golden], 'more': False})
        self.assertEqual(self.calls('gates.failures')[-1]['arguments'], {'limit': 21, 'tail_bytes': 0})
        self.assertEqual(self.json('/api/basic/gates?cycle=3')['rows'], golden[:2])      # with their logs
        self.assertEqual(self.calls('gates.failures')[-1]['arguments'], {'limit': 50, 'tail_bytes': 2000, 'cycle': 3})
        self.assertEqual(self.json('/api/basic/gates?session=cycle2-worker2-cccc')['rows'], golden[2:])
        self.assertEqual(self.calls('gates.failures')[-1]['arguments'],
                         {'limit': 50, 'tail_bytes': 2000, 'session': 'cycle2-worker2-cccc'})
        self.assertEqual(self.json('/api/basic/gates?session=a%20b'), {'rows': []})
        self.json('/api/basic/gates?cycle=x')
        self.assertNotIn('cycle', self.calls('gates.failures')[-1]['arguments'])
        self.assertEqual(self.json('/api/mixed/gates'), {'rows': [], 'more': False})   # no gate runs
        h = self.json('/api/basic/host')
        self.assertEqual({k: v for k, v in h.items() if k != 'at'},
                         {k: v for k, v in self.golden('basic', 'host.stats').items() if k != 'at'})
        self.set_backoff([{'role': 'worker', 'strikes': 3, 'held_until': '2026-11-20T12:05:00Z', 'limit': 8}])
        self.assertEqual(self.json('/api/basic/live')['launch_backoff'][0]['strikes'], 3)

    def gate_rows(self, n):
        """n failed gate runs in the fake's --sessions file, newest first (the "gates" rows)."""
        with open(self.sessions) as f:
            d = json.load(f)
        d['gates'] = [{'session': f's{i}', 'cycle': i % 3, 'repo': 'proj', 'command': 'make test', 'rc': 1, 'killed': False,
                       'started_at': None, 'ended_at': None, 'secs': None, 'log_tail': 'x', 'log_truncated': False}
                      for i in range(n)]
        with open(self.sessions, 'w') as f:
            json.dump(d, f)

    def test_gate_pages(self):
        """The latest pages * 20 runs in one call, at most 200, `more` while there are earlier ones within that; a
        session's runs by `session`, or on a 10km without it (--narrow) among the latest 200."""
        for narrow in (False, True):
            with self.subTest(narrow=narrow):
                self.start(extra=('--narrow',) if narrow else ())
                self.gate_rows(45)
                pages = [self.json(f'/api/basic/gates?pages={n}') for n in (1, 2, 3)]
                self.assertEqual([[r['session'] for r in p['rows']] for p in pages],
                                 [[f's{i}' for i in range(min(45, n * 20))] for n in (1, 2, 3)])
                self.assertEqual([p['more'] for p in pages], [True, True, False])
                self.assertEqual(self.calls('gates.failures')[-1]['arguments'], {'limit': 61, 'tail_bytes': 0})
                self.gate_rows(250)
                top = self.json('/api/basic/gates?pages=99')
                self.assertEqual((len(top['rows']), top['more']), (200, False))           # the latest 200 at most
                self.assertEqual(self.calls('gates.failures')[-1]['arguments'], {'limit': 200, 'tail_bytes': 0})
                self.gate_rows(45)
                self.assertEqual([r['session'] for r in self.json('/api/basic/gates?session=s7')['rows']], ['s7'])
                self.assertEqual(self.calls('gates.failures')[-1]['arguments'],
                                 {'limit': 200, 'tail_bytes': 2000} if narrow else
                                 {'limit': 50, 'tail_bytes': 2000, 'session': 's7'})
                self.tearDown()
                self.setUp()

    def test_issue_update(self):
        """The issue page's record: severity, urgent_if and the assignee in one issues.update, whitelisted; a 10km
        whose issues.update takes severity alone (--narrow) has only that, and refuses the others."""
        self.start(allow=True)
        st = self.json('/api/basic/live')['actions']['update']
        self.assertEqual(st, {'enabled': True, 'reason': '', 'fields': ['severity', 'urgent_if', 'assignee_role']})
        b = op_sessions.BACKLOG_ISSUE
        code, r = self.post('issue-update', {'id': b, 'severity': 'high', 'urgent_if': ' the build fails ',
                                             'assignee_role': 'curator', 'status': 'resolved', 'title': 'x'})
        self.assertEqual((code, r['code'], r['argv'][:4]), (200, 0, ['msm', 'issue', 'update', str(b)]))
        want = {'severity': 'high', 'urgent_if': 'the build fails', 'assignee_role': 'curator'}
        self.assertEqual(json.loads(r['argv'][4]), want)
        self.assertEqual(self.calls('issues.update')[-1]['arguments'], dict(want, id=b))       # whitelisted only
        got = self.file_issue(b)
        self.assertEqual((got['severity'], got['urgent_if'], got['assignee_role']), ('high', 'the build fails', 'curator'))
        code, r = self.post('issue-update', {'id': b, 'urgent_if': ''})                        # empty clears it,
        self.assertEqual((code, json.loads(r['argv'][4])), (200, {'urgent_if': None}))         # sent as null
        self.assertEqual(self.calls('issues.update')[-1]['arguments'], {'id': b, 'urgent_if': None})
        self.assertIsNone(self.file_issue(b)['urgent_if'])
        self.assertEqual(self.post('issue-update', {'id': b, 'urgent_if': None})[0], 200)
        for body in ({'id': b}, {'id': b, 'severity': 'urgent'}, {'id': b, 'assignee_role': ' '},
                     {'id': b, 'assignee_role': 'x' * 65}, {'id': b, 'urgent_if': 'x' * 2001}, {'id': b, 'urgent_if': 5},
                     {'id': 'x-1', 'severity': 'low'}, {'severity': 'low'}):
            self.assertEqual(self.post('issue-update', body)[0], 400, body)
        self.assertEqual(self.post('issue-update', {'id': b, 'severity': 'low'}, {'Origin': 'http://evil.example'})[0], 403)
        self.assertEqual(len(self.calls('issues.update')), 3)
        self.tearDown()
        self.setUp()
        self.start(allow=True, extra=('--narrow',))
        self.assertEqual(self.json('/api/basic/live')['actions']['update']['fields'], ['severity'])
        code, r = self.post('issue-update', {'id': b, 'severity': 'high', 'assignee_role': 'curator'})
        self.assertEqual(code, 403)
        self.assertIn('assignee_role', r['error'])
        self.assertEqual(self.post('issue-update', {'id': b, 'severity': 'blocking'})[1]['code'], 0)
        self.assertEqual(self.calls('issues.update')[-1]['arguments'], {'id': b, 'severity': 'blocking'})
        self.tearDown()
        self.setUp()
        self.start()
        self.assertEqual(self.json('/api/basic/live')['actions']['update']['fields'], [])
        self.assertEqual(self.post('issue-update', {'id': b, 'severity': 'high'})[0], 403)

    def test_loop_health_on_an_older_10km(self):
        """A 10km before M118-M121: no launch_backoff, gates and host say it needs an update, the budget control is off
        with why; the other actions stay."""
        self.start(allow=True, extra=('--pre-m118',))
        live = self.json('/api/basic/live')
        self.assertEqual(live['features'], {'gates': False, 'host': False})
        self.assertNotIn('launch_backoff', live)
        self.assertIn('needs a 10km update', self.json('/api/basic/gates')['unsupported'])
        self.assertIn('needs a 10km update', self.json('/api/basic/host')['unsupported'])
        st = live['actions']
        self.assertTrue(st['enabled'] and st['create']['enabled'])
        self.assertEqual(st['budget'], {'enabled': False, 'reason': "The loop's MCP server lacks budget.set: "
                                                                    'it needs a 10km update.'})
        code, r = self.post('budget-set', {'total': 100})
        self.assertEqual(code, 403)
        self.assertIn('budget.set', r['error'])
        self.assertEqual(self.calls('budget.set') + self.calls('gates.failures') + self.calls('host.stats'), [])

    def test_budget_set(self):
        """M119 with --allow-actions: a positive finite number only, logged; refused cross-origin and with actions off."""
        self.start(allow=True)
        self.assertEqual(self.json('/api/basic/live')['actions']['budget'], {'enabled': True, 'reason': ''})
        code, r = self.post('budget-set', {'total': 120, 'unit': 'credits'})
        self.assertEqual((code, r['code'], r['argv']), (200, 0, ['10km', 'config', 'set', 'budget.total', '120']))
        self.assertEqual(self.calls('budget.set')[-1]['arguments'], {'total': 120})       # whitelisted only
        self.assertEqual(self.post('budget-set', {'total': 7.5})[1]['argv'][-1], '7.5')
        for body in ({'total': 0}, {'total': -5}, {'total': '100'}, {'total': True}, {}, {'total': None}):
            self.assertEqual(self.post('budget-set', body)[0], 400, body)
        h = {'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{self.port}'}
        for raw in (b'{"total": Infinity}', b'{"total": NaN}', b'{"total": 1e999}', b'{"total": 1' + b'0' * 400 + b'}'):
            self.assertEqual(self.req('/api/basic/action/budget-set', raw, h)[0], 400, raw[:20])
        self.assertEqual(self.post('budget-set', {'total': 50}, {'Origin': 'http://evil.example'})[0], 403)
        self.assertEqual(len(self.calls('budget.set')), 2)
        with open(os.path.join(self.state, 'actions.jsonl')) as f:
            log = [json.loads(l) for l in f]
        self.assertEqual([l['argv'] for l in log], [['10km', 'config', 'set', 'budget.total', '120'],
                                                   ['10km', 'config', 'set', 'budget.total', '7.5']])

    def test_loop_health_failures(self):
        """A failing gates.failures or host.stats: its reason as `error`, for the page, not a 404."""
        self.start(extra=('--fail', 'gates.failures', '--fail', 'host.stats'))
        self.assertEqual(self.json('/api/basic/gates?cycle=3'), {'error': 'gates.failures: failed (--fail)'})
        self.assertEqual(self.json('/api/basic/host'), {'error': 'host.stats: failed (--fail)'})

    def test_resume_ends_the_streaks(self):
        """R401 as the fake has it (mtv passes loop.live's launch_backoff on): after resume, the live view has none,
        its cache dropped by the action."""
        self.start(allow=True)
        self.set_backoff([{'role': 'worker', 'strikes': 8, 'held_until': None, 'limit': 8}])
        self.assertEqual(len(self.json('/api/basic/live')['launch_backoff']), 1)
        self.assertEqual(self.post('resume', {})[1]['code'], 0)
        self.assertEqual(self.json('/api/basic/live')['launch_backoff'], [])

    def test_issue_actions_off(self):
        self.start()
        st = self.json('/api/basic/live')['actions']
        self.assertFalse(st['budget']['enabled'])
        self.assertEqual(self.post('budget-set', {'total': 100})[0], 403)
        self.assertEqual(self.calls('budget.set'), [])
        self.assertFalse(st['severity']['enabled'])
        self.assertIn('--allow-actions', st['severity']['reason'])
        self.assertFalse(st['create']['enabled'])
        self.assertEqual(self.post('issue-create', {'type': 'backlog', 'title': 't', 'assignee_role': 'planner'})[0], 403)
        for name, body in (('issue-severity', {'id': op_sessions.BACKLOG_ISSUE, 'severity': 'high'}),
                           ('answer', {'id': op_sessions.BACKLOG_ISSUE, 'resolution': 'x'}),
                           ('resolve', {'id': op_sessions.BACKLOG_ISSUE, 'resolution': 'x'})):
            self.assertEqual(self.post(name, body)[0], 403, name)
        self.assertEqual(self.calls('issues.update') + self.calls('issues.answer') + self.calls('issues.resolve'), [])
        self.assertEqual(self.file_issue(op_sessions.BACKLOG_ISSUE)['severity'], 'low')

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
        code, r = self.post('answer', {'id': 2, 'resolution': 'MIT'})
        self.assertEqual(code, 200)
        self.assertEqual(r['code'], 0)
        self.assertEqual(r['argv'][:4], ['msm', 'issue', 'update', '2'])
        self.assertEqual(self.calls('issues.answer')[-1]['arguments'],
                         {'id': 2, 'resolution': 'MIT', 'operator': 'tester'})   # M60: 10km appends; R409
        self.post('resolve', {'id': '4', 'resolution': 'ok'})                    # a string of digits: an integer
        self.assertEqual(self.calls('issues.resolve')[-1]['arguments']['id'], 4)
        self.assertEqual(self.calls('issues.resolve')[-1]['arguments']['operator'], 'tester')
        self.post('pause', {'reason': 'operator', 'now': 1})
        self.assertEqual(self.calls('loop.kill')[-1]['arguments'], {'reason': 'operator'})
        self.post('pause', {'reason': 'operator'})
        self.assertEqual(self.calls('loop.stop')[-1]['arguments'], {'reason': 'operator'})
        for cmd, tool in (('resume', 'loop.resume'), ('start', 'loop.start'), ('dispatch', 'loop.dispatch')):
            self.assertEqual(self.post(cmd, {})[0], 200)
            self.assertEqual(len(self.calls(tool)), 1, tool)
        for cmd, p in (('session-done', {'name': 'cycle3-worker1-cccc'}),   # removed: unknown actions
                       ('backlog', {'title': 'T', 'description': 'D', 'severity': 'high'})):
            self.assertEqual(self.post(cmd, p)[0], 400, cmd)
        self.assertEqual(self.calls('sessions.done') + self.calls('issues.create_backlog'), [])
        code, r = self.post('answer', {'id': 2, 'resolution': 'FAIL'})   # the command fails (M34)
        self.assertEqual(code, 200)
        self.assertEqual((r['code'], r['err']), (1, 'msm: refused'))
        code, r = self.post('session-start', {'user': 'alice', 'message': 'm'})   # no allow_sessions
        self.assertEqual(code, 403)
        self.assertIn('--allow-sessions', r['error'])
        self.assertEqual(self.post('status', {})[1]['code'], 0)
        with open(os.path.join(self.state, 'actions.jsonl')) as f:
            log = [json.loads(l) for l in f]
        self.assertEqual(len(log), 8)                                        # every write-tool call, not status
        first = log[0]
        self.assertEqual(sorted(first), ['argv', 'at', 'code', 'err', 'loop', 'operator', 'root', 'secs'])
        self.assertEqual((first['loop'], first['operator'], first['code'], first['err']),
                         ('basic', 'tester', 0, None))
        self.assertEqual(json.loads(first['argv'][4]), {'status': 'answered', 'resolution': 'MIT'})
        self.assertEqual(log[1]['argv'][:4], ['msm', 'issue', 'update', '4'])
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


class TestTenkm03(Tmp):
    """A loop on 10km 0.3.x (the fake's --v03): issue ids are strings (uuids), passed as they are,
    and `10km status --json` is format 1 (tests/golden_status/rich-v1.json)."""
    req, json, post = TestServer.req, TestServer.json, TestServer.post

    def setUp(self):
        super().setUp()
        self.loops = [Loop('old', 'old', self.loop_root('old', 'basic', '--v03', '--status',
                                                        os.path.join(HERE, 'golden_status', 'rich-v1.json'),
                                                        '--server-version', '0.3.0'))]
        self.app = App({'state_dir': os.path.join(self.tmp, 'state'), 'allow_actions': True, 'operator': 'tester'},
                       self.loops)
        self.httpd = serve(self.app, '127.0.0.1', 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.app.close()
        super().tearDown()

    def test_string_ids(self):
        ls = self.json('/api/loops')['loops']
        self.assertEqual((ls[0]['escalations'], ls[0]['schema']['version']), (1, 3))
        live = self.json('/api/old/live')
        self.assertEqual([e['id'] for e in live['escalations']], ['e1-0000', 'e2-0000'])
        self.assertEqual(self.json('/api/old/issue?id=e1-0000')['title'], 'ESC1: Pick a license')
        self.assertEqual(self.calls('issues.get')[-1]['arguments'], {'id': 'e1-0000'})
        code, r = self.post('answer', {'id': 'e1-0000', 'resolution': 'MIT'}, loop='old')
        self.assertEqual((code, r['argv'][:4]), (200, ['msm', 'issue', 'update', 'e1-0000']))
        self.assertEqual(self.calls('issues.answer')[-1]['arguments'],
                         {'id': 'e1-0000', 'resolution': 'MIT', 'operator': 'tester'})

    def test_status_format_1(self):
        st = self.json('/api/old/status')
        self.assertEqual((st['status']['format'], st['status']['other_escalations']), (1, 1))
        self.assertNotIn('note', st)


class TestStatusAndVersions(Tmp):
    """10km 0.2's status.get (M114) and the loops' 10km versions (M12), feature-detected in
    tools/list: 'new' is a loop with status.get (tests/golden_status/rich.json, format 3, as 10km
    after 0.4 gives it; its serverInfo version is the fake's 0.2.0), 'old' a 10km 0.1.0
    one, without status.get and with a git describe as its serverInfo version."""
    STATUS = os.path.join(HERE, 'golden_status')
    OLD_VERSION = 'v0.1.0-4-g1a2b3c4'

    req, json = TestServer.req, TestServer.json

    def tearDown(self):
        if getattr(self, 'httpd', None):
            self.httpd.shutdown()
            self.httpd.server_close()
            self.app.close()
        super().tearDown()

    def start(self, status=os.path.join(HERE, 'golden_status', 'rich.json')):
        self.loops = [Loop('new', 'new', self.loop_root('new', 'basic', '--status', status,
                                                        '--server-version', '0.2.0')),
                      Loop('old', 'old', self.loop_root('old', 'mixed', '--server-version', self.OLD_VERSION)),
                      Loop('gone', 'gone', os.path.join(self.tmp, 'gone'))]
        self.app = App({'state_dir': os.path.join(self.tmp, 'state')}, self.loops)
        self.httpd = serve(self.app, '127.0.0.1', 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()

    def status_file(self, data):
        p = os.path.join(self.tmp, 'status.json')
        with open(p, 'w') as f:
            json.dump(data, f)
        return p

    def rich(self):
        with open(os.path.join(self.STATUS, 'rich.json')) as f:
            return json.load(f)

    def test_status_from_status_get(self):
        self.start()
        st = self.json('/api/new/status')
        self.assertEqual(st['status'], self.rich())
        self.assertEqual((st['code'], st['argv']), (0, ['10km', 'status', '--json']))
        self.assertEqual(self.calls('status.report'), [])

    def test_status_falls_back_to_text_on_an_old_loop(self):
        self.start()
        st = self.json('/api/old/status')
        self.assertEqual((st['code'], st['out'], st['argv']), (0, 'loop: running\n', ['10km', 'status']))
        self.assertNotIn('status', st)
        self.assertEqual([c['tool'] for c in self.calls() if c['tool'].startswith('status.')], ['status.report'])

    def test_status_get_error(self):
        self.start(status=os.path.join(self.tmp, 'nothing.json'))       # isError: no database
        st = self.json('/api/new/status')
        self.assertIsNone(st['code'])
        self.assertIsNone(st['status'])
        self.assertIn('no database', st['err'])

    def test_unknown_status_format_falls_back_to_text(self):
        self.start(status=self.status_file(dict(self.rich(), format=4)))
        st = self.json('/api/new/status')
        self.assertEqual(st['out'], 'loop: running\n')
        self.assertIn('format 4', st['note'])

    def settle(self, name='new'):
        """Wait for the loop's background status.get (one per server start), if one started."""
        t = self.app.loops[name].version_thread
        if t is not None:
            t.join(30)

    def test_versions(self):
        self.start()
        ls = {l['id']: l for l in self.json('/api/loops')['loops']}
        self.assertEqual(ls['new']['tenkm'], {'version': '0.2.0', 'commit': None})        # serverInfo's, at once
        self.assertEqual(ls['old']['tenkm'], {'version': self.OLD_VERSION, 'commit': None})
        self.assertNotIn('tenkm', ls['gone'])
        self.settle()
        live = self.json('/api/new/live')
        self.assertEqual((live['version'], live['tenkm']), (mtv_version, {'version': '0.2.0', 'commit': 'a1b2c3d'}))
        self.assertEqual(self.json('/api/old/live')['tenkm'], {'version': self.OLD_VERSION, 'commit': None})
        self.assertEqual(self.json('/api/loops')['loops'][0]['tenkm'], {'version': '0.2.0', 'commit': 'a1b2c3d'})
        self.assertEqual(len(self.calls('status.get')), 1)                  # once per server start
        self.assertIsNone(self.app.loops['old'].version_thread)              # no status.get: never asked

    def test_a_slow_status_get_holds_nothing_up(self):
        """status.get runs in the background: while it is held back (the fake's --status-gate),
        /api/loops and /live answer with serverInfo's version; once it answers, the next /live
        has the commit (a new ETag)."""
        gate = os.path.join(self.tmp, 'gate')
        os.mkfifo(gate)
        fd = os.open(gate, os.O_RDWR)          # held open: the fake's read waits for our line
        self.addCleanup(os.close, fd)
        self.loops = [Loop('new', 'new', self.loop_root('new', 'basic', '--status', os.path.join(self.STATUS, 'rich.json'),
                                                        '--server-version', '0.2.0', '--status-gate', gate))]
        self.app = App({'state_dir': os.path.join(self.tmp, 'state')}, self.loops)
        self.httpd = serve(self.app, '127.0.0.1', 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        self.assertEqual(self.json('/api/new/live')['loop']['current_cycle'], 3)   # starts the server
        self.assertEqual(self.json('/api/loops')['loops'][0]['tenkm'], {'version': '0.2.0', 'commit': None})
        code, h, body = self.req('/api/new/live')
        self.assertEqual((code, json.loads(body)['tenkm']), (200, {'version': '0.2.0', 'commit': None}))
        thread = self.app.loops['new'].version_thread
        self.assertTrue(thread.is_alive())                                   # status.get still held back
        os.write(fd, b'go\n')                                               # let it answer
        thread.join(30)
        self.assertFalse(thread.is_alive())
        code, h2, body = self.req('/api/new/live', headers={'If-None-Match': h['ETag']})
        self.assertEqual(code, 200)                                          # changed: the commit
        self.assertEqual(json.loads(body)['tenkm'], {'version': '0.2.0', 'commit': 'a1b2c3d'})
        self.assertEqual(len(self.calls('status.get')), 1)

    def test_an_upgraded_10km_marks_the_server_stale(self):
        """status.get (the loop's 10km now) newer than serverInfo (the running server's)."""
        self.start(status=self.status_file(dict(self.rich(), version={'tenkm': '0.3.0', 'commit': 'b0b0b0b'})))
        self.json('/api/new/live')
        self.settle()
        self.assertEqual(self.json('/api/new/live')['tenkm'],
                         {'version': '0.3.0', 'commit': 'b0b0b0b', 'server': '0.2.0', 'stale': True})

    def test_version_without_a_commit_or_status(self):
        status = self.status_file(dict(self.rich(), version={'tenkm': '0.2.0', 'commit': None}))
        self.start(status=status)
        self.json('/api/new/live')
        self.settle()
        self.assertEqual(self.json('/api/new/live')['tenkm'], {'version': '0.2.0', 'commit': None})
        os.remove(status)                                                   # status.get fails: serverInfo's
        lp = Loop('again', 'again', self.loop_root('again', 'basic', '--status', status,
                                                   '--server-version', '0.2.2'))
        try:
            lp.call('loop.live')
            self.assertEqual(lp.version(), {'version': '0.2.2', 'commit': None})
            lp.version_thread.join(30)
            self.assertEqual(lp.version(), {'version': '0.2.2', 'commit': None})
            self.assertEqual(len(self.calls('status.get')), 2)              # one each; no retry yet
            lp.version()
            self.assertEqual(len(self.calls('status.get')), 2)
            failed = lp._failed_at
            lp.clock = lambda: failed + loops.VERSION_RETRY + 1                 # the retry is due
            self.status_file(dict(self.rich(), version={'tenkm': '0.2.2', 'commit': 'c0ffee1'}))
            os.replace(os.path.join(self.tmp, 'status.json'), status)
            self.assertEqual(lp.version(), {'version': '0.2.2', 'commit': None})   # still at once
            lp.version_thread.join(30)
            self.assertEqual(len(self.calls('status.get')), 3)
            self.assertEqual(lp.version(), {'version': '0.2.2', 'commit': 'c0ffee1'})
        finally:
            lp.close()
        self.assertIsNone(Loop('none', 'none', os.path.join(self.tmp, 'none')).version())   # no server

    def test_no_thread_for_status_get(self):
        """If the background thread can't start, the failure is noted (one line on stderr) and
        retried after VERSION_RETRY, like a failed call."""
        class NoThread(threading.Thread):
            def start(self):
                raise RuntimeError("can't start new thread")
        lp = Loop('nt', 'nt', self.loop_root('nt', 'basic', '--status', os.path.join(self.STATUS, 'rich.json'),
                                             '--server-version', '0.2.0'))
        try:
            lp.call('loop.live')
            err = io.StringIO()
            with mock.patch.object(loops.threading, 'Thread', NoThread), mock.patch.object(loops.sys, 'stderr', err):
                self.assertEqual(lp.version(), {'version': '0.2.0', 'commit': None})
                self.assertEqual(lp.version(), {'version': '0.2.0', 'commit': None})   # not again yet
            self.assertIsNone(lp.version_thread)
            self.assertIsNotNone(lp._failed_at)
            self.assertEqual(err.getvalue().count('\n'), 1)
            self.assertIn("status.get for the 10km version failed (can't start its thread", err.getvalue())
            failed = lp._failed_at
            lp.clock = lambda: failed + loops.VERSION_RETRY + 1                  # due: a real thread now
            lp.version()
            lp.version_thread.join(30)
            self.assertEqual(lp.version(), {'version': '0.2.0', 'commit': 'a1b2c3d'})
        finally:
            lp.close()

    def test_status_view_refreshes_the_version(self):
        status = self.status_file(self.rich())
        self.start(status=status)
        self.json('/api/new/live')
        self.settle()
        self.assertEqual(self.json('/api/new/live')['tenkm']['commit'], 'a1b2c3d')
        self.status_file(dict(self.rich(), version={'tenkm': '0.2.0', 'commit': 'f00d123'}))
        self.json('/api/new/status')
        self.assertEqual(self.json('/api/new/live')['tenkm']['commit'], 'f00d123')   # rebuilt: new version


class TestOperatorSessions(TestServer):
    """spec §4 (console): allow_sessions, the session actions (M83, M89), the session
    page's state and worktrees (M84, M85) and the dashboard's operator-session rows."""

    def test_state_and_user(self):
        row = lambda **k: {'session': dict({'status': 'active', 'alive': True}, **k)}
        self.assertEqual(op_state(row()), 'running')
        self.assertEqual(op_state(row(alive=False)), 'exited')
        self.assertEqual(op_state(row(alive=None)), 'active')
        self.assertEqual(op_state(row(status='done', alive=None)), 'done')
        self.assertEqual(op_state({'session': None, 'commits': [{'sha': 'a'}]}), 'merged')
        self.assertEqual(op_state({'session': None, 'commits': []}), 'removed')
        self.assertEqual(op_state({'session': None, 'commits': [{'sha': 'a'}], 'cancelled': True}), 'cancelled')  # M111
        self.assertEqual(op_state({'session': None, 'commits': [], 'cancelled': False}), 'removed')
        closed = lambda status, commits=(): {'session': {'status': status, 'closed': True, 'alive': None},
                                             'commits': list(commits)}
        self.assertEqual(op_state(closed('done', [{'sha': 'a'}])), 'merged')              # R344
        self.assertEqual(op_state(closed('expired', [{'sha': 'a'}])), 'merged')           # merged after expiring
        self.assertEqual(op_state(closed('done')), 'closed')
        self.assertEqual(op_state(closed('expired')), 'expired')
        self.assertEqual(op_state(dict(closed('cancelled', [{'sha': 'a'}]), cancelled=True)), 'cancelled')
        self.assertEqual(op_user('operator-alice-ab12'), 'alice')
        self.assertEqual(op_user('operator-al-ice-ab12'), 'al-ice')
        self.assertIsNone(op_user('cycle1-worker1-x'))

    def test_sessions_page_search(self):  # M113 R344: the History page's sessions
        self.start()
        everything = self.json('/api/basic/sessions')
        self.assertEqual(self.json('/api/basic/live')['counts']['sessions'], everything['total'])   # the sidebar's N
        names = [r['name'] for r in everything['rows']]
        self.assertIn('cycle1-worker1-aaaa', names)
        self.assertEqual(everything['total'], len(names))
        self.assertEqual([r['started_at'] for r in everything['rows']],
                         sorted((r['started_at'] for r in everything['rows']), reverse=True))   # newest first
        closed = self.json('/api/basic/sessions?closed=true&role=worker')
        self.assertEqual({r['name'] for r in closed['rows']}, {'cycle1-worker1-aaaa', 'cycle1-worker2-bbbb'})
        self.assertEqual(closed['totals'], {'cost_usd': 0.5, 'credits': 12})        # kept apart
        self.assertEqual(self.json('/api/basic/sessions?status=expired&cycle=1')['total'], 1)
        self.assertEqual([r['name'] for r in self.json('/api/basic/sessions?q=PLANNER-c')['rows']],
                         ['cycle1-planner-cccc'])
        self.assertTrue(all('created_at' not in r and 'started_at' in r for r in everything['rows']))   # R96
        w1 = next(r for r in closed['rows'] if r['name'] == 'cycle1-worker1-aaaa')
        self.assertEqual(w1['usage'], {'runs': 2, 'duration_ms': 660000, 'num_turns': 14, 'input_tokens': 900,
                                       'output_tokens': 4500})                 # M113: summed over its runs

    def test_states_on_the_page(self):
        self.start()
        for name, state in op_sessions.STATES.items():
            d = self.json('/api/basic/opsession?name=' + name)
            self.assertEqual(d['state'], state, name)
            self.assertEqual(d['exit_code'], op_sessions.EXIT_CODES.get(name), name)          # M110
            self.assertEqual(d['cancelled'], name == op_sessions.CANC, name)
        run = self.json('/api/basic/opsession?name=' + op_sessions.RUN)
        self.assertEqual((run['user'], run['kind'], run['label']), ('alice', 'one_shot', 'running'))
        loop = run['worktrees']['repos'][0]
        self.assertEqual((loop['branch'], loop['ahead'], loop['behind'], loop['files']),
                         (op_sessions.RUN, 2, 1, [' M PLAN.md', '?? notes.txt']))
        self.assertEqual(loop['diffstat']['rows'][0]['path'], 'GOALS.md')
        self.assertEqual(self.json('/api/basic/opsession?name=' + op_sessions.DONE)['label'],
                         'done, waiting for the Curator')
        esc = self.json('/api/basic/opsession?name=' + op_sessions.ESC)
        # open issues naming it, of any type, are listed; even an escalation doesn't change its state
        self.assertEqual([(e['id'], e['type']) for e in esc['escalations']],
                         [(op_sessions.BACKLOG_ISSUE, 'backlog'), (op_sessions.ESC_ISSUE, 'escalation')])   # newest first
        self.assertEqual((esc['state'], esc['label']), ('done', 'done, waiting for the Curator'))
        run = self.json('/api/basic/opsession?name=' + op_sessions.RUN)
        self.assertEqual(([e['id'] for e in run['escalations']], run['state']), ([op_sessions.BACKLOG_ISSUE], 'running'))
        self.assertNotIn('escalated', STATE_LABELS)
        self.assertIn({'tool': 'issues.list', 'arguments': {'status': 'open', 'q': op_sessions.ESC, 'offset': 0,
                                                            'limit': 50}}, self.calls('issues.list'))
        merged = self.json('/api/basic/opsession?name=' + op_sessions.MERGED)
        self.assertEqual(([c['subject'] for c in merged['commits']], merged['worktrees']),
                         (['PLAN.md: phase 2'], None))                  # M85: commits once removed
        self.assertIn('sessions.worktrees', [c['tool'] for c in self.calls()])
        self.assertEqual(self.req('/api/basic/opsession?name=operator-nobody-zz')[0], 404)   # isError: unknown
        self.assertEqual(self.json('/api/basic/worktrees?name=' + op_sessions.EXIT)['repos'][1]['files'],
                         [' M src/app.py'])
        self.assertEqual(self.req('/api/basic/worktrees?name=' + op_sessions.MERGED)[0], 404)   # isError

    def test_exit_codes_and_cancelled(self):
        """M110: the exit code is sessions.get's for one-shot and interactive sessions alike;
        M111: a cancelled session is its own state, with its kept branches, never merged."""
        self.start()
        fail = self.json('/api/basic/opsession?name=' + op_sessions.FAIL)
        self.assertEqual((fail['state'], fail['label'], fail['exit_code'], fail['alive']),
                         ('exited', 'agent exited 3', 3, False))
        self.assertEqual(self.json('/api/basic/opsession?name=' + op_sessions.EXIT)['label'], 'agent exited 0')
        self.assertEqual(self.json('/api/basic/opsession?name=' + op_sessions.RUN)['label'], 'running')
        c = self.json('/api/basic/opsession?name=' + op_sessions.CANC)
        self.assertEqual((c['state'], c['label'], c['status'], c['user'], c['cancelled_at'], c['exit_code']),
                         ('cancelled', 'cancelled', 'cancelled', 'alice', '2024-03-01T11:30:00Z', None))  # closed: M110
        self.assertEqual(c['branches'], op_sessions.CANC_BRANCHES)
        self.assertEqual((c['worktrees'], c['escalations'], c['alive']), (None, [], None))
        self.assertNotIn('sessions.terminal_read', [x['tool'] for x in self.calls()])   # sessions.get's code only
        merged = self.json('/api/basic/opsession?name=' + op_sessions.MERGED)
        self.assertEqual((merged['cancelled'], merged['cancelled_at'], merged['branches']), (False, None, []))

    def test_exit_code_before_m110(self):
        """A 10km older than M110: an interactive session's code is terminal_read's (M97)."""
        self.start()
        with open(self.sessions) as f:
            d = json.load(f)
        for n in (op_sessions.TERMX, op_sessions.FAIL):
            d['sessions'][n]['pre_m110'] = True
        with open(self.sessions, 'w') as f:
            json.dump(d, f)
        x = self.json('/api/basic/opsession?name=' + op_sessions.TERMX)
        self.assertEqual((x['state'], x['exit_code'], x['label']), ('exited', 1, 'agent exited 1'))
        self.assertIn({'tool': 'sessions.terminal_read', 'arguments': {'name': op_sessions.TERMX, 'offset': 0,
                                                                        'max_bytes': 0}}, self.calls())
        f = self.json('/api/basic/opsession?name=' + op_sessions.FAIL)
        self.assertEqual((f['state'], f['exit_code'], f['label']), ('exited', None, 'agent exited'))

    def test_dashboard_panel(self):
        self.start()
        rows = {r['name']: r for r in self.json('/api/basic/opsessions')['sessions']}
        self.assertEqual(self.calls('issues.list'), [])   # the dashboard doesn't list them
        self.assertEqual(sorted(rows), sorted([op_sessions.RUN, op_sessions.EXIT, op_sessions.DONE, op_sessions.ESC,
                                               op_sessions.NOAGENT, op_sessions.TERM, op_sessions.TERMX, op_sessions.TERMD,
                                               op_sessions.TERMR,
                                               op_sessions.FAIL]))  # in loop.db
        r = rows[op_sessions.RUN]
        self.assertEqual((r['user'], r['kind'], r['state'], r['ahead'], r['uncommitted'], r['started_at']),
                         ('alice', 'one_shot', 'running', 2, 2, '2024-03-01T10:00:00Z'))
        self.assertEqual((r['status'], r['ended_at']), ('active', None))       # for its duration, "so far"
        self.assertEqual((rows[op_sessions.EXIT]['ahead'], rows[op_sessions.EXIT]['uncommitted']), (1, 1))
        self.assertEqual(rows[op_sessions.ESC]['state'], 'done')
        self.assertEqual((rows[op_sessions.FAIL]['label'], rows[op_sessions.FAIL]['exit_code']), ('agent exited 3', 3))
        self.assertEqual((rows[op_sessions.TERMD]['state'], rows[op_sessions.TERMD]['label']),
                         ('done', 'done, waiting for the Curator'))  # the agent marked it done
        # sessions.get has no alive for a done session: an interactive one's exit code says it's gone (M97)
        self.assertIsNone(self.json('/api/basic/opsession?name=' + op_sessions.TERMR)['alive'])   # unknown
        self.assertEqual(self.json('/api/basic/opsession?name=' + op_sessions.TERMD)['alive'], False)
        self.assertIsNone(self.json('/api/basic/opsession?name=' + op_sessions.DONE)['alive'])   # one-shot: unknown
        self.assertEqual(self.json('/api/mixed/opsessions'), {'sessions': []})

    def test_launch_needs_allow_sessions(self):
        body = {'user': 'alice', 'message': 'Fix the plan'}
        self.start(allow=True)                                   # actions only
        st = self.json('/api/basic/live')['actions']
        self.assertTrue(st['enabled'])
        self.assertEqual(st['sessions']['enabled'], False)
        self.assertIn('--allow-sessions', st['sessions']['reason'])
        code, r = self.post('session-start', body)
        self.assertEqual(code, 403)
        self.assertIn('--allow-sessions', r['error'])
        self.assertEqual(self.calls('sessions.start_one_shot'), [])
        for cmd, tool in (('session-stop', 'sessions.stop_agent'), ('session-cancel', 'sessions.cancel')):
            code, r = self.post(cmd, {'name': op_sessions.RUN})          # work with allow_actions alone
            self.assertEqual((code, r['code']), (200, 0), cmd)
            self.assertEqual(len(self.calls(tool)), 1, tool)
        self.assertEqual(self.calls('sessions.stop_agent')[0]['arguments'], {'name': op_sessions.RUN})
        self.assertEqual(self.calls('sessions.cancel')[0]['arguments'], {'name': op_sessions.RUN})

    def test_launch_without_actions(self):
        self.start(sessions=True)                                # allow_sessions needs allow_actions
        st = self.json('/api/basic/live')['actions']
        self.assertEqual((st['enabled'], st['sessions']['enabled']), (False, False))
        self.assertIn('--allow-actions', st['sessions']['reason'])
        self.assertEqual(self.post('session-start', {'user': 'alice', 'message': 'm'})[0], 403)
        for cmd in ('session-stop', 'session-cancel'):
            self.assertEqual(self.post(cmd, {'name': op_sessions.RUN})[0], 403, cmd)
        self.assertEqual([c for c in self.calls() if c['tool'] in ('sessions.start_one_shot', 'sessions.stop_agent',
                                                                   'sessions.cancel', 'sessions.done')], [])
        self.assertFalse(os.path.exists(os.path.join(self.state, 'actions.jsonl')))

    def test_read_only_refuses_sessions(self):
        self.start(allow=True, sessions=True, read_only=True)
        st = self.json('/api/basic/live')['actions']
        self.assertEqual((st['enabled'], st['sessions']['enabled']), (False, False))
        self.assertEqual(self.post('session-start', {'user': 'alice', 'message': 'm'})[0], 403)
        self.assertEqual(self.post('session-cancel', {'name': op_sessions.RUN})[0], 403)
        self.assertEqual(self.json('/api/basic/opsession?name=' + op_sessions.RUN)['state'], 'running')  # state stays

    def test_launch_stop_cancel(self):
        self.start(allow=True, sessions=True)
        self.assertTrue(self.json('/api/basic/live')['actions']['sessions']['enabled'])
        code, r = self.post('session-start', {'user': 'alice', 'message': 'Fix the plan\nthen mark done'})
        self.assertEqual((code, r['code']), (200, 0))
        name = r['out'].strip()                                  # M86: the session name alone on stdout
        self.assertTrue(name.startswith('operator-alice-'), name)
        self.assertEqual(self.calls('sessions.start_one_shot')[-1]['arguments'],
                         {'user': 'alice', 'message': 'Fix the plan\nthen mark done'})
        self.assertIn(name, [s['name'] for s in self.json('/api/basic/live')['sessions']])   # next refresh
        self.assertEqual(self.json('/api/basic/opsession?name=' + name)['state'], 'running')
        self.assertEqual(self.post('session-start', {'user': 'alice', 'message': ''})[0], 400)   # required
        self.assertEqual(self.post('session-stop', {'name': name})[0], 200)
        d = self.json('/api/basic/opsession?name=' + name)
        self.assertEqual((d['state'], d['exit_code'], d['label']), ('exited', 143, 'agent exited 143'))   # M110
        code, r = self.post('session-cancel', {'name': op_sessions.RUN})
        self.assertEqual(code, 200)
        self.assertIn(f'branch {op_sessions.RUN}', r['out'])               # M81: its branches
        d = self.json('/api/basic/opsession?name=' + op_sessions.RUN)
        self.assertEqual((d['state'], d['exit_code'], [b['repo'] for b in d['branches']]),
                         ('cancelled', None, ['loop', 'project']))          # M111; closed, so no exit code (M110)
        self.assertNotIn(op_sessions.RUN, [s['name'] for s in self.json('/api/basic/opsessions')['sessions']])
        code, _ = self.post('session-cancel', {'name': name}, headers={'Origin': 'http://evil.example'})
        self.assertEqual(code, 403)                              # another origin
        with open(os.path.join(self.state, 'actions.jsonl')) as f:
            log = [json.loads(l) for l in f]
        self.assertEqual([l['argv'][:3] + l['argv'][3:4] for l in log],
                         [['10km', 'session', 'start', 'alice'], ['10km', 'session', 'stop', name],
                          ['10km', 'session', 'cancel', op_sessions.RUN]])
        self.assertEqual(log[0]['argv'][4:], ['--detach', '--', 'Fix the plan\nthen mark done'])
        self.assertEqual({l['operator'] for l in log}, {'tester'})

    def test_missing_session_tool(self):
        self.start(allow=True, sessions=True, extra=('--drop', 'sessions.start_one_shot'))
        st = self.json('/api/basic/live')['actions']
        self.assertTrue(st['enabled'])                           # other actions still work
        self.assertIn('sessions.start_one_shot', st['sessions']['reason'])
        self.assertEqual(self.post('session-start', {'user': 'alice', 'message': 'm'})[0], 403)


def b64(b):
    return base64.b64encode(b).decode('ascii')


class TestTerminal(TestServer):
    """spec §4 task B: the terminal routes (M96-M99), the writer lease, the action log."""

    TERM = op_sessions.TERM

    def lease(self, take=False, lease=None, name=None):
        body = {'name': name or self.TERM, 'take': take}
        if lease:
            body['lease'] = lease
        return self.post('terminal-lease', body)

    def log(self):
        p = os.path.join(self.state, 'actions.jsonl')
        if not os.path.exists(p):
            return []
        with open(p) as f:
            return [json.loads(l) for l in f]

    def test_read_with_limits(self):                                     # M97
        self.start()
        r = self.json(f'/api/basic/terminal?name={self.TERM}')
        self.assertEqual((base64.b64decode(r['data']), r['offset'], r['alive'], r['code']),
                         (op_sessions.TERM_LOG, len(op_sessions.TERM_LOG), True, None))
        self.assertEqual(self.calls('sessions.terminal_read')[-1]['arguments'],
                         {'name': self.TERM, 'offset': 0, 'max_bytes': 65536})          # the 64 KB poll
        r = self.json(f'/api/basic/terminal?name={self.TERM}&offset=4&max_bytes=6')
        self.assertEqual((base64.b64decode(r['data']), r['offset']), (op_sessions.TERM_LOG[4:10], 10))
        self.json(f'/api/basic/terminal?name={self.TERM}&offset=-3&max_bytes=99999999')
        self.assertEqual(self.calls('sessions.terminal_read')[-1]['arguments'],
                         {'name': self.TERM, 'offset': 0, 'max_bytes': 1 << 20})        # capped at 1 MB
        for bad in ('../etc', 'a%20b', ''):
            self.assertEqual(self.req('/api/basic/terminal?name=' + bad)[0], 404, bad)  # validated as /api/log
        self.assertEqual(self.req('/api/basic/terminal?name=operator-nobody-zz')[0], 404)   # isError
        x = self.json(f'/api/basic/terminal?name={op_sessions.TERMX}')
        self.assertEqual((x['alive'], x['code']), (False, 1))
        d = self.json('/api/basic/opsession?name=' + op_sessions.TERMX)
        self.assertEqual((d['state'], d['exit_code'], d['alive']), ('exited', 1, False))   # M110: sessions.get's

    def test_replay_last_mb(self):
        self.start()
        with open(self.sessions) as f:
            d = json.load(f)
        big = bytes(range(256)) * 6000 + b'END'                           # 1.5 MB
        d['sessions'][self.TERM]['terminal']['log'] = b64(big)
        with open(self.sessions, 'w') as f:
            json.dump(d, f)
        r = self.json(f'/api/basic/terminal?name={self.TERM}&replay=1')
        start = len(big) - (1 << 20)
        self.assertEqual(r['start'], start)
        self.assertEqual(base64.b64decode(r['data']), big[start:start + 256 * 1024])     # in chunks
        self.assertEqual(r['offset'], start + 256 * 1024)
        d['sessions'][self.TERM]['terminal']['log'] = b64(b'short')
        with open(self.sessions, 'w') as f:
            json.dump(d, f)
        r = self.json(f'/api/basic/terminal?name={self.TERM}&replay=1')
        self.assertEqual((r['start'], base64.b64decode(r['data'])), (0, b'short'))

    def test_write_resize_restart(self):
        self.start(allow=True, sessions=True)
        self.assertTrue(self.json('/api/basic/live')['actions']['terminal']['enabled'])
        code, l = self.lease()
        self.assertEqual((code, l['writer']), (200, True))
        code, r = self.post('terminal-write', {'name': self.TERM, 'data': b64(b'ls\r'), 'lease': l['lease']})
        self.assertEqual((code, r['code']), (200, 0))
        self.assertEqual(self.calls('sessions.terminal_write')[-1]['arguments'], {'name': self.TERM, 'data': b64(b'ls\r')})
        t = self.json(f'/api/basic/terminal?name={self.TERM}&offset={len(op_sessions.TERM_LOG)}')
        self.assertEqual(base64.b64decode(t['data']), b'ls\r\n$ ')                     # the fake agent echoes
        code, r = self.post('terminal-resize', {'name': self.TERM, 'cols': 90, 'rows': 20, 'lease': l['lease']})
        self.assertEqual((code, r['code']), (200, 0))
        self.assertEqual(self.calls('sessions.terminal_resize')[-1]['arguments'], {'name': self.TERM, 'cols': 90, 'rows': 20})
        self.assertEqual(self.post('terminal-resize', {'name': self.TERM, 'cols': 0, 'rows': 20,
                                                        'lease': l['lease']})[0], 400)
        code, r = self.post('session-restart', {'name': self.TERM})       # refused while alive: 10km's error
        self.assertEqual(code, 200)
        self.assertNotEqual(r['code'], 0)
        self.assertIn('refused', r['err'])
        self.assertEqual(self.post('session-stop', {'name': self.TERM})[0], 200)
        self.assertEqual(self.json('/api/basic/opsession?name=' + self.TERM)['exit_code'], 143)
        code, r = self.post('terminal-write', {'name': self.TERM, 'data': b64(b'x'), 'lease': l['lease']})
        self.assertIn("isn't alive", r['err'])                             # M98's error, shown
        code, r = self.post('session-restart', {'name': self.TERM})
        self.assertEqual((code, r['code']), (200, 0))
        self.assertEqual(self.calls('sessions.restart_interactive')[-1]['arguments'], {'name': self.TERM})
        self.assertEqual(self.json('/api/basic/opsession?name=' + self.TERM)['state'], 'running')
        code, r = self.post('session-start-interactive', {'user': 'alice', 'cols': 100, 'rows': 30})
        self.assertEqual((code, r['code']), (200, 0))
        self.assertEqual(self.calls('sessions.start_interactive')[-1]['arguments'],
                         {'user': 'alice', 'cols': 100, 'rows': 30})
        name = r['out'].strip()
        o = self.json('/api/basic/opsession?name=' + name)
        self.assertEqual((o['kind'], o['state']), ('interactive', 'running'))
        self.assertEqual(base64.b64decode(self.json(f'/api/basic/terminal?name={name}')['data']), b'fake agent\r\n$ ')
        log = self.log()                                                   # opened once; no keystrokes
        self.assertEqual([x['argv'] for x in log],
                         [['mtv', 'terminal', 'open', self.TERM], ['10km', 'session', 'run', self.TERM, '--terminal'],
                          ['10km', 'session', 'stop', self.TERM], ['10km', 'session', 'run', self.TERM, '--terminal'],
                          ['10km', 'session', 'start', 'alice', '--terminal', '--cols', '100', '--rows', '30']])
        self.assertEqual((log[0]['event'], log[0]['how'], log[0]['operator']), ('terminal opened', 'first write', 'tester'))
        with open(os.path.join(self.state, 'actions.jsonl')) as f:
            raw = f.read()
        self.assertNotIn(b64(b'ls\r'), raw)
        self.assertNotIn('ls\\r', raw)

    def test_lease_and_take_over(self):
        self.start(allow=True, sessions=True)
        _, a = self.lease()                                                # tab A
        code, b = self.lease()                                             # tab B: read-only
        self.assertEqual((code, b['writer'], b['lease']), (200, False, None))
        self.assertEqual(self.lease(lease=a['lease'])[1]['lease'], a['lease'])       # A renews
        code, r = self.post('terminal-write', {'name': self.TERM, 'data': b64(b'x')})   # no lease
        self.assertEqual((code, r['writer']), (409, False))
        code, _ = self.post('terminal-write', {'name': self.TERM, 'data': b64(b'x'), 'lease': 'forged'})
        self.assertEqual(code, 409)
        self.assertEqual(self.post('terminal-resize', {'name': self.TERM, 'cols': 80, 'rows': 24})[0], 409)
        self.assertEqual(self.calls('sessions.terminal_write') + self.calls('sessions.terminal_resize'), [])
        code, b = self.lease(take=True)                                     # B takes over
        self.assertEqual((code, b['writer']), (200, True))
        self.assertNotEqual(b['lease'], a['lease'])
        self.assertEqual(self.post('terminal-write', {'name': self.TERM, 'data': b64(b'y'), 'lease': a['lease']})[0], 409)
        self.assertEqual(self.lease(lease=a['lease'])[1]['writer'], False)   # A is read-only now
        self.assertEqual(self.post('terminal-write', {'name': self.TERM, 'data': b64(b'y'), 'lease': b['lease']})[0], 200)
        self.assertEqual(self.lease(name=op_sessions.TERMX)[0], 200)       # one lease per session
        log = self.log()
        self.assertEqual([(x['argv'], x['how']) for x in log], [(['mtv', 'terminal', 'open', self.TERM], 'take over')])

    def test_a_proposed_lease_token_is_granted(self):
        """A tab proposes its token, so a reply it never got can't lock it out of its terminal."""
        self.start(allow=True, sessions=True)
        mine, theirs = 'a' * 24, 'b' * 24
        self.assertEqual(self.lease(lease=mine)[1], {'lease': mine, 'writer': True})
        self.assertEqual(self.lease(lease=mine)[1]['lease'], mine)          # the reply was lost: same token
        self.assertEqual(self.lease(lease=theirs)[1]['writer'], False)      # another tab
        self.assertEqual(self.lease(lease=theirs, take=True)[1]['lease'], theirs)
        code, r = self.lease(name=op_sessions.TERMX, lease='bad token!')   # not a token: a new one
        self.assertEqual((code, r['writer']), (200, True))
        self.assertNotEqual(r['lease'], 'bad token!')

    def test_lease_expires(self):
        self.start(allow=True, sessions=True)
        _, a = self.lease()
        with self.app._lock:
            self.app._leases[('basic', self.TERM)]['at'] -= 60              # A stopped renewing
        code, b = self.lease()
        self.assertEqual(code, 200)
        self.assertNotEqual(b['lease'], a['lease'])

    def test_refused_without_actions_sessions_or_origin(self):
        cases = ((dict(), '--allow-actions'), (dict(allow=True), '--allow-sessions'),
                 (dict(sessions=True), '--allow-actions'),
                 (dict(allow=True, sessions=True, read_only=True), 'Read-only'))
        for kw, why in cases:
            with self.subTest(**kw):
                self.start(**kw)
                st = self.json('/api/basic/live')['actions']['terminal']
                self.assertEqual(st['enabled'], False)
                self.assertIn(why, st['reason'])
                self.assertEqual(self.json(f'/api/basic/terminal?name={self.TERM}')['alive'], True)   # reading works
                for cmd, body in (('terminal-lease', {'name': self.TERM}),
                                  ('terminal-write', {'name': self.TERM, 'data': b64(b'x'), 'lease': 'l'}),
                                  ('terminal-resize', {'name': self.TERM, 'cols': 80, 'rows': 24, 'lease': 'l'}),
                                  ('session-restart', {'name': op_sessions.TERMX}),
                                  ('session-start-interactive', {'user': 'alice'})):
                    code, r = self.post(cmd, body)
                    self.assertEqual(code, 403, cmd)
                    self.assertIn(why, r['error'], cmd)
                self.tearDown()
                self.setUp()
        self.start(allow=True, sessions=True)
        _, l = self.lease()
        evil = {'Origin': 'http://evil.example'}
        for cmd, body in (('terminal-lease', {'name': self.TERM, 'take': True}),
                          ('terminal-write', {'name': self.TERM, 'data': b64(b'x'), 'lease': l['lease']}),
                          ('terminal-resize', {'name': self.TERM, 'cols': 80, 'rows': 24, 'lease': l['lease']}),
                          ('session-restart', {'name': op_sessions.TERMX}),
                          ('session-start-interactive', {'user': 'alice'})):
            self.assertEqual(self.post(cmd, body, headers=evil)[0], 403, cmd)
        self.assertEqual([c for c in self.calls() if c['tool'] in (
            'sessions.terminal_write', 'sessions.terminal_resize', 'sessions.restart_interactive',
            'sessions.start_interactive')], [])

    def test_missing_terminal_tools(self):
        self.start(allow=True, sessions=True, extra=('--drop', 'sessions.terminal_write'))
        st = self.json('/api/basic/live')['actions']
        self.assertTrue(st['sessions']['enabled'])                          # one-shot launch still works
        self.assertIn('sessions.terminal_write', st['terminal']['reason'])
        self.assertEqual(self.post('session-start-interactive', {'user': 'alice'})[0], 403)
        self.assertEqual(self.lease()[0], 403)

    def test_vendor_files_served(self):
        """The bundled xterm.js, its stylesheet and fit addon, with their licences and NOTICE,
        each served with its content type; the page is told both are present."""
        from mtv import server
        self.start()
        t = self.json('/api/loops')['actions']['terminal']
        self.assertEqual((t['xterm'], t['fit']), (True, True))
        for f, ctype in (('xterm.js', 'text/javascript'), ('xterm.css', 'text/css'), ('addon-fit.js', 'text/javascript'),
                         ('XTERM-LICENSE', 'text/plain'), ('ADDON-FIT-LICENSE', 'text/plain'),
                         ('XTERM-NOTICE', 'text/plain')):
            code, h, body = self.req('/static/vendor/' + f)
            self.assertEqual((code, h['Content-Type'].split(';')[0]), (200, ctype), f)
            with open(os.path.join(server.STATIC, 'vendor', f), 'rb') as fh:
                self.assertEqual(body, fh.read(), f)
        self.assertEqual(self.req('/static/vendor/../../calls.jsonl')[0], 404)

    def test_vendor_files_missing(self):
        """Without the files the page is told so, and shows the terminal as plain text."""
        from mtv import server
        static = os.path.join(self.tmp, 'static')
        os.makedirs(os.path.join(static, 'vendor'))
        shutil.copy(os.path.join(server.STATIC, 'index.html'), static)
        self.start()
        old, server.STATIC = server.STATIC, static
        try:
            t = self.json('/api/loops')['actions']['terminal']
            self.assertEqual((t['xterm'], t['fit']), (False, False))
            self.assertEqual(self.req('/static/vendor/xterm.js')[0], 404)
            with open(os.path.join(static, 'vendor', 'xterm.js'), 'w') as fh:
                fh.write('window.Terminal=function(){}')
            with open(os.path.join(static, 'vendor', 'xterm.css'), 'w') as fh:
                fh.write('.xterm{}')
            t = self.json('/api/loops')['actions']['terminal']
            self.assertEqual((t['xterm'], t['fit']), (True, False))   # xterm.js without the fit addon
        finally:
            server.STATIC = old


class TestDisconnects(unittest.TestCase):
    """A browser closing a connection mid-reply is one line on stderr, at most one a minute."""

    def test_one_line_a_minute_with_a_count(self):
        from mtv.server import Disconnects
        t, out = [100.0], io.StringIO()
        d = Disconnects(every=60, clock=lambda: t[0], out=out)
        d.note(('127.0.0.1', 1), BrokenPipeError(32, 'Broken pipe'))
        d.note(('127.0.0.1', 2), ConnectionResetError())
        d.note(('127.0.0.1', 3), BrokenPipeError())
        t[0] += 61
        d.note(('127.0.0.1', 4), BrokenPipeError())
        self.assertEqual(out.getvalue().splitlines(), [
            'mtv: 127.0.0.1 closed the connection (BrokenPipeError)',
            'mtv: 127.0.0.1 closed the connection (BrokenPipeError) (2 more since the last)'])

    def test_the_server_prints_no_traceback_for_a_closed_connection(self):
        from mtv import server
        out, err = io.StringIO(), io.StringIO()
        srv = server.Server.__new__(server.Server)              # no socket needed
        with mock.patch.object(server, 'DISCONNECT_LOG', server.Disconnects(out=out)), \
                mock.patch('sys.stderr', err):
            try:
                raise BrokenPipeError(32, 'Broken pipe')
            except BrokenPipeError:
                srv.handle_error(None, ('127.0.0.1', 5))
        self.assertEqual(out.getvalue(), 'mtv: 127.0.0.1 closed the connection (BrokenPipeError)\n')
        self.assertEqual(err.getvalue(), '')

    def test_a_reply_to_a_closed_connection_is_noted_and_the_connection_closed(self):
        from mtv import server
        H = server.make_handler(mock.Mock())                    # send() needs no app
        h = H.__new__(H)                                        # no socket: a writer that has gone
        h.client_address, h.command, h.request_version = ('127.0.0.1', 6), 'GET', 'HTTP/1.1'
        h.requestline = 'GET /api/loops HTTP/1.1'
        h.close_connection = False

        class Gone:
            def write(self, b):
                raise BrokenPipeError(32, 'Broken pipe')
        h.wfile = Gone()
        out = io.StringIO()
        with mock.patch.object(server, 'DISCONNECT_LOG', server.Disconnects(out=out)):
            h.send(200, {'ok': True})
        self.assertTrue(h.close_connection)
        self.assertEqual(out.getvalue(), 'mtv: 127.0.0.1 closed the connection (BrokenPipeError)\n')


class TestVendor(unittest.TestCase):
    """xterm.js 6.0.0 and @xterm/addon-fit 0.11.0, vendored in mtv/static/vendor/ as ECharts is:
    each file with its licence next to it, and XTERM-NOTICE giving packages, versions and sha256."""
    VENDOR = os.path.join(ROOT, 'mtv', 'static', 'vendor')
    FILES = {'xterm.js': ('@xterm/xterm', '6.0.0'), 'xterm.css': ('@xterm/xterm', '6.0.0'),
             'XTERM-LICENSE': ('@xterm/xterm', '6.0.0'), 'addon-fit.js': ('@xterm/addon-fit', '0.11.0'),
             'ADDON-FIT-LICENSE': ('@xterm/addon-fit', '0.11.0')}

    def notice(self):
        with open(os.path.join(self.VENDOR, 'XTERM-NOTICE'), encoding='utf-8') as f:
            return f.read()

    def test_files_and_licences(self):
        for f in list(self.FILES) + ['XTERM-NOTICE']:
            self.assertTrue(os.path.isfile(os.path.join(self.VENDOR, f)), f)
        for f in ('XTERM-LICENSE', 'ADDON-FIT-LICENSE'):
            with open(os.path.join(self.VENDOR, f), encoding='utf-8') as fh:
                text = fh.read()
            self.assertIn('The xterm.js authors', text, f)
            self.assertIn('Permission is hereby granted, free of charge', text, f)   # MIT

    def test_notice_versions_and_sha256(self):
        text = self.notice()
        rows = {}
        for line in text.splitlines():
            parts = line.split()
            if len(parts) == 4 and parts[0].startswith('@xterm/'):
                rows[parts[3]] = (parts[0], parts[1])
        self.assertEqual(rows, self.FILES)
        sums = dict(reversed(line.split()) for line in text.splitlines() if re.fullmatch(r'[0-9a-f]{64}  \S+', line))
        self.assertEqual(set(sums), set(self.FILES))
        for f, want in sums.items():
            with open(os.path.join(self.VENDOR, f), 'rb') as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), want, f)

    def test_packaged(self):
        """pyproject.toml's package data takes everything in static/vendor/."""
        with open(os.path.join(ROOT, 'pyproject.toml'), encoding='utf-8') as f:
            self.assertIn('"static/vendor/*"', f.read())

    def test_page_uses(self):
        """The page loads the fit addon only when the server reports it, as for xterm.js."""
        with open(os.path.join(ROOT, 'mtv', 'static', 'index.html'), encoding='utf-8') as f:
            page = f.read()
        self.assertIn('/static/vendor/addon-fit.js', page)
        self.assertIn('TT().fit', page)


if __name__ == '__main__':
    unittest.main()
