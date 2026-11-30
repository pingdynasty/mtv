"""Run the unit tests in parallel processes (standard library only).

    python3 tests/run.py [-j N] [--timeout SECS] [-v] [pattern ...]

Discovers tests/test_*.py, as `python3 -m unittest discover -s tests` does, and hands the tests
out one at a time to N worker processes (default: the number of CPUs, at least 2). Most tests
spend their time waiting for fake MCP servers to start and answer, so they overlap well. Each
test runs in a worker on its own, as it would in a serial run: every test builds its loops in a
temporary directory of its own and its server on a free port, and changes to os.environ stay in
the worker.

A test that runs longer than --timeout seconds (default 300) has its worker killed and counts
as an error, as does one whose worker dies under it (os._exit, a crash); a fresh worker takes
the next test. A module that fails to import is an error with its traceback. A pattern (a
substring of a test id such as `TestServer` or `test_mtv.TestLoops.test_restart_with_backoff`)
runs only the tests whose id contains it. -v prints a line per test with its time (and a skipped
test's reason); either way a summary ends the run. Exit status 0 when all pass, 1 when any
fails, 130 when interrupted (Ctrl-C).
"""

import argparse
import multiprocessing
import multiprocessing.connection
import os
import sys
import time
import traceback
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BAD = ('FAIL', 'ERROR', 'unexpected success')

# No test may read the operator's settings: a path that can't exist (test_mtv sets the same).
os.environ['MTV_CONFIG'] = os.path.join(os.devnull, 'config.json')


