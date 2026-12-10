"""Tests for tests/parity.py's transform, call mapping and coverage check (spec §6 parity;
10km's docs/requirements-mcp.md M41, M46, M53, M73, M85). Needs no 10km checkout: `make parity`
runs the real server; these run in `make test`.

    python3 -m unittest tests.test_parity
"""
import io
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import parity  # noqa: E402
from mtv.client import ToolError  # noqa: E402

ROOT = '/tmp/some-fixture'


def returns(value):
    return lambda tool, args: value


def fails(tool, args):
    raise ToolError(tool, f'no such {tool}')


class TestGoldenCall(unittest.TestCase):
    def test_every_golden_file_maps_to_a_read_tool(self):
        golden = parity.load_golden()
        self.assertGreater(len(golden), 100)
        for kind, stem in golden:
            with self.subTest(file=f'{kind}/{stem}'):
                tool, args = parity.golden_call(stem)
                self.assertIn(tool, parity.READ_TOOLS)

    def test_recorded_parameters(self):
        """generate.py's docstring: the parameters each file records."""
        self.assertEqual(parity.golden_call('cycles.list'), ('cycles.list', {'offset': 0, 'limit': 20}))
        self.assertEqual(parity.golden_call('issues.list'), ('issues.list', {'offset': 0, 'limit': 20}))
        self.assertEqual(parity.golden_call('schedules.list'), ('schedules.list', {}))
        self.assertEqual(parity.golden_call('loop.live'), ('loop.live', {}))
        self.assertEqual(parity.golden_call('sessions.timeline'), ('sessions.timeline', {}))
        self.assertEqual(parity.golden_call('sessions.log-cycle1-worker1-cccc'),
                         ('sessions.log', {'name': 'cycle1-worker1-cccc', 'tail_bytes': 65536}))
        self.assertEqual(parity.golden_call('sessions.get-missing'), ('sessions.get', {'name': 'missing'}))
        self.assertEqual(parity.golden_call('cycles.get-999'), ('cycles.get', {'id': 999}))
        self.assertEqual(parity.golden_call('schedules.get-backup'), ('schedules.get', {'name': 'backup'}))
        self.assertEqual(parity.golden_call('tasks.get-1-2-0000-0000'), ('tasks.get', {'id': '1-2-0000-0000'}))
        self.assertEqual(parity.golden_call('issues.get-b1-0000'), ('issues.get', {'id': 3}))    # R409: numbered
        self.assertEqual(parity.golden_call('issues.get-missing'), ('issues.get', {'id': 999999}))
        self.assertEqual(parity.golden_call('docs.get-PLAN'), ('docs.get', {'name': 'PLAN'}))
        self.assertEqual(parity.golden_call('gates.failures'), ('gates.failures', {}))         # M120
        self.assertEqual(parity.golden_call('gates.failures-3'), ('gates.failures', {'cycle': 3}))
        self.assertEqual(parity.golden_call('host.stats'), ('host.stats', {}))                  # M121

    def test_metrics_hour_passes_from_zero(self):
        """M53: a live server's hour default is the last 7 days; the golden file holds all."""
        self.assertEqual(parity.golden_call('metrics.buckets-hour'),
                         ('metrics.buckets', {'by': 'hour', 'from': 0}))
        for by in ('cycle', 'day', 'month'):
            self.assertEqual(parity.golden_call(f'metrics.buckets-{by}'), ('metrics.buckets', {'by': by}))

    def test_unknown_file(self):
        for stem in ('loop.changes', 'status.report', 'nope', 'loop.live-x'):
            with self.subTest(stem=stem), self.assertRaises(ValueError):
                parity.golden_call(stem)


