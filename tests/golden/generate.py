"""Golden files: mtv 0.1's read outputs on every fixture loop (DEL3; spec §2 Tools, §5 step 1, §6 parity).

    python3 tests/golden/generate.py [OUT_DIR]      (default: tests/golden)

Builds each fixture loop of tests/fixtures.py (kinds 'fresh', 'basic', 'mixed', 'full'; only
'full' has central/ repos and docs, so it alone gives repos.status and docs.get content) in a temporary
directory and saves, for every read tool of the spec with an mtv 0.1 source, what that
mtv/data.py `Loop` method returns, as JSON at `<OUT_DIR>/<fixture>/<tool>[-<arg>].json`.
mtv/data.py must be mtv 0.1's, the 10km console's (commit 72234c6, whose data.py the tag
v0.1.0 named before it moved to the first MCP release, which has none: PH4 deleted it), so
regenerating needs that commit's: run this file from a checkout of it, for example
`git worktree add /tmp/mtv-0.1 72234c6`, then `python3 tests/golden/generate.py OUT_DIR` there
(with this file and tests/fixtures.py copied in if they differ). normalise() needs no data.py.

Tools and the call each file records (the tools' default parameters, spec §2):

    loop.live                  Loop.live()
    loop.schema                Loop.schema()                    (a 3-tuple, saved as a list)
    cycles.list                Loop.cycles_page({'offset': 0, 'limit': 20})
    cycles.get-<id>            Loop.cycle(id), every cycle id, plus id 999 (missing: null)
    tasks.get-<id>             Loop.task(id), every task id, plus 'missing'
    issues.list                Loop.issues_page({'offset': 0, 'limit': 20})
    issues.get-<id>            Loop.issue(id), every issue id, plus 'missing'
    sessions.get-<name>        Loop.session(name), every session name in loop.db, usage.jsonl
                               and tasks, plus 'missing'
    sessions.log-<name>        Loop.agent_log(name, tail=65536) (tail_bytes=65536), same names
    sessions.timeline          Loop.timeline({})                (no from/to; fixtures have far
                               fewer than limit=500 spans, so 0.1's cap of 3000 never applies)
    metrics.buckets-<by>       Loop.metrics({'by': by}), by = cycle, hour, day, month
    docs.get-<name>            Loop.docs()[name], name = GOALS, PLAN, LEARNINGS
    repos.status               Loop.repos()

Skipped, having no mtv 0.1 source: loop.changes, status.report, sessions.worktrees, and schedules
(10km after 0.4, M115): their files, schedules.list and schedules.get-<name> (every schedule, plus
'missing': null), were made from the real server's answer on the fixtures (tests/parity.py checks
them) and are kept when the others are regenerated (HAND_MADE). Likewise loop health (M120, M121):
gates.failures and gates.failures-3 (cycle 3), the real server's answer on the fixtures' gate runs
(fixtures.GATE_RUNS; normalise()d), and basic/host.stats, made by hand (parity compares its shape).

Removed since 10km's schedules (R414): audits. 0.1's audits.list and audits.get files are no longer
made, and loop.live's audits, counts.audits, counts.last_audit_at and loop.last_audit are dropped
(without_audits()), as 10km no longer gives them.

Frozen while generating (the parity gate must run the server under the same conditions):

- Wall-clock time: `time.time()` returns FROZEN_NOW (2026-11-23T00:00:00Z, after every fixture
  timestamp). It is the default `to` of sessions.timeline, the end of active sessions' spans,
  and the timeline `start` of a loop with no sessions. It also makes the 0.2 default of
  metrics.buckets by=hour ("the last 7 days") cover all fixture data, so the hour file holds
  0.1's complete output, not a part of it.
- Time zone: TZ = FROZEN_TZ, a POSIX rule (US Eastern, DST ending 2026-11-01) that needs no
  time zone database. Day and month buckets are local calendar dates (spec §2 data rules).

Normalised by `normalise()` (applied to the golden output here; the parity gate applies the
same function to the server's output before comparing):

- The loop root (absolute temporary path, as given and as its realpath) becomes `<ROOT>` in
  every string: `root` in loop.live and sessions' `working_directory`.
- `alive` true/false becomes `"<bool>"`: it depends on which pids exist on the host (the
  'basic' fixture's session has pid 999999). null (unknown, folder missing) stays null.
- sessions.timeline: `to`, an active span's `e`, and `start` when it equals `to` (no spans)
  become `"<now>"`, since a server can't run at FROZEN_NOW.

Files are JSON with sorted keys, two-space indent and a final newline: byte-identical across
runs (tests/test_golden.py regenerates into a temporary directory and compares).
"""
import json
import os
import shutil
import sys
import tempfile
import time
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)

FIXTURES = ('fresh', 'basic', 'mixed', 'full')
FROZEN_NOW = 1795392000.0                 # 2026-11-23T00:00:00Z
FROZEN_TZ = 'EST5EDT,M3.2.0,M11.1.0'
BUCKETS = ('cycle', 'hour', 'day', 'month')
DOCS = ('GOALS', 'PLAN', 'LEARNINGS')
ROOT_MARK, BOOL_MARK, NOW_MARK = '<ROOT>', '<bool>', '<now>'
HAND_MADE = ('schedules.', 'gates.', 'host.')   # file name prefixes generate() keeps: no 0.1 source


