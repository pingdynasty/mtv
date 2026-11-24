"""Tests for mtv.client against tests/fake_mcp_server.py.

    python3 -m unittest tests.test_client
"""
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from mtv import __version__, client  # noqa: E402
from mtv.client import (Backoff, CallTimeout, Client, ClientError, MissingToolsError,  # noqa: E402
                        OldTenkmError, ProtocolError, Reconnector, ServerDied, ToolError,
                        VersionMismatchError)

FAKE = os.path.join(HERE, 'fake_mcp_server.py')
NEEDED = ('loop.live', 'loop.changes')


def fake(*args):
    return [sys.executable, FAKE, *args]


def clean_env():
    env = {k: v for k, v in os.environ.items()
           if k not in ('LOOP_ROOT', 'MSM_DB', 'LOOP_SESSION', 'USAGE_LOG', 'MSM_LOG')}
    return env


class FakeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='mtv-client-')
        self.record = os.path.join(self.tmp, 'requests.jsonl')
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def client(self, *args, required=NEEDED, timeout=10, start=True, **kw):
        c = Client(fake('--record', self.record, *args), required_tools=required, timeout=timeout,
                   env=clean_env(), name='alpha', **kw)
        self.clients.append(c)
        return c.start() if start else c

    def requests(self):
        with open(self.record) as f:
            return [json.loads(line) for line in f if line.strip()]


class TestArgv(unittest.TestCase):
    def test_local(self):
        argv = client.server_argv('/loops/alpha')
        self.assertEqual(argv, ['/loops/alpha/central/loop/bin/10km', 'mcp'])

    def test_local_expands_home(self):
        argv = client.server_argv('~/loops/alpha', read_only=True)
        self.assertEqual(argv, [os.path.join(os.path.expanduser('~'), 'loops', 'alpha', 'central',
                                             'loop', 'bin', '10km'), 'mcp', '--read-only'])

    def test_exec_prefix(self):
        argv = client.server_argv('/home/monkey/loop', ['docker', 'exec', '-i', 'beta'], read_only=True)
        self.assertEqual(argv, ['docker', 'exec', '-i', 'beta',
                                '/home/monkey/loop/central/loop/bin/10km', 'mcp', '--read-only'])


class TestDiscovery(FakeTest):
    def test_discover_first_then_tools(self):
        c = self.client()
        self.assertEqual([r['method'] for r in self.requests()], ['server/discover', 'tools/list'])
        self.assertEqual(c.server_info, {'name': 'fake-10km', 'version': '0.0-test'})
        self.assertEqual(c.instructions, 'fake loop alpha')
        self.assertEqual(c.capabilities, {'tools': {}})
        self.assertEqual(list(c.tools)[:2], ['loop.live', 'loop.changes'])
        self.assertTrue(c.alive)

    def test_meta_on_every_request(self):
        c = self.client()
        c.call('loop.live')
        c.call('echo', {'x': 1})
        with self.assertRaises(ToolError):
            c.call('fail')
        reqs = self.requests()
        self.assertEqual(len(reqs), 5)
        for r in reqs:
            self.assertEqual(r['jsonrpc'], '2.0')
            self.assertIsInstance(r['id'], int)
            meta = r['params']['_meta']
            self.assertEqual(meta['io.modelcontextprotocol/protocolVersion'], '2026-07-28')
            self.assertEqual(meta['io.modelcontextprotocol/clientCapabilities'], {})
            self.assertEqual(meta['io.modelcontextprotocol/clientInfo'],
                             {'name': 'mtv', 'version': __version__})
        self.assertEqual(len({r['id'] for r in reqs}), 5)

    def test_missing_tool(self):
        with self.assertRaises(MissingToolsError) as cm:
            self.client('--drop', 'loop.changes')
        self.assertEqual(cm.exception.missing, ['loop.changes'])
        self.assertIn('loop.changes', str(cm.exception))
        self.assertFalse(self.clients[-1].alive)

    def test_old_10km(self):
        with self.assertRaises(OldTenkmError) as cm:
            self.client('--mode', 'old')
        self.assertIn('needs a 10km update', str(cm.exception))
        self.assertEqual(cm.exception.code, 1)
        self.assertIsInstance(self.clients[-1].dead, OldTenkmError)

    def test_mismatch_error(self):
        with self.assertRaises(VersionMismatchError) as cm:
            self.client('--mode', 'mismatch', '--supported', '2099-01-01')
        e = cm.exception
        self.assertEqual(e.supported, ['2099-01-01'])
        self.assertEqual(e.requested, '2026-07-28')
        self.assertIn('2099-01-01', str(e))
        self.assertIn('2026-07-28', str(e))

    def test_mismatch_from_discover(self):
        with self.assertRaises(VersionMismatchError) as cm:
            self.client('--supported', '2099-01-01,2099-06-01')
        self.assertEqual(cm.exception.supported, ['2099-01-01', '2099-06-01'])
        self.assertIn('2099-06-01', str(cm.exception))

    def test_mismatch_when_mtv_asks_for_another(self):
        with self.assertRaises(VersionMismatchError) as cm:
            self.client(protocol_version='2025-11-25')
        self.assertEqual(cm.exception.supported, ['2026-07-28'])
        self.assertEqual(cm.exception.requested, '2025-11-25')

    def test_cannot_start(self):
        c = Client([os.path.join(self.tmp, 'no-such-10km'), 'mcp'])
        with self.assertRaises(ServerDied):
            c.start()
        self.assertFalse(c.alive)