class TestToMtv01(unittest.TestCase):
    def test_m41_wrappers(self):
        self.assertEqual(parity.to_mtv01('loop.schema', {'user_version': 2, 'supported': [2], 'missing': []}),
                         [2, [2], []])
        self.assertEqual(parity.to_mtv01('docs.get', {'name': 'GOALS', 'text': '# G\n'}), '# G\n')
        self.assertEqual(parity.to_mtv01('repos.status', {'repos': [{'name': 'loop'}]}), [{'name': 'loop'}])
        self.assertEqual(parity.to_mtv01('loop.live', {'a': 1}), {'a': 1})

    def test_issue_ids(self):
        """M41, R409: integer issue ids back to the fixtures' 0.1 ids; anything else fails."""
        self.assertEqual(parity.to_mtv01('issues.get', {'id': 2, 'type': 'escalation'}),
                         {'id': 'e1-0000', 'type': 'escalation'})
        self.assertEqual(parity.to_mtv01('issues.list', {'total': 1, 'rows': [{'id': 3}]}),
                         {'total': 1, 'rows': [{'id': 'b1-0000'}]})
        live = parity.to_mtv01('loop.live', {'sessions': [], 'counts': {'sessions': 0}, 'escalations': [{'id': 4}],
                                             'backlog': [{'id': 1}], 'schedules': [], 'launch_backoff': []})
        self.assertEqual((live['escalations'], live['backlog']), ([{'id': 'e2-0000'}], [{'id': 'b2-0000'}]))
        for bad in ('e1-0000', '2', True, 99):
            with self.subTest(id=bad), self.assertRaises(AssertionError):
                parity.to_mtv01('issues.get', {'id': bad})
        self.assertEqual(parity.to_mtv01('loop.schema', {'user_version': 4, 'supported': True, 'missing': {}}),
                         [2, True, {}])

    def test_m41_loop_live_without_empty_cycles(self):
        """M41: loop.live's loop has no empty_cycles; 0.1's 0 is given back, and one present fails."""
        live = {'loop': {'id': 1, 'cycle': 3}, 'sessions': [], 'counts': {}, 'escalations': [], 'backlog': [],
                'schedules': [], 'launch_backoff': []}
        self.assertEqual(parity.to_mtv01('loop.live', live)['loop'], {'id': 1, 'cycle': 3, 'empty_cycles': 0})
        self.assertIsNone(parity.to_mtv01('loop.live', dict(live, loop=None))['loop'])
        with self.assertRaises(AssertionError):
            parity.to_mtv01('loop.live', dict(live, loop={'id': 1, 'empty_cycles': 0}))

    def test_schedules_for_audits(self):
        """M115: loop.live has schedules, removed for the golden files; audits anywhere fail."""
        live = {'loop': {'id': 1}, 'sessions': [], 'counts': {'cycles': 1}, 'escalations': [], 'backlog': [],
                'schedules': [{'name': 'auditor', 'enabled': True}], 'launch_backoff': []}
        self.assertNotIn('schedules', parity.to_mtv01('loop.live', live))
        for bad in (dict(live, audits=[]), dict(live, loop={'id': 1, 'last_audit': 0}),
                    dict(live, counts={'audits': 1}), dict(live, counts={'last_audit_at': None}),
                    {k: v for k, v in live.items() if k != 'schedules'}, dict(live, schedules=[{'id': 1}])):
            with self.subTest(live=bad), self.assertRaises(AssertionError):
                parity.to_mtv01('loop.live', bad)
        self.assertEqual(parity.to_mtv01('loop.schema', {'user_version': 5, 'supported': True, 'missing': {}}),
                         [2, True, {}])
        s = parity._session_to_mtv01({'name': 'x', 'started_at': 'a', 'ended_at': None, 'kind': None})
        self.assertEqual(s, {'name': 'x', 'created_at': 'a', 'updated_at': 'a'})

    def test_launch_backoff(self):
        """M118: loop.live's launch_backoff, a list of {role, strikes, held_until, limit}, is removed; else it fails."""
        row = {'role': 'worker', 'strikes': 3, 'held_until': '2026-11-20T12:05:00Z', 'limit': 8}
        live = {'loop': {'id': 1}, 'sessions': [], 'counts': {}, 'escalations': [], 'backlog': [], 'schedules': [],
                'launch_backoff': [row, dict(row, role='planner', held_until=None, limit=None)]}
        self.assertNotIn('launch_backoff', parity.to_mtv01('loop.live', live))
        for bad in ({k: v for k, v in live.items() if k != 'launch_backoff'}, dict(live, launch_backoff={}),
                    dict(live, launch_backoff=[{'role': 'worker'}]), dict(live, launch_backoff=[dict(row, x=1)])):
            with self.subTest(live=bad), self.assertRaises(AssertionError):
                parity.to_mtv01('loop.live', bad)

    def test_host_shape(self):
        """M121: host.stats by shape: the file's keys, each a value of its type or null."""
        want = {'load': [1.25, 0.9, 0.75], 'cpus': 8, 'mem_total': 1, 'mem_available': 1, 'disk_total': 1,
                'disk_free': 1, 'at': 1.5}
        self.assertIsNone(parity.host_shape(want, dict(want, load=[3, 2.5, 2], cpus=10, at=99)))
        self.assertIsNone(parity.host_shape(want, dict(want, load=None, mem_total=None, mem_available=None)))
        for bad in (dict(want, cpus='8'), dict(want, load=[1, 'x']), dict(want, extra=1),
                    {k: v for k, v in want.items() if k != 'at'}, dict(want, disk_free=True), []):
            with self.subTest(got=bad):
                self.assertIsNotNone(parity.host_shape(want, bad))
        self.assertIsNone(parity.check_file('host.stats', {}, want, returns(dict(want, cpus=2)), ROOT))
        cpu = dict(want, cpu={'busy': 5, 'total': 20.5})                      # cpu: optional, counters or null
        for got in (want, dict(want, cpu=None), dict(want, cpu={'busy': 1.5, 'total': 9})):
            self.assertIsNone(parity.host_shape(cpu, got), got)
        for got in (dict(want, cpu={'busy': 1}), dict(want, cpu={'busy': 'x', 'total': 1}), dict(want, cpu=[1, 2])):
            self.assertIsNotNone(parity.host_shape(cpu, got), got)
        self.assertIn('load', parity.check_file('host.stats', {}, want, returns(dict(want, cpus=None, load={})), ROOT))

    def test_m41_wrong_shape(self):
        with self.assertRaises(AssertionError):
            parity.to_mtv01('repos.status', [{'name': 'loop'}])
        with self.assertRaises(AssertionError):
            parity.to_mtv01('docs.get', {'name': 'GOALS'})

    def test_m73_imported(self):
        row = {'id': 1, 'headline': 'imported FROM project history: x', 'planner_session': None}
        plain = {'id': 2, 'headline': 'PH1: work', 'planner_session': 'p'}
        self.assertEqual(parity.to_mtv01('cycles.get', dict(row, imported=True)), row)
        self.assertEqual(parity.to_mtv01('cycles.list', {'total': 2, 'offset': 0, 'rows': [
            dict(row, imported=True), dict(plain, imported=False)]}),
            {'total': 2, 'offset': 0, 'rows': [row, plain]})
        for bad in (dict(row), dict(row, imported=False), dict(row, planner_session='p', imported=True),
                    dict(plain, imported=True), dict(row, imported=1)):
            with self.subTest(cycle=bad), self.assertRaises(AssertionError):
                parity.to_mtv01('cycles.list', {'total': 1, 'offset': 0, 'rows': [bad]})
            with self.subTest(cycle=bad), self.assertRaises(AssertionError):
                parity.to_mtv01('cycles.get', bad)

    def test_m85_kind_and_commits_dropped(self):
        s = {'name': 'operator-x', 'role': 'operator'}
        self.assertEqual(parity.to_mtv01('sessions.get', dict(s, kind='one_shot', commits=[])), s)
        self.assertEqual(parity.to_mtv01('sessions.get', s), s)


