"""Run the unit tests in parallel processes (standard library only).

    python3 tests/run.py [-j N] [-v] [pattern ...]

Discovers tests/test_*.py, as `python3 -m unittest discover -s tests` does, and hands the tests
out one at a time to N worker processes (default: the number of CPUs, at least 2). Most tests
spend their time waiting for fake MCP servers to start and answer, so they overlap well. Each
test runs in a worker on its own, as it would in a serial run: every test builds its loops in a
temporary directory of its own and its server on a free port, and changes to os.environ stay in
the worker. A pattern (a substring of a test id such as `TestServer` or
`test_mtv.TestLoops.test_restart_with_backoff`) runs only the tests whose id contains it. `-j 1`
runs them serially in this process. Exit status 0 when all pass, else 1.
"""

import argparse
import multiprocessing
import os
import sys
import time
import traceback
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def flatten(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from flatten(t)
        else:
            yield t


def discover():
    return list(flatten(unittest.defaultTestLoader.discover(HERE, top_level_dir=HERE)))


def init():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)


def run_one(test_id):
    """Run one test by id; (id, outcome, details, seconds). Outcomes: ok, FAIL, ERROR, skip,
    expected failure, unexpected success."""
    start = time.monotonic()
    result = unittest.TestResult()
    try:
        unittest.defaultTestLoader.loadTestsFromName(test_id).run(result)
    except Exception:                       # a failure to load or run the test at all
        return test_id, 'ERROR', traceback.format_exc(), time.monotonic() - start
    took = time.monotonic() - start
    if result.errors:
        return test_id, 'ERROR', '\n'.join(tb for _, tb in result.errors), took
    if result.failures:
        return test_id, 'FAIL', '\n'.join(tb for _, tb in result.failures), took
    if result.unexpectedSuccesses:
        return test_id, 'unexpected success', '', took
    if result.skipped:
        return test_id, 'skip', '; '.join(r for _, r in result.skipped), took
    if result.expectedFailures:
        return test_id, 'expected failure', '', took
    return test_id, 'ok', '', took


def main(argv=None):
    p = argparse.ArgumentParser(description='Run the unit tests in parallel processes.')
    p.add_argument('-j', '--jobs', type=int, default=max(2, os.cpu_count() or 1),
                   help='worker processes (default: the number of CPUs, at least 2)')
    p.add_argument('-v', '--verbose', action='store_true', help='a line per test, with its time')
    p.add_argument('patterns', nargs='*', help='run only tests whose id contains one of these')
    a = p.parse_args(argv)

    init()
    tests = discover()
    ids = [t.id() for t in tests]
    if a.patterns:
        ids = [i for i in ids if any(pat in i for pat in a.patterns)]
    if not ids:
        print('no tests found', file=sys.stderr)
        return 1

    start = time.monotonic()
    results = []
    jobs = max(1, min(a.jobs, len(ids)))
    if jobs == 1:
        outcomes = map(run_one, ids)
        pool = None
    else:
        # spawn: workers start clean on every platform (no forked threads or state).
        pool = multiprocessing.get_context('spawn').Pool(jobs, initializer=init)
        outcomes = pool.imap_unordered(run_one, ids)
    try:
        for test_id, outcome, details, took in outcomes:
            results.append((test_id, outcome, details, took))
            if a.verbose:
                print(f'{test_id} ... {outcome} ({took:.2f}s)', flush=True)
            elif outcome in ('FAIL', 'ERROR', 'unexpected success'):
                print(f'{test_id} ... {outcome}', flush=True)
    finally:
        if pool is not None:
            pool.close()
            pool.join()
    wall = time.monotonic() - start

    bad = [r for r in results if r[1] in ('FAIL', 'ERROR', 'unexpected success')]
    for test_id, outcome, details, _ in bad:
        print('=' * 70)
        print(f'{outcome}: {test_id}')
        print('-' * 70)
        print(details)
    slowest = sorted(results, key=lambda r: -r[3])[:5]
    print('-' * 70)
    print(f'Ran {len(results)} tests in {wall:.1f}s with {jobs} '
          f'process(es); slowest: ' + ', '.join(f'{r[0].split(".", 1)[1]} {r[3]:.1f}s' for r in slowest))
    counts = {}
    for r in results:
        counts[r[1]] = counts.get(r[1], 0) + 1
    print(('FAILED' if bad else 'OK') + ' (' + ', '.join(f'{k}={v}' for k, v in sorted(counts.items())) + ')')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
