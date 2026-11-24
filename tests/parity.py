"""Parity gate: a real `10km mcp`, driven by mtv's client, against mtv 0.1's golden files
(spec §5 step 4, §6 parity; 10km's docs/requirements-mcp.md M41, M46, M73, M85).

    python3 tests/parity.py            (make parity)

For every fixture loop of tests/fixtures.py, builds the loop in a temporary directory, starts
`<tenkm>/bin/10km mcp` on it through mtv/client.py (`Client` with an explicit argv) and makes
one call per golden file in tests/golden/<fixture>/, with the parameters that file records
(tests/golden/generate.py's docstring). The server's structuredContent is turned back into
mtv 0.1's value (to_mtv01) and normalised with generate.normalise(), then compared as parsed
JSON with the golden file.

- The 10km: `$TENKM` if set, else the sibling checkout `../10km` of this repo. Without a 10km
  that has `mcp`, exits 2 saying so.
- The server runs with LOOP_ROOT=<fixture root> and TZ=generate.FROZEN_TZ, and without the
  caller's loop variables (LOOP_*, MSM_*, TENKM_*, USAGE_LOG, PYTHONPATH, SESSION).
- A real server can't freeze time, so metrics.buckets by=hour passes from=0: the golden file
  holds all data, which a live server's 7-day default (M53) would not.
- A golden file holding null (0.1's "not found") must be a tool error (M46).
- Coverage (LEARNINGS: golden files are only as good as the fixtures): every read tool with
  an mtv 0.1 source must have a golden file with non-empty content on some fixture.

Exit status: 0 when every file matches and coverage holds; 1 on any difference; 2 when there
is no 10km with `mcp` to run. Standard library only; needs no mtv/data.py.
"""
import difflib
import json
import os
import re
import shutil
import sys
import tempfile

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS)
GOLDEN = os.path.join(TESTS, 'golden')
for _p in (os.path.join(TESTS, 'golden'), TESTS, REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import generate  # noqa: E402  (tests/golden/generate.py: normalise, FROZEN_TZ; data.py only inside functions)

# Read tools with an mtv 0.1 source (generate.py's docstring; spec §2 Tools).
READ_TOOLS = ('loop.live', 'loop.schema', 'cycles.list', 'cycles.get', 'tasks.get', 'issues.list',
              'issues.get', 'audits.list', 'audits.get', 'sessions.get', 'sessions.log',
              'sessions.timeline', 'metrics.buckets', 'docs.get', 'repos.status')
# The argument a golden file's name carries, per tool (`<tool>-<arg>.json`).
ARG_KEYS = {'cycles.get': 'id', 'tasks.get': 'id', 'issues.get': 'id', 'audits.get': 'id',
            'sessions.get': 'name', 'sessions.log': 'name', 'metrics.buckets': 'by',
            'docs.get': 'name'}
INT_IDS = ('cycles.get', 'audits.get')
# The parameters generate.py's calls stand for (its docstring).
RECORDED = {'cycles.list': {'offset': 0, 'limit': 20}, 'issues.list': {'offset': 0, 'limit': 20},
            'audits.list': {'limit': 20}, 'sessions.log': {'tail_bytes': 65536}}
# Caller variables kept out of the server's environment.
LEAKY = re.compile(r'^(LOOP_|MSM_|TENKM_)|^(SESSION|USAGE_LOG|PYTHONPATH)$')
DIFF_LINES = 40


class NoTenkm(Exception):
    """There is no 10km with `mcp` to run (exit 2)."""


# --- the transform: 10km's structuredContent back to mtv 0.1's value ------------------

def golden_call(stem):
    """(tool, arguments) for a golden file's stem: the call generate.py recorded, as made on a
    live server (metrics.buckets by=hour with from=0)."""
    for tool in sorted(READ_TOOLS, key=len, reverse=True):
        if stem == tool:
            return tool, dict(RECORDED.get(tool, {}))
        if stem.startswith(tool + '-') and tool in ARG_KEYS:
            arg = stem[len(tool) + 1:]
            if tool in INT_IDS:
                arg = int(arg)
            args = dict(RECORDED.get(tool, {}), **{ARG_KEYS[tool]: arg})
            if tool == 'metrics.buckets' and arg == 'hour':
                args['from'] = 0
            return tool, args
    raise ValueError(f'no read tool for golden file {stem}.json')


def mtv01_imported(cycle):
    """M73's rule as mtv 0.1's page has it (mtv/static/index.html, cycle view):
    /^Imported from project history/i.test(headline || '') && !planner_session."""
    return (re.match(r'(?ia)Imported from project history', cycle.get('headline') or '') is not None
            and not cycle.get('planner_session'))


def _drop_imported(tool, cycle):
    """Check M73's `imported` on one cycle against 0.1's page rule, then remove it."""
    if not isinstance(cycle, dict):
        raise AssertionError(f'{tool}: a cycle is not an object: {cycle!r:.60}')
    cycle = dict(cycle)
    if 'imported' not in cycle:
        raise AssertionError(f'{tool}: cycle {cycle.get("id")} has no imported field (M73)')
    flag = cycle.pop('imported')
    if flag is not mtv01_imported(cycle):
        raise AssertionError(f'{tool}: cycle {cycle.get("id")} imported={flag!r}, mtv 0.1\'s page '
                             f'says {mtv01_imported(cycle)!r} (M73)')
    return cycle


def to_mtv01(tool, out):
    """A read tool's structuredContent back to mtv 0.1's value, as 10km's
    tests/test_loopdata.py to_mtv01() does, plus M85:

    - M41's wrappers, for tools whose 0.1 value isn't an object, are unwrapped;
    - M73's `imported` on cycles.list rows and cycles.get is checked against 0.1's page rule
      (AssertionError if wrong or missing) and removed;
    - M85's `kind` and `commits` on sessions.get (operator sessions) are removed when present.
    """
    try:
        if tool == 'cycles.list':
            return dict(out, rows=[_drop_imported(tool, r) for r in out['rows']])
        if tool == 'cycles.get':
            return _drop_imported(tool, out)
        if tool == 'sessions.get':
            return {k: v for k, v in out.items() if k not in ('kind', 'commits')}
        if tool == 'loop.schema':
            return [out['user_version'], out['supported'], out['missing']]
        if tool == 'audits.list':
            return out['rows']
        if tool == 'docs.get':
            return out['text']
        if tool == 'repos.status':
            return out['repos']
    except (KeyError, TypeError) as e:
        raise AssertionError(f'{tool}: not the shape of M41: missing {e}') from None
    return out


def substantive(value):
    """Whether a value has content: not null, false, 0, '' or an empty list or object, nor a
    list or object of only such values (`{"events": [], "exists": false}` is empty)."""
    if isinstance(value, dict):
        return any(substantive(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(substantive(v) for v in value)
    return bool(value)


def coverage_gaps(golden):
    """Read tools with an mtv 0.1 source that no golden file shows with content.
    `golden` maps (fixture, stem) to the parsed golden value."""
    covered = {golden_call(stem)[0] for (_, stem), v in golden.items() if substantive(v)}
    return [t for t in READ_TOOLS if t not in covered]


def short_diff(want, got):
    """The first DIFF_LINES lines of a unified diff of two values as golden-file JSON."""
    lines = list(difflib.unified_diff(generate.dumps(want).splitlines(),
                                      generate.dumps(got).splitlines(),
                                      'golden', '10km mcp', lineterm='', n=2))
    more = len(lines) - DIFF_LINES
    return '\n'.join(lines[:DIFF_LINES] + ([f'... ({more} more lines)'] if more > 0 else []))


# --- running it -----------------------------------------------------------------

def tenkm_checkout(environ=None):
    """The 10km checkout to run: $TENKM, else the sibling ../10km of this repo."""
    environ = os.environ if environ is None else environ
    return os.path.abspath(environ.get('TENKM') or os.path.join(os.path.dirname(REPO), '10km'))


def server_env(root, environ=None):
    environ = os.environ if environ is None else environ
    env = {k: v for k, v in environ.items() if not LEAKY.search(k)}
    env.update(LOOP_ROOT=root, TZ=generate.FROZEN_TZ)
    return env


def load_golden():
    """{(fixture, stem): parsed golden value} for every file in tests/golden/<fixture>/."""
    out = {}
    for kind in generate.FIXTURES:
        d = os.path.join(GOLDEN, kind)
        for f in sorted(os.listdir(d)):
            if f.endswith('.json'):
                with open(os.path.join(d, f), encoding='utf-8') as fh:
                    out[(kind, f[:-5])] = json.load(fh)
    return out


def check_fixture(kind, root, argv, golden, say):
    """Compare every golden file of one fixture with the server's output; the failure count."""
    from mtv import client
    failures = 0
    try:
        c = client.Client(argv, required_tools=READ_TOOLS, env=server_env(root),
                          name=f'10km mcp ({kind})').start()
    except client.OldTenkmError as e:
        raise NoTenkm(f'`{" ".join(argv)}` exited with status {e.code} before answering: '
                      'that 10km has no `mcp`') from None
    except client.ClientError as e:
        say(f'FAIL {kind}: the server did not start: {e}')
        return 1
    try:
        for (k, stem), want in sorted(golden.items()):
            if k != kind:
                continue
            tool, args = golden_call(stem)
            where = f'{kind}: {tool} {json.dumps(args, sort_keys=True)} ({kind}/{stem}.json)'
            try:
                problem = check_file(tool, args, want, c.call, root)
            except client.ClientError as e:
                problem = str(e)
            if problem:
                failures += 1
                say(f'FAIL {where}: {problem}')
                if not c.alive:
                    break
    finally:
        c.close()
    return failures


def check_file(tool, args, want, call, root):
    """One golden file: None when `call(tool, args)` gives what it holds, else what differs.
    `call` returns structuredContent or raises mtv.client.ToolError (isError); `root` is the
    fixture root, for normalise()."""
    from mtv.client import ToolError
    try:
        got = call(tool, args)
    except ToolError as e:
        if want is None:            # M46: 0.1's null (not found) is a tool error in 0.2
            return None
        return f'tool error: {e}'
    if want is None:
        return (f'mtv 0.1 gave null (not found); want a tool error (M46), got '
                f'{json.dumps(got)[:200]}')
    try:
        got = generate.normalise(tool, to_mtv01(tool, got), root)
    except AssertionError as e:
        return str(e)
    if got != want:
        return f'differs from the golden file\n{short_diff(want, got)}'
    return None


def main(say=print):
    from fixtures import make_loop
    golden = load_golden()
    gaps = coverage_gaps(golden)
    for t in gaps:
        say(f'FAIL coverage: no golden file has non-empty content for {t}')
    tenkm = tenkm_checkout()
    argv = [os.path.join(tenkm, 'bin', '10km'), 'mcp']
    if not os.path.isfile(argv[0]):
        say(f'make parity: no 10km at {tenkm} (from TENKM, else the sibling ../10km); set TENKM '
            'to a 10km checkout that has `10km mcp`', file=sys.stderr)
        return 2
    tmp = tempfile.mkdtemp(prefix='mtv-parity-')
    failures = len(gaps)
    try:
        for kind in generate.FIXTURES:
            root = make_loop(os.path.join(tmp, kind), kind)
            failures += check_fixture(kind, root, argv, golden, say)
    except NoTenkm as e:
        say(f'make parity: {e}; set TENKM to a 10km checkout that has `10km mcp`', file=sys.stderr)
        return 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    n = len(golden)
    if failures:
        say(f'parity: {failures} failure(s) in {n} golden files ({tenkm})')
        return 1
    say(f'parity: {n} golden files on {len(generate.FIXTURES)} fixture loops match `10km mcp` '
        f'({tenkm})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
