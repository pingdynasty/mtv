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
  that has `mcp`, exits 2 saying so. The fixture loops are schema 5 (fixtures.to_v5: schedules,
  R414, on top of to_v4's numbered issues, R409), so it must be a 10km after 0.4; 0.4 refuses them.
- Loop health (M118-M121) has no mtv 0.1 source either: loop.live's `launch_backoff` (M118) must be a
  list of {role, strikes, held_until, limit} and is removed before the comparison; gates.failures'
  files (M120: the default call, and `-<cycle>` for one cycle) were made from the real server's answer
  on the fixtures' gate runs (fixtures.GATE_RUNS) and are compared the same way; host.stats (M121)
  follows the host, so its hand-made file is compared by shape only (host_shape: the same keys, each
  value of the same type, or null where the host doesn't report it).
- Schedules (M115) have no mtv 0.1 source: their golden files (schedules.list, schedules.get-<name>,
  tests/golden/<fixture>/) were made from the real server's answer on the fixtures, checked by
  hand, and are compared the same way; loop.live's `schedules` must list the same schedules.
- The server runs with LOOP_ROOT=<fixture root> and TZ=generate.FROZEN_TZ, and without the
  caller's loop variables (LOOP_*, MSM_*, TENKM_*, USAGE_LOG, PYTHONPATH, SESSION).
- A real server can't freeze time, so metrics.buckets by=hour passes from=0: the golden file
  holds all data, which a live server's 7-day default (M53) would not.
- A golden file holding null (0.1's "not found") must be a tool error (M46).
- Coverage (LEARNINGS: golden files are only as good as the fixtures): every read tool with
  an mtv 0.1 source must have a golden file with non-empty content on some fixture.

- status.get (10km 0.2, M114; no mtv 0.1 source), when the server lists it: on a fixture with
  tests/golden_status/<fixture>.json, its answer must equal that file but for what follows the
  clock and the 10km (generated_at, running_secs, open_secs, version: status_normalise); on
  every fixture, the hand-made tests/golden_status/rich.json, which the server tests and the
  smoke test show, must have no object key the real answer lacks (status_keys); keys only the
  real answer has are fields 10km added within a format: reported as notes, not failures, and
  ignored in the comparison with <fixture>.json (status_like). A 10km without status.get
  (0.1.0) skips both. Its version.tenkm must equal the fresh server's serverInfo.version, or mtv
  would mark every such loop's server stale.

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
GOLDEN_STATUS = os.path.join(TESTS, 'golden_status')
for _p in (os.path.join(TESTS, 'golden'), TESTS, REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import generate  # noqa: E402  (tests/golden/generate.py: normalise, FROZEN_TZ; data.py only inside functions)
from fixtures import MTV01_ISSUE_IDS  # noqa: E402

ISSUE_NUMBERS = {v: k for k, v in MTV01_ISSUE_IDS.items()}

# Read tools with an mtv 0.1 source (generate.py's docstring; spec §2 Tools).
READ_TOOLS = ('loop.live', 'loop.schema', 'cycles.list', 'cycles.get', 'tasks.get', 'issues.list',
              'issues.get', 'sessions.get', 'sessions.log',
              'sessions.timeline', 'metrics.buckets', 'docs.get', 'repos.status',
              'schedules.list', 'schedules.get',          # these two: no 0.1 source, hand-checked
              'gates.failures', 'host.stats')             # M120, M121: likewise (host.stats by shape)
# The argument a golden file's name carries, per tool (`<tool>-<arg>.json`).
ARG_KEYS = {'gates.failures': 'cycle', 'cycles.get': 'id', 'tasks.get': 'id', 'issues.get': 'id', 'schedules.get': 'name',
            'sessions.get': 'name', 'sessions.log': 'name', 'metrics.buckets': 'by',
            'docs.get': 'name'}
INT_IDS = ('cycles.get', 'gates.failures')
MISSING_ISSUE = 999999     # the number issues.get-missing.json stands for (M46: an unknown id)
# The parameters generate.py's calls stand for (its docstring).
RECORDED = {'cycles.list': {'offset': 0, 'limit': 20}, 'issues.list': {'offset': 0, 'limit': 20},
            'sessions.log': {'tail_bytes': 65536}}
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
            if tool == 'issues.get':      # M41, R409: 0.1's id to the issue's number
                arg = ISSUE_NUMBERS.get(arg, MISSING_ISSUE)
            args = dict(RECORDED.get(tool, {}), **{ARG_KEYS[tool]: arg})
            if tool == 'metrics.buckets' and arg == 'hour':
                args['from'] = 0
            return tool, args
    raise ValueError(f'no read tool for golden file {stem}.json')


def _issue_to_mtv01(r):
    """M41, R409: an issue's integer id back to the fixture's 0.1 id (fixtures.MTV01_ISSUE_IDS)."""
    if not isinstance(r, dict) or type(r.get('id')) is not int or r['id'] not in MTV01_ISSUE_IDS:
        raise AssertionError(f'issue id {(r or {}).get("id")!r} is not one of the fixtures\' numbers (M41, R409)')
    return dict(r, id=MTV01_ISSUE_IDS[r['id']])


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


def _session_to_mtv01(r):
    """A session row back to 0.1's (10km R96): started_at and ended_at were created_at and
    updated_at (an active session's updated_at was its created_at); closed, cost_usd and
    credits are new."""
    if r is None:
        return None
    r = dict(r)
    r['created_at'] = r.pop('started_at')
    ended = r.pop('ended_at')
    r['updated_at'] = ended if ended is not None else r['created_at']
    for k in ('kind', 'closed', 'cost_usd', 'credits'):
        r.pop(k, None)
    order = ('name', 'role', 'cycle', 'status', 'handle', 'working_directory', 'created_at', 'updated_at', 'alive')
    return {k: r[k] for k in order if k in r}


def to_mtv01(tool, out):
    """A read tool's structuredContent back to mtv 0.1's value, as 10km's
    tests/test_loopdata.py to_mtv01() does, plus M85:

    - M41's wrappers, for tools whose 0.1 value isn't an object, are unwrapped;
    - M41's loop.live `loop` without `empty_cycles` (10km no longer keeps it) is checked for its
      absence (AssertionError if present) and given 0.1's back as 0;
    - loop.live's `launch_backoff` (M118) is checked to be a list of {role, strikes, held_until, limit}
      (AssertionError if not) and removed;
    - loop.live has `schedules` (M115) where it had `audits` (and no `audits`, `last_audit` or
      counts' `audits` and `last_audit_at`, which the golden files no longer have either): checked
      to be a list of objects with names (AssertionError if not, or if audits are there) and removed;
    - M73's `imported` on cycles.list rows and cycles.get is checked against 0.1's page rule
      (AssertionError if wrong or missing) and removed;
    - M85's `kind` and `commits` on sessions.get (operator sessions) are removed when present;
    - 10km's session fields (R96: started_at, ended_at, kind, closed, cost_usd, credits) go back to
      0.1's, and loop.schema's version 3 is 0.1's 2 with
      closed sessions (R359), 4 with issues numbered (R409), 5 with schedules (R414);
    - issue ids, integers (M41, R409), go back to the fixtures' 0.1 ids (fixtures.MTV01_ISSUE_IDS;
      AssertionError for one that isn't an integer), and issues.get's argument the other way.
    """
    try:
        if tool == 'cycles.list':
            return dict(out, rows=[_drop_imported(tool, r) for r in out['rows']])
        if tool == 'cycles.get':
            return _drop_imported(tool, out)
        if tool == 'loop.live' and 'sessions' in out:
            if out.get('loop') and 'empty_cycles' in out['loop']:
                raise AssertionError('loop.live: loop has empty_cycles (M41)')
            if 'audits' in out or 'last_audit' in (out.get('loop') or {}) or \
                    {'audits', 'last_audit_at'} & set(out.get('counts') or {}):
                raise AssertionError('loop.live: audits are still there (M115: schedules replace them)')
            sch = out.get('schedules')
            if not isinstance(sch, list) or not all(isinstance(r, dict) and isinstance(r.get('name'), str) for r in sch):
                raise AssertionError(f'loop.live: schedules is not a list of schedules (M115): {sch!r:.80}')
            lb = out.get('launch_backoff')
            if not isinstance(lb, list) or not all(isinstance(r, dict) and set(r) == BACKOFF_KEYS for r in lb):
                raise AssertionError(f'loop.live: launch_backoff is not a list of roles\' strikes (M118): {lb!r:.80}')
            out = {k: v for k, v in out.items() if k not in ('schedules', 'launch_backoff')}
            loop = {**out['loop'], 'empty_cycles': 0} if out.get('loop') else out.get('loop')
            counts = {k: v for k, v in (out.get('counts') or {}).items() if k != 'sessions'}  # M43's new count
            return dict(out, loop=loop, counts=counts, sessions=[_session_to_mtv01(r) for r in out['sessions']],
                        escalations=[_issue_to_mtv01(r) for r in out['escalations']],
                        backlog=[_issue_to_mtv01(r) for r in out['backlog']])
        if tool == 'issues.list':
            return dict(out, rows=[_issue_to_mtv01(r) for r in out['rows']])
        if tool == 'issues.get':
            return _issue_to_mtv01(out)
        if tool == 'sessions.get':
            if 'session' in out:
                out = dict(out, session=_session_to_mtv01(out['session']))
            return {k: v for k, v in out.items()
                    if k not in ('kind', 'commits', 'exit_code', 'cancelled', 'cancelled_at', 'user', 'branches')}
        if tool == 'loop.schema':
            return [2 if out['user_version'] in (3, 4, 5) else out['user_version'], out['supported'], out['missing']]
        if tool == 'docs.get':
            return out['text']
        if tool == 'repos.status':
            return out['repos']
    except (KeyError, TypeError) as e:
        raise AssertionError(f'{tool}: not the shape of M41: missing {e}') from None
    return out


BACKOFF_KEYS = {'role', 'strikes', 'held_until', 'limit'}       # M118


HOST_OPTIONAL = ('cpu',)     # host.stats' cpu ({busy, total} or null): newer than M121's first fields, so may be absent


def host_shape(want, got):
    """None when host.stats' answer `got` has the hand-made file's keys, each value of the same type
    (numbers alike, a list of numbers for load, an object of numbers for cpu) or null (M121: what the
    host doesn't report), else why; HOST_OPTIONAL keys may be absent."""
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    kind = lambda v: ('numbers' if isinstance(v, list) and all(map(number, v)) else 'number' if number(v)
                      else 'counters ' + ','.join(sorted(v)) if isinstance(v, dict) and all(map(number, v.values()))
                      else type(v).__name__)
    if isinstance(got, dict):
        want = {k: v for k, v in want.items() if k in got or k not in HOST_OPTIONAL}
    if not isinstance(got, dict) or set(got) != set(want):
        return f'host.stats: keys {sorted(got) if isinstance(got, dict) else got!r}, want {sorted(want)}'
    bad = [k for k in want if got[k] is not None and kind(got[k]) != kind(want[k])]
    return f'host.stats: {", ".join(f"{k} is {got[k]!r}" for k in bad)}' if bad else None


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


def status_normalise(status):
    """status.get's answer without what follows the clock or the 10km (M114)."""
    out = json.loads(json.dumps(status))
    out.pop('generated_at', None)
    out['version'] = '<VERSION>'
    for s in (out.get('sessions') or {}).get('active') or []:
        s['running_secs'] = '<SECS>'
    for e in out.get('escalations') or []:
        e['open_secs'] = '<SECS>'
    return out


def status_keys(want, got, path='status'):
    """(missing, added): `want`'s object keys that `got` lacks, and `got`'s keys that `want`
    lacks, as paths; compared wherever both are objects, and for lists each of `want`'s items
    against `got`'s first."""
    missing, added = [], []
    if isinstance(want, dict) and isinstance(got, dict):
        missing += [f'{path}.{k}' for k in sorted(set(want) - set(got))]
        added += [f'{path}.{k}' for k in sorted(set(got) - set(want))]
        for k in sorted(set(want) & set(got)):
            m, a = status_keys(want[k], got[k], f'{path}.{k}')
            missing += m
            added += a
    elif isinstance(want, list) and isinstance(got, list) and got:
        for w in want:
            m, a = status_keys(w, got[0], f'{path}[]')
            missing += [x for x in m if x not in missing]
            added += [x for x in a if x not in added]
    return missing, added


def status_like(got, want):
    """`got` with only the object keys `want` has (recursively): fields 10km adds within a
    format (docs/usage.md: "Fields are added over time") don't make a golden file differ."""
    if isinstance(want, dict) and isinstance(got, dict):
        return {k: status_like(got[k], want[k]) for k in got if k in want}
    if isinstance(want, list) and isinstance(got, list) and want:
        return [status_like(g, want[min(i, len(want) - 1)]) for i, g in enumerate(got)]
    return got


def check_status(kind, call, server_version=None):
    """status.get on one fixture (the server lists it): (problems, notes), as strings. A
    problem: the answer differs from golden_status/<kind>.json in a field that file has, or
    lacks a key golden_status/rich.json has; a note: a key the real answer has and rich.json
    lacks (10km adds fields within a format: add them to rich.json when the page shows them).
    server_version: the fresh server's serverInfo.version, which version.tenkm must equal."""
    got = call('status.get', {})
    problems = []
    v = got.get('version') if isinstance(got, dict) else None
    tenkm = v.get('tenkm') if isinstance(v, dict) else None
    if server_version is not None and tenkm != server_version:
        problems.append(f"version.tenkm is {tenkm!r} but a fresh server's serverInfo.version is "
                        f"{server_version!r}: mtv would show every 10km 0.2 loop as stale")
    p = os.path.join(GOLDEN_STATUS, kind + '.json')
    if os.path.exists(p):
        with open(p, encoding='utf-8') as f:
            want = status_normalise(json.load(f))
        seen = status_like(status_normalise(got), want)
        if seen != want:
            problems.append(f'differs from golden_status/{kind}.json\n{short_diff(want, seen)}')
    with open(os.path.join(GOLDEN_STATUS, 'rich.json'), encoding='utf-8') as f:
        missing, added = status_keys(json.load(f), got)
    problems += [f'golden_status/rich.json has {k}, which the real answer lacks' for k in missing]
    notes = [f'the real answer has {k}, which golden_status/rich.json lacks' for k in added]
    return problems, notes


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
        if c.alive and 'status.get' in c.tools:
            try:
                problems, notes = check_status(kind, c.call, (c.server_info or {}).get('version'))
            except (client.ClientError, client.ToolError) as e:
                problems, notes = [str(e)], []
            for note in notes:
                say(f'note {kind}: status.get: {note}')
            for problem in problems:
                failures += 1
                say(f'FAIL {kind}: status.get: {problem}')
        if c.alive:
            try:
                problem = check_live_schedules(c.call)
            except (client.ClientError, client.ToolError) as e:
                problem = str(e)
            if problem:
                failures += 1
                say(f'FAIL {kind}: loop.live schedules: {problem}')
        live = golden.get((kind, 'loop.live'))
        if live is not None and c.alive:
            for args in SEARCHES:
                try:
                    problem = check_search(args, live, c.call, root)
                except client.ClientError as e:
                    problem = str(e)
                if problem:
                    failures += 1
                    say(f'FAIL {kind}: sessions.search {json.dumps(args, sort_keys=True)}: {problem}')
    finally:
        c.close()
    return failures


# M113 has no mtv 0.1 source: the fake server's sessions.search (tests/fake_loop_server.py), which
# mtv's tests run against, must answer as the real 10km does, here on each fixture's sessions.
SEARCHES = ({}, {'limit': 1}, {'offset': 1, 'limit': 2}, {'role': 'worker'}, {'status': 'active'},
            {'closed': False}, {'closed': True}, {'q': 'WORKER1'}, {'cycle': 3}, {'role': 'all', 'status': 'all'},
            {'role': 'auditor'})


# Closed sessions with costs, and ties on started_at, added to the 'basic' loop for check_history.
HISTORY = (
    ('cycle1-worker1-aaaa', 'worker', 1, 'done', '2026-11-18T09:10:00Z', '2026-11-18T09:40:00Z', 0.5, None),
    ('cycle1-worker2-bbbb', 'worker', 1, 'expired', '2026-11-18T09:10:00Z', '2026-11-18T10:10:00Z', None, 12),
    ('cycle1-planner-aaaa', 'planner', 1, 'done', '2026-11-18T09:00:00Z', '2026-11-18T09:05:00Z', 0.25, None),
    ('operator-alice-cncl', 'operator', None, 'cancelled', '2026-11-19T08:00:00Z', '2026-11-19T08:30:00Z',
     0.125, 3.5),
)
# Schedules' runs (schema 5) added likewise: (name, role, status, started_at, ended_at). A schedule's run
# has its name as its role; runs are named schedule-<name>-<n>-<random>, older Auditor sessions
# auditor<n>-<random>.
HISTORY_RUNS = (
    ('auditor1-aaaa', 'auditor', 'done', '2026-11-18T07:00:00Z', '2026-11-18T07:20:00Z'),
    ('schedule-auditor-2-cccc', 'auditor', 'done', '2026-11-19T07:00:00Z', '2026-11-19T07:20:00Z'),
    ('schedule-backup-1-bbbb', 'backup', 'done', '2026-11-19T02:30:00Z', '2026-11-19T02:31:00Z'),
)
HISTORY_SEARCHES = SEARCHES + ({'closed': True, 'role': 'worker'}, {'status': 'cancelled'}, {'cycle': 1},
                               {'q': 'AAAA'}, {'offset': 2, 'limit': 2}, {'status': 'expired', 'closed': True},
                               {'role': 'backup'}, {'role': 'auditor'}, {'role': 'nope'}, {'q': 'schedule-auditor'})


def check_history(root, argv, say):
    """M113 on closed sessions: the real sessions.search on a loop with HISTORY equals the
    fake's search() over the same rows (read from loop.db); the failure count."""
    import sqlite3
    import fake_loop_server
    from mtv import client
    db = os.path.join(root, '.10km', 'loop.db')
    con = sqlite3.connect(db)
    con.executemany('insert into sessions (name, role, cycle, status, handle, working_directory, started_at, '
                    'ended_at, closed, cost_usd, credits) values (?, ?, ?, ?, null, ?, ?, ?, 1, ?, ?)',
                    [(n, r, c, st, os.path.join(root, n), a, b, cost, cr) for n, r, c, st, a, b, cost, cr in HISTORY])
    con.executemany('insert into sessions (name, role, cycle, status, handle, working_directory, started_at, '
                    'ended_at, closed) values (?, ?, null, ?, null, ?, ?, ?, 1)',
                    [(n, r, st, os.path.join(root, n), a, b) for n, r, st, a, b in HISTORY_RUNS])
    con.commit()
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute('select name, role, cycle, status, handle, working_directory, kind, '
                                         'started_at, ended_at, closed, cost_usd, credits from sessions')]
    con.close()
    for r in rows:                     # as 10km's LoopData._row, then normalise()d
        r['closed'] = bool(r['closed'])
        r['alive'] = generate.BOOL_MARK if r['status'] == 'active' else None
    rows = generate.normalise('sessions.search', rows, root)
    failures = 0
    c = client.Client(argv, required_tools=READ_TOOLS, env=server_env(root), name='10km mcp (history)').start()
    try:
        for args in HISTORY_SEARCHES:
            want = fake_loop_server.search(rows, args, read_usage(root))
            got = generate.normalise('sessions.search', c.call('sessions.search', dict(args)), root)
            if got != want:
                failures += 1
                say(f'FAIL history: sessions.search {json.dumps(args, sort_keys=True)}: {short_diff(want, got)}')
    finally:
        c.close()
    return failures


def read_usage(root):
    """The loop's usage.jsonl records (whole lines only, as 10km reads them)."""
    out = []
    try:
        with open(os.path.join(root, '.10km', 'usage.jsonl'), encoding='utf-8') as f:
            for line in f:
                try:
                    u = json.loads(line)
                except ValueError:
                    continue
                if isinstance(u, dict):
                    out.append(u)
    except OSError:
        pass
    return out


def check_search(args, live, call, root):
    """None when the real sessions.search equals the fake's on the fixture's (golden) sessions."""
    import fake_loop_server
    want = fake_loop_server.search([fake_loop_server.v3_session(r) for r in live['sessions']], args, read_usage(root))
    got = generate.normalise('sessions.search', call('sessions.search', dict(args)), root)
    if got != want:
        return short_diff(want, got)
    return None


LIVE_SCHEDULE = ('name', 'enabled', 'due_at', 'last_session', 'last_started_at', 'last_ended_at', 'last_status')


def check_live_schedules(call):
    """None when loop.live's schedules (M115) are schedules.list's rows, in their fields, as the
    fake server (tests/fake_loop_server.py LIVE_SCHEDULE) gives them."""
    want = [{k: r.get(k) for k in LIVE_SCHEDULE} for r in call('schedules.list', {})['rows']]
    got = call('loop.live', {}).get('schedules')
    return None if got == want else short_diff(want, got)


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
    if tool == 'host.stats':                    # M121: the host's own figures, compared by shape
        return host_shape(want, got)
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
        failures += check_history(make_loop(os.path.join(tmp, 'history'), 'basic'), argv, say)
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