class TestCheckFile(unittest.TestCase):
    def test_match_after_normalise(self):
        """normalise() runs on the server's output: root and alive as in the golden file."""
        want = {'root': '<ROOT>', 'alive': '<bool>'}
        self.assertIsNone(parity.check_file('loop.live', {}, want,
                                            returns({'root': ROOT, 'alive': True}), ROOT))

    def test_difference(self):
        msg = parity.check_file('loop.live', {}, {'a': 1}, returns({'a': 2}), ROOT)
        self.assertIn('differs', msg)
        self.assertIn('-  "a": 1', msg)
        self.assertIn('+  "a": 2', msg)

    def test_m46_null_is_a_tool_error(self):
        self.assertIsNone(parity.check_file('cycles.get', {'id': 999}, None, fails, ROOT))
        self.assertIn('M46', parity.check_file('cycles.get', {'id': 999}, None, returns({'id': 999}), ROOT))
        self.assertIn('tool error', parity.check_file('loop.live', {}, {'a': 1}, fails, ROOT))

    def test_m73_failure_reported(self):
        msg = parity.check_file('cycles.get', {'id': 1}, {'id': 1, 'headline': 'x', 'planner_session': 'p'},
                                returns({'id': 1, 'headline': 'x', 'planner_session': 'p'}), ROOT)
        self.assertIn('M73', msg)

    def test_long_diff_is_cut(self):
        msg = parity.check_file('loop.live', {}, {'rows': list(range(100))},
                                returns({'rows': list(range(100, 200))}), ROOT)
        self.assertIn('more lines', msg)
        self.assertLess(msg.count('\n'), parity.DIFF_LINES + 3)