def without_audits(tool, value):
    """0.1's loop.live without its audits (see the module docstring); other values as they are."""
    if tool != 'loop.live' or not isinstance(value, dict):
        return value
    v = {k: x for k, x in value.items() if k != 'audits'}
    v['counts'] = {k: x for k, x in (v.get('counts') or {}).items() if k not in ('audits', 'last_audit_at')}
    if isinstance(v.get('loop'), dict):
        v['loop'] = {k: x for k, x in v['loop'].items() if k != 'last_audit'}
    return v


def normalise(tool, value, root):
    """Replace host- and time-dependent values in one tool's output (see the module docstring).

    `tool` is the tool name (e.g. 'sessions.timeline'), `root` the loop root the output was
    produced for. Returns a new value; the input is not changed.
    """
    roots = sorted({os.path.abspath(root), os.path.realpath(root)}, key=len, reverse=True)

    def walk(v):
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                out[k] = BOOL_MARK if k == 'alive' and isinstance(x, bool) else walk(x)
            return out
        if isinstance(v, (list, tuple)):
            return [walk(x) for x in v]
        if isinstance(v, str):
            for r in roots:
                v = v.replace(r, ROOT_MARK)
            return v
        return v

    v = walk(value)
    if tool == 'sessions.timeline' and isinstance(v, dict):
        if v.get('start') == v.get('to'):
            v['start'] = NOW_MARK
        v['to'] = NOW_MARK
        for row in v.get('rows') or []:
            if row.get('active'):
                row['e'] = NOW_MARK
    return v


def dumps(value):
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + '\n'


def _calls(loop):
    """(file stem, tool, thunk) for every golden file of one fixture loop."""
    out = [('loop.live', 'loop.live', loop.live),
           ('loop.schema', 'loop.schema', lambda: list(loop.schema())),
           ('cycles.list', 'cycles.list', lambda: loop.cycles_page({'offset': 0, 'limit': 20}))]
    for i in [r['id'] for r in loop.q('select id from cycles order by id')] + [999]:
        out.append((f'cycles.get-{i}', 'cycles.get', lambda i=i: loop.cycle(i)))
    for i in [r['id'] for r in loop.q('select id from tasks order by id')] + ['missing']:
        out.append((f'tasks.get-{i}', 'tasks.get', lambda i=i: loop.task(i)))
    out.append(('issues.list', 'issues.list', lambda: loop.issues_page({'offset': 0, 'limit': 20})))
    for i in [r['id'] for r in loop.q('select id from issues order by id')] + ['missing']:
        out.append((f'issues.get-{i}', 'issues.get', lambda i=i: loop.issue(i)))
    loop.usage.refresh()
    names = {r['name'] for r in loop.q('select name from sessions')}
    names |= {r['session'] for r in loop.usage.rows if r['session']}
    names |= {r['session'] for r in loop.q('select session from tasks where session is not null')}
    for n in sorted(names) + ['missing']:
        out.append((f'sessions.get-{n}', 'sessions.get', lambda n=n: loop.session(n)))
        out.append((f'sessions.log-{n}', 'sessions.log', lambda n=n: loop.agent_log(n, tail=65536)))
    out.append(('sessions.timeline', 'sessions.timeline', lambda: loop.timeline({})))
    for by in BUCKETS:
        out.append((f'metrics.buckets-{by}', 'metrics.buckets', lambda by=by: loop.metrics({'by': by})))
    for d in DOCS:
        out.append((f'docs.get-{d}', 'docs.get', lambda d=d: loop.docs()[d]))
    out.append(('repos.status', 'repos.status', loop.repos))
    return out


def generate(out_dir):
    """Write every golden file under out_dir; returns the relative paths written, sorted."""
    for p in (TESTS, REPO):
        if p not in sys.path:
            sys.path.insert(0, p)
    from fixtures import make_loop          # noqa: E402  (imported late: normalise() needs neither)
    from mtv.data import Loop               # noqa: E402

    old_tz = os.environ.get('TZ')
    os.environ['TZ'] = FROZEN_TZ
    time.tzset()
    tmp = tempfile.mkdtemp(prefix='mtv-golden-')
    written = []
    try:
        with mock.patch('time.time', return_value=FROZEN_NOW):
            for kind in FIXTURES:
                root = make_loop(os.path.join(tmp, kind), kind, schema=3)   # 0.1's text issue ids
                loop = Loop(root)
                d = os.path.join(out_dir, kind)
                if os.path.isdir(d):
                    for f in os.listdir(d):
                        if not f.startswith(HAND_MADE):
                            os.remove(os.path.join(d, f))
                os.makedirs(d, exist_ok=True)
                for stem, tool, thunk in _calls(loop):
                    with open(os.path.join(d, stem + '.json'), 'w', encoding='utf-8') as f:
                        f.write(dumps(normalise(tool, without_audits(tool, thunk()), root)))
                    written.append(f'{kind}/{stem}.json')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if old_tz is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = old_tz
        time.tzset()
    return sorted(written)


if __name__ == '__main__':
    files = generate(sys.argv[1] if len(sys.argv) > 1 else HERE)
    print(f'{len(files)} golden files written')