def flatten(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from flatten(t)
        else:
            yield t


def init(start_dir):
    if start_dir not in sys.path:
        sys.path.insert(0, start_dir)


def run_test(test):
    """Run one test (a TestCase); (id, outcome, details, seconds). Outcomes: ok, FAIL, ERROR,
    skip, expected failure, unexpected success."""
    test_id = test.id()
    start = time.monotonic()
    result = unittest.TestResult()
    try:
        test.run(result)
    except Exception:                       # a failure to run the test at all
        return test_id, 'ERROR', traceback.format_exc(), time.monotonic() - start
    took = time.monotonic() - start
    problems = [('ERROR', tb) for _, tb in result.errors] + [('FAIL', tb) for _, tb in result.failures]
    if problems:
        details = '\n'.join(f'{kind}:\n{tb}' if len(problems) > 1 else tb for kind, tb in problems)
        return test_id, 'ERROR' if result.errors else 'FAIL', details, took
    if result.unexpectedSuccesses:
        return test_id, 'unexpected success', '', took
    if result.skipped:
        return test_id, 'skip', '; '.join(r for _, r in result.skipped), took
    if result.expectedFailures:
        return test_id, 'expected failure', '', took
    return test_id, 'ok', '', took


def run_by_id(test_id):
    try:
        tests = list(flatten(unittest.defaultTestLoader.loadTestsFromName(test_id)))
    except Exception:
        return test_id, 'ERROR', traceback.format_exc(), 0.0
    if len(tests) != 1:
        return test_id, 'ERROR', f'{test_id} names {len(tests)} tests, not one', 0.0
    return run_test(tests[0])


def worker(conn, start_dir):
    """A worker process: runs the test ids it is sent, one at a time, until it is sent None."""
    init(start_dir)
    try:
        while True:
            test_id = conn.recv()
            if test_id is None:
                return
            conn.send(run_by_id(test_id))
    except (EOFError, KeyboardInterrupt):    # the parent went away, or Ctrl-C: the parent reports it
        return


class Worker:
    def __init__(self, ctx, start_dir):
        self.conn, child = ctx.Pipe()
        self.proc = ctx.Process(target=worker, args=(child, start_dir), daemon=True)
        self.proc.start()
        child.close()
        self.test_id = None
        self.started = None

    def give(self, test_id):
        self.test_id, self.started = test_id, time.monotonic()
        self.conn.send(test_id)

    def kill(self):
        if self.proc.is_alive():
            self.proc.kill()
        self.proc.join(5)
        self.conn.close()


def run_parallel(ids, jobs, timeout, start_dir, report):
    """Run ids on `jobs` worker processes; report(result) for each. A worker that dies or
    overruns `timeout` is replaced, its test reported as an error."""
    ctx = multiprocessing.get_context('spawn')   # workers start clean on every platform
    queue = list(reversed(ids))
    workers = []
    try:
        workers = [Worker(ctx, start_dir) for _ in range(jobs)]
        for w in workers:
            if queue:
                w.give(queue.pop())
        while any(w.test_id is not None for w in workers):
            busy = [w for w in workers if w.test_id is not None]
            now = time.monotonic()
            wait_for = max(0.0, min(w.started + timeout for w in busy) - now)
            ready = multiprocessing.connection.wait(
                [w.conn for w in busy] + [w.proc.sentinel for w in busy], min(wait_for, 1.0))
            now = time.monotonic()
            for i, w in enumerate(workers):
                if w.test_id is None:
                    continue
                result, replace = None, False
                if w.conn in ready or w.proc.sentinel in ready:
                    try:
                        if w.conn.poll():
                            result = w.conn.recv()
                    except (EOFError, OSError):
                        pass
                    if result is None and not w.proc.is_alive():
                        w.proc.join()
                        result, replace = (w.test_id, 'ERROR', f'the worker process died running it '
                                           f'(exit status {w.proc.exitcode})', now - w.started), True
                if result is None and now - w.started > timeout:
                    result, replace = (w.test_id, 'ERROR', f'timed out after {timeout:g}s (--timeout); '
                                       f'its worker was killed', now - w.started), True
                if result is None:
                    continue
                if replace:
                    w.kill()
                    w = workers[i] = Worker(ctx, start_dir)
                w.test_id = None
                report(result)
                if queue:
                    w.give(queue.pop())
        for w in workers:
            try:
                w.conn.send(None)
            except OSError:
                pass
        for w in workers:
            w.proc.join(5)
    finally:
        for w in workers:                    # after an interrupt or error: stop them all now
            w.kill()


def main(argv=None):
    p = argparse.ArgumentParser(description='Run the unit tests in parallel processes.')
    p.add_argument('-j', '--jobs', type=int, default=max(2, os.cpu_count() or 1),
                   help='worker processes (default: the number of CPUs, at least 2)')
    p.add_argument('--timeout', type=float, default=300.0,
                   help='seconds a test may run before its worker is killed (default 300)')
    p.add_argument('--start-dir', default=HERE, help=argparse.SUPPRESS)   # for testing the runner
    p.add_argument('-v', '--verbose', action='store_true',
                   help='a line per test, with its time and any skip reason')
    p.add_argument('patterns', nargs='*', help='run only tests whose id contains one of these')
    a = p.parse_args(argv)
    start_dir = os.path.abspath(a.start_dir)

    init(start_dir)
    loader = unittest.TestLoader()
    tests = list(flatten(loader.discover(start_dir, top_level_dir=start_dir)))
    if a.patterns:
        tests = [t for t in tests if any(pat in t.id() for pat in a.patterns)]
    # Modules that failed to import: run their stand-in tests here, which raise the real error
    # with its traceback (a worker reloading them by name would only find no such attribute).
    failed = [t for t in tests if type(t).__name__ == '_FailedTest']
    ids = [t.id() for t in tests if type(t).__name__ != '_FailedTest']
    if not tests:
        print('no tests found', file=sys.stderr)
        return 1

    results = []

    def report(r):
        results.append(r)
        test_id, outcome, details, took = r
        if a.verbose:
            why = f': {details}' if outcome == 'skip' and details else ''
            print(f'{test_id} ... {outcome} ({took:.2f}s){why}', flush=True)
        elif outcome in BAD:
            print(f'{test_id} ... {outcome}', flush=True)

    start = time.monotonic()
    jobs = max(1, min(a.jobs, len(ids))) if ids else 0
    try:
        for t in failed:
            report(run_test(t))
        if ids:
            run_parallel(ids, jobs, a.timeout, start_dir, report)
    except KeyboardInterrupt:
        done = {r[0] for r in results}
        print(f'\ninterrupted: {len(done)} of {len(ids) + len(failed)} tests run', file=sys.stderr)
        return 130
    wall = time.monotonic() - start

    bad = [r for r in results if r[1] in BAD]
    for test_id, outcome, details, _ in bad:
        print('=' * 70)
        print(f'{outcome}: {test_id}')
        print('-' * 70)
        print(details)
    slowest = sorted(results, key=lambda r: -r[3])[:5]
    print('-' * 70)
    print(f'Ran {len(results)} tests in {wall:.1f}s with {jobs} worker process(es); slowest: '
          + ', '.join(f'{r[0].split(".", 1)[-1]} {r[3]:.1f}s' for r in slowest))
    counts = {}
    for r in results:
        counts[r[1]] = counts.get(r[1], 0) + 1
    print(('FAILED' if bad else 'OK') + ' (' + ', '.join(f'{k}={v}' for k, v in sorted(counts.items())) + ')')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