class TestCoverage(unittest.TestCase):
    def test_substantive(self):
        for v in (None, False, 0, '', [], {}, {'events': [], 'exists': False}, [[], {}]):
            with self.subTest(value=v):
                self.assertFalse(parity.substantive(v))
        for v in (1, 'x', [0, 1], {'rows': [{'id': 1}]}, True):
            with self.subTest(value=v):
                self.assertTrue(parity.substantive(v))

    def test_golden_files_cover_every_read_tool(self):
        self.assertEqual(parity.coverage_gaps(parity.load_golden()), [])

    def test_gap_when_only_empty_content(self):
        golden = {k: v for k, v in parity.load_golden().items() if not k[1].startswith('sessions.log')}
        golden[('fresh', 'sessions.log-missing')] = {'events': [], 'exists': False}
        self.assertEqual(parity.coverage_gaps(golden), ['sessions.log'])


class TestRunning(unittest.TestCase):
    def test_tenkm_checkout(self):
        self.assertEqual(parity.tenkm_checkout({'TENKM': '/x/10km'}), '/x/10km')
        self.assertEqual(parity.tenkm_checkout({}),
                         os.path.join(os.path.dirname(parity.REPO), '10km'))

    def test_server_env(self):
        env = parity.server_env(ROOT, {'PATH': '/bin', 'LOOP_ROOT': '/live', 'LOOP_SESSION': 's',
                                       'MSM_DB': 'db', 'TENKM_CONTAINER': '1', 'USAGE_LOG': 'u',
                                       'PYTHONPATH': '/live/central/loop', 'SESSION': 's',
                                       'TZ': 'UTC', 'TENKM': '/x'})
        self.assertEqual(env, {'PATH': '/bin', 'LOOP_ROOT': ROOT, 'TZ': parity.generate.FROZEN_TZ,
                               'TENKM': '/x'})

    def test_no_tenkm_exits_2(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {'TENKM': os.path.join(HERE, 'no-such-10km')}):
            code = parity.main(say=lambda *a, **kw: print(*a, file=out))
        self.assertEqual(code, 2)
        self.assertIn('TENKM', out.getvalue())


class TestStatus(unittest.TestCase):
    """status.get (M114): golden_status/<fixture>.json equals the real answer but for the clock,
    the 10km and fields 10km adds; golden_status/rich.json has no key the real answer lacks."""

    def load(self, name):
        import json
        with open(os.path.join(parity.GOLDEN_STATUS, name + '.json')) as f:
            return json.load(f)

    def test_basic_matches_after_normalise(self):
        want = self.load('basic')
        got = dict(want, generated_at='2026-12-01T10:00:00Z', version={'tenkm': '0.2.3', 'commit': 'ffff'})
        got['sessions'] = {'active': [dict(s, running_secs=1) for s in want['sessions']['active']], 'inactive': []}
        got['escalations'] = [dict(e, open_secs=2) for e in want['escalations']]
        self.assertEqual(parity.check_status('basic', returns(got)), ([], []))
        got['other_issues'] = []
        problems, _ = parity.check_status('basic', returns(got))
        self.assertEqual(len(problems), 1)
        self.assertIn('differs from golden_status/basic.json', problems[0])

    def test_added_fields_are_notes(self):
        got = self.load('basic')
        got['loop'] = dict(got['loop'], new_field=1)
        got['sessions']['active'][0]['tty'] = 'pts/1'
        problems, notes = parity.check_status('basic', returns(got))     # equal but for the new fields
        self.assertEqual(problems, [])
        self.assertEqual(notes, ['the real answer has status.loop.new_field, which golden_status/rich.json lacks',
                                 'the real answer has status.sessions.active[].tty, which golden_status/rich.json lacks'])

    def test_rich_keys_the_real_answer_lacks_fail(self):
        got = self.load('basic')
        self.assertEqual(parity.check_status('fresh', returns(got)), ([], []))      # no fresh.json: keys only
        got['sessions']['active'][0].pop('pid')
        del got['dispatcher']['overdue']
        problems, notes = parity.check_status('fresh', returns(got))
        self.assertEqual(notes, [])
        self.assertEqual(problems, ['golden_status/rich.json has status.dispatcher.overdue, which the real answer lacks',
                                    'golden_status/rich.json has status.sessions.active[].pid, which the real answer lacks'])

    def test_version_equals_server_info(self):
        got = self.load('basic')
        self.assertEqual(parity.check_status('fresh', returns(got), '0.2.0'), ([], []))
        problems, _ = parity.check_status('fresh', returns(got), '0.1.9')
        self.assertEqual(len(problems), 1)
        self.assertIn("serverInfo.version is '0.1.9'", problems[0])

    def test_keys_skip_empty_lists_and_nulls(self):
        self.assertEqual(parity.status_keys({'a': [{'x': 1}], 'b': {'y': 1}}, {'a': [], 'b': None}), ([], []))


if __name__ == '__main__':
    unittest.main()