class TestCalls(FakeTest):
    def test_structured_content(self):
        c = self.client()
        self.assertEqual(c.call('echo', {'a': [1, 2]}), {'arguments': {'a': [1, 2]}})
        self.assertEqual(c.call('loop.changes'), {'token': 't1', 'changed': True})
        self.assertEqual(c.call('loop.changes', {'since': 't1'}), {'token': 't1', 'changed': False})
        call = [r for r in self.requests() if r['method'] == 'tools/call'][0]
        self.assertEqual(call['params']['name'], 'echo')
        self.assertEqual(call['params']['arguments'], {'a': [1, 2]})

    def test_is_error(self):
        c = self.client()
        with self.assertRaises(ToolError) as cm:
            c.call('fail')
        self.assertEqual(str(cm.exception), "Can't read loop.db: no such file")
        self.assertEqual(cm.exception.tool, 'fail')
        self.assertNotIsInstance(cm.exception, ClientError)
        self.assertTrue(c.alive)

    def test_protocol_error(self):
        c = self.client()
        with self.assertRaises(ProtocolError) as cm:
            c.call('no.such.tool')
        self.assertEqual(cm.exception.code, -32602)
        self.assertIn('Unknown tool', str(cm.exception))
        self.assertTrue(c.alive)
        with self.assertRaises(ProtocolError) as cm:
            c.request('resources/list')
        self.assertEqual(cm.exception.code, -32601)

    def test_slow_call_does_not_block(self):
        c = self.client()
        out = {}
        t = threading.Thread(target=lambda: out.setdefault('slow', c.call('slow', {'secs': 1.5})))
        t.start()
        time.sleep(0.2)
        t0 = time.monotonic()
        self.assertEqual(c.call('loop.live')['id'], 'alpha')
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertNotIn('slow', out)
        t.join(10)
        self.assertEqual(out['slow'], {'slept': 1.5})

    def test_timeout(self):
        c = self.client()
        t0 = time.monotonic()
        with self.assertRaises(CallTimeout):
            c.call('slow', {'secs': 3}, timeout=0.3)
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertTrue(c.alive)
        self.assertEqual(c.call('loop.live')['id'], 'alpha')
        cancels = [r for r in self.requests() if r.get('method') == 'notifications/cancelled']
        self.assertEqual(len(cancels), 1)
        self.assertNotIn('id', cancels[0])
        slow = [r for r in self.requests() if r.get('params', {}).get('name') == 'slow'][0]
        self.assertEqual(cancels[0]['params']['requestId'], slow['id'])

    def test_crash_mid_call(self):
        c = self.client()
        results = {}

        def slow():
            try:
                c.call('slow', {'secs': 5})
            except ClientError as e:
                results['slow'] = e

        t = threading.Thread(target=slow)
        t.start()
        time.sleep(0.2)
        with self.assertRaises(ServerDied) as cm:
            c.call('crash', {'code': 3})
        self.assertEqual(cm.exception.code, 3)
        self.assertNotIsInstance(cm.exception, OldTenkmError)
        t.join(10)
        self.assertIsInstance(results['slow'], ServerDied)   # pending calls fail too
        self.assertFalse(c.alive)
        self.assertIsInstance(c.dead, ServerDied)
        t0 = time.monotonic()
        with self.assertRaises(ServerDied):
            c.call('loop.live')                               # dead: fails at once
        self.assertLess(time.monotonic() - t0, 0.5)

    def test_garbage_on_stdout(self):
        c = self.client('--mode', 'garbage', start=False)
        with self.assertRaises(ProtocolError) as cm, self.assertLogs('mtv.client', logging.WARNING):
            c.start()
        self.assertIn('not JSON-RPC', str(cm.exception))
        self.assertIsInstance(c.dead, ProtocolError)

    def test_stderr_goes_to_log_unparsed(self):
        with self.assertLogs('mtv.client', logging.INFO) as logs:
            c = self.client('--stderr', '{"jsonrpc": "2.0", "id": 1, "result": {}}')
            c.call('loop.live')
            deadline = time.monotonic() + 5
            while not any('jsonrpc' in m for m in logs.output) and time.monotonic() < deadline:
                time.sleep(0.05)
        self.assertTrue(any('alpha: {"jsonrpc"' in m for m in logs.output), logs.output)
        self.assertTrue(c.alive)

    def test_close(self):
        c = self.client()
        c.close()
        self.assertFalse(c.alive)
        self.assertIsNotNone(c.proc.returncode)
        with self.assertRaises(ServerDied):
            c.call('loop.live')

    def test_context_manager(self):
        with Client(fake(), required_tools=NEEDED, env=clean_env()) as c:
            self.assertTrue(c.alive)
        self.assertFalse(c.alive)


class TestBackoff(unittest.TestCase):
    def test_delays(self):
        b = Backoff()
        self.assertEqual([b.failed() for _ in range(9)], [1, 2, 4, 8, 16, 32, 60, 60, 60])
        b.reset()
        self.assertEqual(b.failed(), 1)


class FakeClient:
    def __init__(self):
        self.dead = None
        self.closed = False

    @property
    def alive(self):
        return self.dead is None

    def close(self):
        self.closed = True


class TestReconnector(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.attempts = 0
        self.fail = []      # errors to raise on the next attempts
        self.made = []

    def connect(self):
        self.attempts += 1
        if self.fail:
            raise self.fail.pop(0)
        c = FakeClient()
        self.made.append(c)
        return c

    def reconnector(self):
        return Reconnector(self.connect, clock=lambda: self.now)

    def test_keeps_live_client(self):
        r = self.reconnector()
        c = r.get()
        self.assertIs(r.get(), c)
        self.assertEqual(self.attempts, 1)

    def test_failures_back_off(self):
        r = self.reconnector()
        self.fail = [ServerDied('down')] * 3
        waits = []
        for _ in range(3):
            with self.assertRaises(ServerDied):
                r.get()
            waits.append(r.retry_in())
            with self.assertRaises(ServerDied):  # while waiting: the reason, no attempt
                r.get()
            self.now += waits[-1]
        self.assertEqual(waits, [1, 2, 4])
        self.assertEqual(self.attempts, 3)
        self.assertIsInstance(r.get(), FakeClient)
        self.assertEqual(self.attempts, 4)

    def test_restart_after_death(self):
        r = self.reconnector()
        first = r.get()
        first.dead = ServerDied('crashed')
        with self.assertRaises(ServerDied) as cm:
            r.get()
        self.assertEqual(str(cm.exception), 'crashed')
        self.now += r.retry_in()
        second = r.get()
        self.assertIsNot(second, first)

    def test_long_life_resets_backoff(self):
        r = self.reconnector()
        self.fail = [ServerDied('down')] * 3
        for _ in range(3):
            with self.assertRaises(ServerDied):
                r.get()
            self.now += r.retry_in()
        c = r.get()
        self.now += 120
        c.dead = ServerDied('crashed')
        with self.assertRaises(ServerDied):
            r.get()
        self.assertEqual(r.retry_in(), 1)

    def test_short_life_keeps_backing_off(self):
        r = self.reconnector()
        self.fail = [ServerDied('down')]
        with self.assertRaises(ServerDied):
            r.get()
        self.now += r.retry_in()
        c = r.get()
        c.dead = ServerDied('crashed')
        with self.assertRaises(ServerDied):
            r.get()
        self.assertEqual(r.retry_in(), 2)

    def test_close(self):
        r = self.reconnector()
        c = r.get()
        r.close()
        self.assertTrue(c.closed)


if __name__ == '__main__':
    unittest.main()
