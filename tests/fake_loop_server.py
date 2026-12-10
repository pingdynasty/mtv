"""A fake `10km mcp` for mtv's server tests: answers 10km's read tools from golden files.

    python3 tests/fake_loop_server.py --golden tests/golden/basic [--record FILE]
        [--read-only] [--die-file FILE] [--token-file FILE] [--supported V] [--drop TOOL]...
        [--status FILE] [--status-gate FIFO] [--status-writes] [--server-version V] [--v03] [--pre-m118]

Read tools (spec §2) answer with tests/golden/<fixture>/ files, mtv 0.1's output,
wrapped as 10km wraps non-object values (M41) and with cycles' `imported` (M73):
list tools return their one golden file whatever the arguments (but q, below); get tools the file
named by the id (`cycles.get-2.json`), an unknown or null record being isError
(M46); metrics.buckets the file for `by`.

Issues are 10km's after 0.3 (M41, R409): ids are integers, the golden files' 0.1 ids
numbered as tests/fixtures.py's to_v4 numbers them (MTV01_ISSUE_IDS), loop.schema's version is 5,
issues.get takes an integer (a string is isError), and loop.live's `loop` has no
`empty_cycles` (10km dropped it after 0.3). Schedules are the next 10km's (M115-M116):
schedules.list and schedules.get answer from the golden schedules files, loop.live has their
`schedules` (no audits); a schedule's runs have its name as their role.
With --v03 it is a 10km 0.3.x loop instead: the golden files' string ids, version 3,
`empty_cycles` kept, and no schedule tools. The loop's issues are the golden ones
plus the --sessions file's "issues" (ids as the loop's: integers but with --v03): issues.list
filters them as 10km does (type, matched exactly, status, severity, assignee_role,
assigner_role, `all` for any; q in title, description or resolution), newest first, one page;
cycles.list keeps the cycles whose headline or report (cycles.get's) has q, case-insensitive, as one page;
issues.get answers for each; loop.live adds the file's open escalations and counts them. loop.changes's token is the content of
--token-file (default `t0`). status.report and the write tools (absent with
--read-only, M31) return {code, stdout, stderr, secs}, stdout being the call as
JSON; a write whose `resolution` or `title` is `FAIL` exits 1 (isError with the
result, M34).

Loop health is the 10km after 0.5's (M118-M121): loop.live has `launch_backoff`, the --sessions
file's "launch_backoff" ([] without it), which loop.resume empties (R401: resume ends every
streak); gates.failures answers from the golden gates.failures file (no rows without one), its
rows filtered by `cycle` and cut to `limit` as 10km does (tail_bytes is not applied: the golden
logs are short); host.stats answers with the --sessions file's "host", else the golden host.stats
file, else HOST, its `at` the time of the call; budget.set (a number above 0, else isError as 10km's)
runs nothing, and with --status-writes sets the --status file's budget total (and its percent).
gates.failures takes `session` and `offset` and issues.update `urgent_if` and `assignee_role` (their
inputSchemas list them, PARAMS: the 10km after 0.5's); --narrow makes them 10km main's of M117 and M120,
without those, refusing them. --fail TOOL makes that tool answer isError (a failure with its reason). --pre-m118 makes it a 10km before them: no launch_backoff, gates.failures, host.stats or budget.set.

--status FILE makes it a 10km 0.2 server: it lists status.get (M114), which answers with
the file (tests/golden_status/: `10km status --json` of a fixture loop), and a missing file
is isError, as a loop without a database is. --status-gate FIFO holds each status.get back
until it reads a line from that FIFO, which the test holds open and writes to release it
(a slow status.get, while other calls answer at once); after GATE_TIMEOUT seconds it goes on
anyway, only so that a broken test can't hang. Without it the server is a 10km 0.1.0 one, with
status.report only. --server-version sets serverInfo's version (M12; default 0.0-test).

--record appends one JSON line per process start ({"start": argv, "env": {...}})
and per tools/call ({"tool", "arguments"}). --die-file: when that file exists, a
tools/call makes the server exit 3 (a crash). --supported changes
server/discover's supportedVersions (a revision mismatch).

--sessions FILE adds operator sessions (spec §4), kept in that JSON file so tests can
set them up and see what the write tools did to them:

    {"sessions": {"<name>": {"row": {<loop.db session row>}, "kind": "one_shot",
                             "usage": [], "commits": [], "removed": false, "exit_code": null,
                             (removed: closed, as 10km closes sessions: R344)
                             "cancelled": null or {"cancelled_at", "user", "branches"},
                             "worktrees": {<sessions.worktrees>}, "log": {<sessions.log>}}},
     "issues": [{<issues.get record: an issues.list row, plus description>}],
     "history": [{<closed session rows, for sessions.search only>}],
     "history_usage": [{<usage.jsonl records of those sessions>}],
     "schedules": {"<name>": {<a schedules.list row>}}}

The file's schedules replace the golden ones of the same name and add the others; with the file,
schedules.create adds one (isError if the name is taken), schedules.update changes the fields it
is given (a change of times or timezone sets due_at to CHANGED_DUE) and schedules.run sets due_at
to RUN_DUE, both isError for an unknown name.

With the file, issues.answer, issues.resolve and issues.update (M117: severity) change the
file's issue of that id (answered_at or resolved_at RUN_DUE; the resolution with the operator's
note, as 10km appends it); an issue of the golden loop's is left as it is. issues.create adds an
open issue from the operator to the file, numbered after every issue of the loop, and prints it
as JSON, as msm does (without the file it prints it, unsaved). 10km has no issues.create_backlog now.

loop.live lists the rows of open sessions ("removed" false); sessions.get,
sessions.worktrees and sessions.log answer for them; a closed ("removed") session has its
row with `closed` true, no worktrees, its `commits` and a null `exit_code` (M110).
sessions.get gives M110's `exit_code` (the entry's, or an interactive session's terminal
code) and M111's `cancelled`, with its fields once cancelled;
neither when the entry has "pre_m110" (a 10km older than M110).
The session write tools change the file:
sessions.start_one_shot adds `operator-<user>-<n>`, running, and prints its name
(M86); sessions.stop_agent sets alive false and exit code 143; sessions.cancel closes the
session as cancelled (R355, M111) and prints its branches (M81); sessions.done sets
status done.

An interactive session (kind "interactive", spec §4 task B) also has
"terminal": {"log": <terminal.log, base64>, "code": <exit code or null>, "size": [cols, rows]},
and its terminal echoes: sessions.terminal_read answers from "log" (M97);
sessions.terminal_write appends the input to it, each carriage return becoming
"\\r\\n$ " (a prompt); sessions.terminal_resize records the size; both are isError while
the agent isn't alive (M98, M99). sessions.start_interactive adds a running interactive
`operator-<user>-<n>` whose log starts "fake agent\\r\\n$ "; sessions.stop_agent records
exit code 143; sessions.restart_interactive, refused while alive, appends a separator
line and a new prompt (M94). Standard library only.
"""
import argparse
import base64
import json
import math
import os
import re
import sys
import threading
import time

import fake_mcp_server as fake
from fixtures import MTV01_ISSUE_IDS

READ = ('loop.live', 'loop.changes', 'loop.schema', 'cycles.list', 'cycles.get', 'tasks.get',
        'issues.list', 'issues.get', 'schedules.list', 'schedules.get', 'sessions.get', 'sessions.search', 'sessions.log',
        'sessions.timeline', 'sessions.worktrees', 'metrics.buckets', 'docs.get', 'repos.status',
        'status.report', 'sessions.terminal_read', 'gates.failures', 'host.stats')
WRITE = ('issues.answer', 'issues.resolve', 'issues.update', 'issues.create', 'loop.stop', 'loop.kill',
         'loop.resume', 'loop.start', 'loop.dispatch', 'sessions.done', 'sessions.stop_agent',
         'sessions.cancel', 'sessions.start_one_shot', 'sessions.start_interactive',
         'sessions.restart_interactive', 'sessions.terminal_write', 'sessions.terminal_resize',
         'schedules.create', 'schedules.update', 'schedules.run', 'budget.set')
HEALTH_TOOLS = ('gates.failures', 'host.stats', 'budget.set')     # M119-M121: none with --pre-m118
# host.stats (M121) when neither the --sessions file nor the golden files give it: a host with room to spare
HOST = {'load': [0.5, 0.75, 1.0], 'cpus': 8, 'mem_total': 16 * 2 ** 30, 'mem_available': 6 * 2 ** 30,
        'disk_total': 500 * 10 ** 9, 'disk_free': 200 * 10 ** 9, 'cpu': None, 'at': 0}
SCHEDULE_TOOLS = ('schedules.list', 'schedules.get', 'schedules.create', 'schedules.update', 'schedules.run')
# loop.live's schedules rows (M115): a schedules.list row's
LIVE_SCHEDULE = ('name', 'enabled', 'due_at', 'last_session', 'last_started_at', 'last_ended_at', 'last_status')
RUN_DUE = '2024-03-01T12:30:00Z'      # when schedules.run makes a schedule due ("now")
CHANGED_DUE = '2024-03-02T07:00:00Z'  # when an update of times or timezone makes it next due
PROMPT = b'\r\n$ '
GET = {'cycles.get': 'id', 'tasks.get': 'id', 'issues.get': 'id',
       'sessions.get': 'name', 'sessions.log': 'name', 'docs.get': 'name'}
OBJ = {'type': 'object'}
ISSUE_NUMBERS = {v: k for k, v in MTV01_ISSUE_IDS.items()}     # 0.1 id -> the issue's number (R409)
ISSUE_SHORT = ('id', 'type', 'title', 'assigner_session', 'assigner_role', 'assignee_role', 'severity',
               'status', 'created_at', 'answered_at', 'resolved_at')       # an issues.list row (10km's)
ISSUE_FILTERS = ('type', 'status', 'severity', 'assignee_role', 'assigner_role')
V03 = False
STOPPED = None        # --stopped REASON: loop.live's loop is stopped, with that reason ('' for none)
PRE_M118 = False      # --pre-m118: a 10km before loop health (M118-M121)
_record_lock = threading.Lock()
STATUS_GATE = None
GATE_TIMEOUT = 60.0


def gate_wait(fifo):
    """Block until a line can be read from the FIFO (at most GATE_TIMEOUT seconds)."""
    done = threading.Event()

    def read():
        with open(fifo, encoding='utf-8') as f:
            f.readline()
        done.set()
    threading.Thread(target=read, daemon=True).start()
    done.wait(GATE_TIMEOUT)


class Missing(Exception):
    pass


class Refused(Exception):
    """A write tool's isError without a command result (M98: the agent isn't alive)."""


def name_user(name):
    """operator-<user>-<suffix>'s user."""
    return (name or '').split('-', 1)[-1].rsplit('-', 1)[0]


def term_log(e):
    return base64.b64decode((e.get('terminal') or {}).get('log') or '')


def term_append(e, data):
    t = e.setdefault('terminal', {'log': '', 'code': None, 'size': [120, 36]})
    t['log'] = base64.b64encode(term_log(e) + data).decode('ascii')


def term_echo(data):
    """What the fake interactive agent prints for input: the input, and a prompt after Enter."""
    return data.replace(b'\r', PROMPT)


def load(golden, stem):
    p = os.path.join(golden, stem + '.json')
    if not os.path.exists(p):
        raise Missing(stem)
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def imported(c):
    return bool(re.match(r'imported from project history', c.get('headline') or '', re.I)
                and not c.get('planner_session'))


def v3_session(r):
    """A golden (mtv 0.1) session row as 10km gives it now (R96, schema 3): started_at and
    ended_at (null while active) for created_at and updated_at; kind, closed, cost_usd, credits."""
    if r is None:
        return None
    r = dict(r)
    r['started_at'] = r.pop('created_at', None)
    updated = r.pop('updated_at', None)
    r['ended_at'] = None if r.get('status') == 'active' else updated
    r.setdefault('kind', None)
    r.setdefault('closed', False)
    r.setdefault('cost_usd', None)
    r.setdefault('credits', None)
    return r


USAGE_SUMS = ('duration_ms', 'num_turns', 'input_tokens', 'output_tokens')


def usage_sums(name, usage):
    """As 10km's LoopData.usage_sums: a session's runs and its summed figures, null when none."""
    out = {'runs': 0, **{k: None for k in USAGE_SUMS}}
    for u in usage:
        if str(u.get('session') or '') != name:
            continue
        out['runs'] += 1
        for k in USAGE_SUMS:
            v = u.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                out[k] = (out[k] or 0) + v
    return out


def search(rows, a, usage=()):
    """sessions.search as 10km's tenkm/loopdata.py LoopData.search: filters, newest first, one
    page with each row's usage sums (from `usage`, usage.jsonl's records), totals over every
    match (cost and credits apart, rounded, null when none has it)."""
    def ok(r):
        return (all(a.get(k) in (None, 'all') or r.get(k) == a[k] for k in ('role', 'status'))
                and (a.get('cycle') is None or r.get('cycle') == a['cycle'])
                and (a.get('closed') is None or bool(r.get('closed')) == a['closed'])
                and (not a.get('q') or a['q'].lower() in r['name'].lower()))
    rows = sorted((r for r in rows if ok(r)), key=lambda r: r['name'])
    rows.sort(key=lambda r: r.get('started_at') or '', reverse=True)
    off, lim = max(0, a.get('offset') or 0), min(1000, max(1, 20 if a.get('limit') is None else a['limit']))
    costs = [r['cost_usd'] for r in rows if r.get('cost_usd') is not None]
    credits = [r['credits'] for r in rows if r.get('credits') is not None]
    return {'total': len(rows), 'offset': off,
            'rows': [dict(r, usage=usage_sums(r['name'], usage)) for r in rows[off:off + lim]],
            'totals': {'cost_usd': round(sum(costs), 4) if costs else None,
                       'credits': round(sum(credits), 2) if credits else None}}


def numbered(r):
    """An issue of the golden files (0.1's id) as the loop gives it: its number, but with --v03."""
    return r if V03 or r is None else dict(r, id=ISSUE_NUMBERS[r['id']])


def golden_issues(golden):
    """The golden loop's issues, whole (issues.get's records), as the loop gives them."""
    try:
        rows = load(golden, 'issues.list')['rows']
    except Missing:
        return []
    return [numbered(load(golden, f"issues.get-{r['id']}")) for r in rows]


def issues_page(rows, a):
    """issues.list as 10km's LoopData.issues_page (M47, M48): filtered, newest first, a page."""
    q = (a.get('q') or '').lower()
    rows = [r for r in rows if all(not a.get(k) or a[k] == 'all' or r.get(k) == a[k] for k in ISSUE_FILTERS)
            and (not q or any(q in (r.get(k) or '').lower() for k in ('title', 'description', 'resolution')))]
    rows.sort(key=lambda r: (r.get('created_at') or '', str(r['id']).zfill(20)), reverse=True)
    off, lim = max(0, a.get('offset') or 0), min(500, max(1, a.get('limit') or 20))
    return {'total': len(rows), 'offset': off, 'rows': [{k: r.get(k) for k in ISSUE_SHORT} for r in rows[off:off + lim]]}


def golden_schedules(golden):
    """The golden loop's schedules (schedules.list's rows; none for a loop without the file)."""
    try:
        return load(golden, 'schedules.list')['rows']
    except Missing:
        return []


def gate_failures(golden, args, rows=None):
    """gates.failures (M120) from the golden file, or the --sessions file's "gates" rows (newest first): those
    of `cycle` and `session` when given, from `offset`, at most `limit` (default 20, capped at 200)."""
    if rows is None:
        try:
            rows = load(golden, 'gates.failures')['rows']
        except Missing:
            rows = []
    if args.get('cycle') is not None:
        rows = [r for r in rows if r.get('cycle') == args['cycle']]
    if args.get('session') is not None:
        rows = [r for r in rows if r.get('session') == args['session']]
    lim, off = args.get('limit'), max(0, args.get('offset') or 0)
    return {'rows': rows[off:off + min(200, max(1, 20 if lim is None else lim))]}


HOST_CALLS = [0]


def host_stats(golden, override=None):
    """host.stats (M121): the override (the --sessions file's "host"), else the golden file, else HOST;
    `at` now, as a real server reads it at the call. Its cpu counters ({busy, total}) stand still, unless
    the override has "cpu_step" ({busy, total}, the fake's own): each call then adds it once more, so
    each two readings give CPU % = busy / total of the step."""
    if override is None:
        try:
            override = load(golden, 'host.stats')
        except Missing:
            override = HOST
    out = dict(HOST, **dict(override, at=round(time.time(), 3)))
    step = out.pop('cpu_step', None)
    if step and isinstance(out.get('cpu'), dict):
        n = HOST_CALLS[0]
        HOST_CALLS[0] += 1
        out['cpu'] = {k: out['cpu'][k] + n * step[k] for k in ('busy', 'total')}
    return out


def read(golden, tool, args, token_file, status_file=None, issues=(), schedules=None):
    if tool == 'loop.changes':
        token = 't0'
        if token_file and os.path.exists(token_file):
            with open(token_file) as f:
                token = f.read().strip()
        return {'token': token, 'changed': args.get('since') != token}
    if tool == 'status.report':
        return {'code': 0, 'stdout': 'loop: running\n', 'stderr': '', 'secs': 0.1}
    if tool == 'status.get':
        if STATUS_GATE:
            gate_wait(STATUS_GATE)
        if not os.path.exists(status_file):
            raise Missing('no database')
        with open(status_file, encoding='utf-8') as f:
            return json.load(f)
    if tool == 'gates.failures':
        return gate_failures(golden, args)
    if schedules is None:
        schedules = golden_schedules(golden)
    if tool == 'schedules.list':
        return {'rows': schedules}
    if tool == 'schedules.get':
        for r in schedules:
            if r['name'] == args.get('name'):
                return r
        raise Missing(f"No schedule {args.get('name')!r} in this loop.")
    if tool == 'issues.list':
        return issues_page(golden_issues(golden) + list(issues), args)
    if tool == 'issues.get':
        key = args.get('id')
        if not V03 and (isinstance(key, bool) or not isinstance(key, int)):
            raise Missing(f'argument id: must be an issue\'s id, an integer from 1: {key!r}')
        for r in list(issues) + golden_issues(golden):
            if r['id'] == key:
                return r
        raise Missing(key)
    if tool in GET:
        key = args.get(GET[tool])
        try:
            v = load(golden, f'{tool}-{key}')
        except Missing:
            if tool == 'sessions.log':
                return {'exists': False, 'events': []}
            raise
        if v is None:
            raise Missing(key)
        if tool == 'docs.get':
            return {'name': key, 'text': v}
        if tool == 'cycles.get':
            v['imported'] = imported(v)
        if tool == 'sessions.get':
            v['session'] = v3_session(v['session'])
        return v
    stem = f'metrics.buckets-{args.get("by") or "cycle"}' if tool == 'metrics.buckets' else tool
    v = load(golden, stem)
    if tool == 'loop.schema':           # 0.1's 2 is 10km 0.3's 3 (closed sessions), 5 now (schedules)
        return {'user_version': 3 if V03 else 5, 'supported': v[1], 'missing': v[2]}
    if tool == 'repos.status':
        return {'repos': v}
    if tool == 'cycles.list':
        for c in v['rows']:
            c['imported'] = imported(c)
        if args.get('q'):                # M48: q in headline or report (cycles.get's), case-insensitive
            q = args['q'].lower()
            def report(c):
                try:
                    return load(golden, f"cycles.get-{c['id']}").get('report') or ''
                except Missing:
                    return ''
            v['rows'] = [c for c in v['rows'] if q in (c.get('headline') or '').lower() or q in report(c).lower()]
            v['total'], v['offset'] = len(v['rows']), 0
    if tool == 'loop.live':
        if not V03 and v.get('loop'):    # after 0.3 the loop has no empty_cycles (M41); 0.3.x's has
            v['loop'].pop('empty_cycles', None)
        if STOPPED is not None:
            v['loop'].update(stopped=1, reason=STOPPED or None)
        v['sessions'] = [v3_session(r) for r in v['sessions']]
        v['escalations'] = [numbered(r) for r in v['escalations']]
        v['backlog'] = [numbered(r) for r in v['backlog']]
        if not V03:                      # M115: schedules where 0.4 had audits
            v['schedules'] = [{k: r.get(k) for k in LIVE_SCHEDULE} for r in schedules]
        if not PRE_M118:                 # M118: no role has strikes (the --sessions file may give some)
            v['launch_backoff'] = []
        c = v['counts']
        for i in issues:                 # the file's issues: escalations and counts, as 10km's live()
            key = f"{i['type']}:{i['status']}"
            c['issue_status'][key] = c['issue_status'].get(key, 0) + 1
            c['issues'] += 1
            if i['type'] == 'escalation' and i['status'] == 'open':
                v['escalations'].append(dict({k: i.get(k) for k in ISSUE_SHORT},
                                             description=(i.get('description') or '')[:600] or None))
            if i['type'] == 'backlog' and i['status'] == 'open':
                c['backlog_open'] += 1
                v['backlog'].insert(0, {k: i.get(k) for k in ISSUE_SHORT})
    return v


_sessions_lock = threading.Lock()


class Sessions:
    """The --sessions file: operator sessions, read and written on every call."""

    def __init__(self, path):
        self.path = path

    def load(self):
        if not self.path or not os.path.exists(self.path):
            return {'sessions': {}, 'issues': []}
        with open(self.path, encoding='utf-8') as f:
            d = json.load(f)
        d.setdefault('sessions', {})
        d.setdefault('issues', [])
        return d

    def save(self, d):
        tmp = self.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.path)

    def schedules(self, golden):
        """The loop's schedules: the golden ones, each replaced by the file's of that name, and the
        file's others ("schedules": {name: row}), by name."""
        rows = {r['name']: r for r in golden_schedules(golden)}
        if self.path:
            rows.update(self.load().get('schedules') or {})
        return [rows[k] for k in sorted(rows)]

    def write_schedule(self, golden, tool, args):
        """schedules.create, update and run on the file's schedules: stdout, or Refused."""
        with _sessions_lock:
            d = self.load()
            mine = d.setdefault('schedules', {})
            rows = {r['name']: r for r in self.schedules(golden)}
            name = args.get('name')
            if tool == 'schedules.create':
                if name in rows:
                    raise Refused(f'schedules.create exited 1: msm: schedule {name!r} already exists')
                mine[name] = {'name': name, 'times': args.get('times') or [], 'timezone': args.get('timezone') or None,
                              'prompt': args.get('prompt'), 'timeout': args.get('timeout'),
                              'enabled': args.get('enabled', True), 'due_at': CHANGED_DUE, 'last_session': None,
                              'created_at': RUN_DUE, 'last_started_at': None, 'last_ended_at': None,
                              'last_status': None}
            elif name not in rows:
                raise Refused(f'{tool} exited 1: msm: no schedule {name!r}')
            else:
                r = mine[name] = dict(rows[name])
                if tool == 'schedules.run':
                    r['due_at'] = RUN_DUE
                else:
                    for k in ('times', 'prompt', 'timezone', 'timeout', 'enabled'):
                        if k in args:
                            r[k] = (args[k] or None) if k == 'timezone' else args[k]   # null clears (R58)
                    if 'times' in args or 'timezone' in args:
                        r['due_at'] = CHANGED_DUE
            self.save(d)
        return json.dumps({'tool': tool, 'arguments': args})

    def write_issue(self, tool, args, golden=None):
        """issues.answer, resolve and update on the file's issue of that id (None for another), and
        issues.create: the new issue, as JSON."""
        with _sessions_lock:
            d = self.load() if self.path else {'sessions': {}, 'issues': []}
            if tool == 'issues.create':
                ids = [i['id'] for i in golden_issues(golden) + d['issues'] if isinstance(i['id'], int)]
                new = {'id': max(ids, default=0) + 1, 'type': args['type'], 'title': args['title'],
                       'description': args.get('description') or '', 'urgent_if': args.get('urgent_if'),
                       'assigner_session': None, 'assigner_role': 'operator', 'assignee_role': args['assignee_role'],
                       'severity': args.get('severity') or 'low', 'status': 'open', 'resolution': None,
                       'created_at': RUN_DUE, 'answered_at': None, 'resolved_at': None, 'branch': None}
                d['issues'].append(new)
                if self.path:
                    self.save(d)
                return json.dumps(new) + '\n'
            i = next((x for x in d['issues'] if x.get('id') == args.get('id')), None)
            if i is None:
                return None
            if tool == 'issues.update':
                for k in ('severity', 'urgent_if', 'assignee_role'):
                    if k in args:
                        i[k] = (args[k] or None) if k == 'urgent_if' else args[k]     # '' clears urgent_if
            else:
                done = 'answered' if tool == 'issues.answer' else 'resolved'
                note = f"\n\n(by {args['operator']} via mtv)" if args.get('operator') else ''
                i.update({'status': done, done + '_at': RUN_DUE, 'resolution': args['resolution'] + note})
            self.save(d)
        return ''

    def backoff(self):
        """The file's launch_backoff (M118; [] without it)."""
        return list(self.load().get('launch_backoff') or []) if self.path else []

    def host(self):
        """The file's host.stats, or None."""
        return self.load().get('host') if self.path else None

    def resume(self):
        """loop.resume ends every streak (R401): the file's launch_backoff is emptied."""
        if not self.path:
            return
        with _sessions_lock:
            d = self.load()
            if d.get('launch_backoff'):
                d['launch_backoff'] = []
                self.save(d)

    def issues(self):
        """The file's issues ([] without --sessions)."""
        return list(self.load()['issues']) if self.path else []

    def entries(self):
        """The file's sessions ([] without --sessions)."""
        return list(self.load()['sessions'].values()) if self.path else []

    def read(self, tool, args):
        """The answer for an operator session, or None to fall back to the golden files."""
        if not self.path:
            return None
        d = self.load()
        ss = d['sessions']
        if tool == 'loop.live':
            return [dict(e['row'], closed=False) for e in ss.values() if not e.get('removed')]
        e = ss.get(args.get('name')) if tool in ('sessions.get', 'sessions.worktrees', 'sessions.log',
                                                 'sessions.terminal_read') else None
        if e is None:
            return None
        name = args['name']
        if tool == 'sessions.terminal_read':                      # M97
            if e.get('removed') or e.get('kind') != 'interactive':
                raise Missing(name)
            off = args.get('offset') or 0
            data = term_log(e)[off:off + min(1 << 20, args.get('max_bytes', 65536))]
            code = e['terminal'].get('code')
            return {'data': base64.b64encode(data).decode('ascii'), 'offset': off + len(data),
                    # as 10km: alive only for an active session (a done one's agent may still run)
                    'alive': code is None and e['row'].get('alive') is True and e['row'].get('status') == 'active',
                    'code': code}
        if tool == 'sessions.get':
            closed = bool(e.get('removed'))
            row = dict(e['row'], closed=closed)
            if closed or row.get('status') != 'active':       # alive for active sessions only, as 10km
                row['alive'] = None
            out = {'name': name, 'session': row, 'usage': e.get('usage') or [], 'task': None, 'kind': e.get('kind')}
            if closed:
                out['commits'] = e.get('commits') or []
            if e.get('pre_m110'):                                         # a 10km older than M110
                return out
            term = e.get('terminal')
            out['exit_code'] = None if closed else term.get('code') if term else e.get('exit_code')   # M110
            c = e.get('cancelled')
            out['cancelled'] = bool(c)                                                    # M111
            if c:
                out.update({'cancelled_at': c['cancelled_at'], 'user': c.get('user'), 'branches': c.get('branches') or []})
            return out
        if tool == 'sessions.worktrees':
            if e.get('removed') or not e.get('worktrees'):
                raise Missing(name)
            return e['worktrees']
        return e.get('log') or {'exists': not e.get('removed'), 'events': []}

    def write(self, tool, args):
        """stdout for a session write tool that changed the file, or None."""
        if not self.path:
            return None
        with _sessions_lock:
            d = self.load()
            ss = d['sessions']
            if tool == 'sessions.start_one_shot':
                name = f"operator-{args.get('user')}-{len(ss) + 1:04d}"
                wd = f'/loops/alpha/{name}'
                ss[name] = {'kind': 'one_shot', 'row': {
                    'name': name, 'role': 'operator', 'cycle': None, 'status': 'active', 'kind': 'one_shot',
                    'handle': 'process:4242:Mon Jan  1 00:00:00 2024', 'working_directory': wd,
                    'started_at': '2024-01-01T00:00:00Z', 'ended_at': None, 'alive': True},
                    'worktrees': {'name': name, 'working_directory': wd, 'repos': []},
                    'log': {'exists': True, 'truncated': False,
                            'events': [{'k': 'text', 't': args.get('message') or ''}]}}
                out = name + '\n'
            elif tool == 'sessions.start_interactive':
                name = f"operator-{args.get('user')}-{len(ss) + 1:04d}"
                wd = f'/loops/alpha/{name}'
                ss[name] = {'kind': 'interactive', 'row': {
                    'name': name, 'role': 'operator', 'cycle': None, 'status': 'active', 'kind': 'interactive',
                    'handle': 'process:4243:Mon Jan  1 00:00:00 2024', 'working_directory': wd,
                    'started_at': '2024-01-01T00:00:00Z', 'ended_at': None, 'alive': True},
                    'worktrees': {'name': name, 'working_directory': wd, 'repos': []},
                    'terminal': {'log': base64.b64encode(b'fake agent' + PROMPT).decode('ascii'), 'code': None,
                                 'size': [args.get('cols', 120), args.get('rows', 36)]}}
                out = name + '\n'
            else:
                e = ss.get(args.get('name'))
                if e is None:
                    if tool in ('sessions.terminal_write', 'sessions.terminal_resize', 'sessions.restart_interactive'):
                        raise Refused(f"{tool}: no interactive session {args.get('name')!r}")
                    return None
                term = e.get('terminal')
                alive = term is not None and term.get('code') is None and e['row'].get('alive') is True
                if tool in ('sessions.terminal_write', 'sessions.terminal_resize') and not alive:
                    raise Refused(f"{tool}: the agent isn't alive"
                                  + (f": it exited {term['code']}" if term and term.get('code') is not None else ''))
                if tool == 'sessions.terminal_write':             # M98: the fake agent echoes
                    term_append(e, term_echo(base64.b64decode(args.get('data') or '')))
                    out = ''
                elif tool == 'sessions.terminal_resize':          # M99
                    term['size'] = [args.get('cols'), args.get('rows')]
                    out = ''
                elif tool == 'sessions.restart_interactive':      # M94, M96
                    if term is None or alive:
                        raise Refused(f"{tool}: refused: the agent is alive or this isn't an interactive session")
                    term_append(e, f"\r\n--- 10km: agent restarted (the last exited {term['code']}) ---\r\n"
                                   .encode() + b'fake agent' + PROMPT)
                    term['code'] = None
                    e['row']['alive'] = True
                    out = ''
                elif tool == 'sessions.stop_agent':
                    e['row']['alive'] = False
                    if term is not None and term.get('code') is None:
                        term['code'] = 143                        # M93: 128 + SIGTERM
                    elif term is None:
                        e['exit_code'] = 143                      # M110: agent.json
                    out = ''
                elif tool == 'sessions.cancel':
                    e['removed'] = True                           # closed (R355)
                    e['row'].update(status='cancelled', ended_at='2024-03-01T12:30:00Z')
                    if e['row'].get('alive') and not (term or {}).get('code'):
                        e['row']['alive'] = False
                        e['exit_code'] = 143
                        if term is not None:
                            term['code'] = 143
                    e['cancelled'] = {'cancelled_at': '2024-03-01T12:30:00Z', 'user': name_user(args.get('name')),
                                      'branches': [{'repo': r['repo'], 'branch': r['branch'], 'sha': r.get('head'),
                                                    'subject': (r.get('commits') or [{}])[0].get('subject', ''),
                                                    'time': (r.get('commits') or [{}])[0].get('time')}
                                                   for r in (e.get('worktrees') or {}).get('repos') or []]}
                    out = ''.join(f"{r['repo']}: branch {r['branch']} at {(r.get('head') or '')[:12]}\n"
                                  for r in (e.get('worktrees') or {}).get('repos') or [])
                elif tool == 'sessions.done':
                    e['row']['status'] = 'done'
                    e['row']['ended_at'] = '2024-03-01T12:30:00Z'
                    out = ''
                else:
                    return None
            self.save(d)
            return out


def record(path, entry):
    if path:
        with _record_lock, open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry) + '\n')


def call(a, rid, name, arguments):
    record(a.record, {'tool': name, 'arguments': arguments})
    if a.die_file and os.path.exists(a.die_file):
        sys.stderr.write('fake 10km mcp: dying\n')
        sys.stderr.flush()
        os._exit(3)
    tools = tool_names(a)
    if name not in tools:
        return fake.error(rid, -32602, f'Unknown tool: {name}')
    if name in a.fail:
        return fake.result(rid, {'content': [{'type': 'text', 'text': f'{name}: failed (--fail)'}], 'isError': True})
    if name in WRITE:
        if 'FAIL' in (arguments.get('resolution'), arguments.get('title')):
            res = {'code': 1, 'stdout': '', 'stderr': 'msm: refused', 'secs': 0.01}
            return fake.result(rid, {'content': [{'type': 'text', 'text': f'{name} exited 1: msm: refused'}],
                                     'structuredContent': res, 'isError': True})
        if name == 'issues.update' and (isinstance(arguments.get('id'), bool) or not isinstance(arguments.get('id'), int)
                                        or ('severity' in arguments or a.narrow)
                                        and arguments.get('severity') not in ('low', 'high', 'blocking')
                                        or set(arguments) - set(tool_params(a, name)) or len(arguments) < 2):
            return fake.result(rid, {'content': [{'type': 'text', 'text': 'issues.update: bad arguments'}],
                                     'isError': True})            # as 10km's schema (M19, M41)
        if name == 'budget.set':                          # M119: as 10km's budget_set checks it
            total = arguments.get('total')
            if isinstance(total, bool) or not isinstance(total, (int, float)) or not math.isfinite(total) or total <= 0:
                return fake.result(rid, {'content': [{'type': 'text', 'text': 'budget.set: argument total: must be a '
                                                                              'number above 0'}], 'isError': True})
            if a.status_writes and a.status and os.path.exists(a.status):
                with _sessions_lock:
                    with open(a.status, encoding='utf-8') as f:
                        st = json.load(f)
                    b = st.get('budget') or {'valid': True, 'error': None, 'source': 'config.json', 'spent': 0,
                                             'unit': 'dollars', 'dollars_not_counted': False}
                    b.update(total=total, valid=True, error=None,
                             percent=round(100 * (b.get('spent') or 0) / total, 1))
                    st['budget'] = b
                    with open(a.status, 'w', encoding='utf-8') as f:
                        json.dump(st, f)
        if name == 'loop.resume':
            a.sessions.resume()
        try:
            out = (a.sessions.write_schedule(a.golden, name, arguments) if name.startswith('schedules.') and
                   a.sessions.path else a.sessions.write_issue(name, arguments, a.golden)
                   if name.startswith('issues.') and (a.sessions.path or name == 'issues.create')
                   else a.sessions.write(name, arguments))
        except Refused as e:
            return fake.result(rid, {'content': [{'type': 'text', 'text': str(e)}], 'isError': True})
        res = {'code': 0, 'stdout': json.dumps({'tool': name, 'arguments': arguments}) if out is None else out,
               'stderr': '', 'secs': 0.01}
        return fake.result(rid, fake.tool_result(res))
    try:
        v = a.sessions.read(name, arguments)
        if name == 'sessions.search':                     # M113: the golden loop's sessions, the
            rows = (read(a.golden, 'loop.live', {}, a.token_file)['sessions']       # file's, and its
                    + [dict(e['row'], closed=bool(e.get('removed')),
                            alive=e['row'].get('alive') if e['row'].get('status') == 'active' and not e.get('removed')
                            else None) for e in a.sessions.entries()]
                    + list(a.sessions.load().get('history') or []))                # closed history
            usage = ([u for e in a.sessions.entries() for u in e.get('usage') or []]
                     + list(a.sessions.load().get('history_usage') or []))
            v = search(rows, arguments, usage)
        elif name == 'host.stats':
            v = host_stats(a.golden, a.sessions.host())
        elif name == 'gates.failures':
            v = gate_failures(a.golden, arguments, a.sessions.load().get('gates') if a.sessions.path else None)
        elif name == 'loop.live':
            v, extra = read(a.golden, name, arguments, a.token_file, issues=a.sessions.issues(),
                            schedules=a.sessions.schedules(a.golden)), v
            if 'launch_backoff' in v:
                v['launch_backoff'] = a.sessions.backoff()
            golden = len(v['sessions'])
            v['sessions'] = v['sessions'] + (extra or [])
            # M43: every session, open and closed, as the fake's sessions.search counts them
            v['counts']['sessions'] = golden + len(a.sessions.entries()) + len(a.sessions.load().get('history') or [])
        elif v is None:
            v = read(a.golden, name, arguments, a.token_file, a.status, a.sessions.issues(),
                     a.sessions.schedules(a.golden))
        fake.result(rid, fake.tool_result(v))
    except Missing as e:
        fake.result(rid, {'content': [{'type': 'text', 'text': f'{name}: no such record: {e}'}],
                          'isError': True})


# Tools whose parameters mtv checks (Loop.tool_params): the 10km after 0.5's, and with --narrow main's (NARROW).
PARAMS = {'gates.failures': ('cycle', 'session', 'offset', 'limit', 'tail_bytes'),
          'issues.update': ('id', 'severity', 'urgent_if', 'assignee_role')}
NARROW = {'gates.failures': ('cycle', 'limit', 'tail_bytes'), 'issues.update': ('id', 'severity')}


def tool_params(a, tool):
    return (NARROW if a.narrow else PARAMS).get(tool, ())


def tool_names(a):
    status = ('status.get',) if a.status else ()       # 10km 0.2's (M114)
    return [t for t in READ + status + (() if a.read_only else WRITE)
            if t not in a.drop and not (V03 and t in SCHEDULE_TOOLS)       # 0.3.x had no schedules
            and not ((V03 or PRE_M118) and t in HEALTH_TOOLS)]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('mcp', nargs='?')                 # `10km mcp`: the command word
    p.add_argument('--golden', required=True)
    p.add_argument('--record')
    p.add_argument('--read-only', action='store_true')
    p.add_argument('--die-file')
    p.add_argument('--token-file')
    p.add_argument('--supported')
    p.add_argument('--drop', action='append', default=[])
    p.add_argument('--sessions')
    p.add_argument('--status')
    p.add_argument('--server-version')
    p.add_argument('--status-gate')
    p.add_argument('--v03', action='store_true')
    p.add_argument('--stopped')
    p.add_argument('--pre-m118', action='store_true')
    p.add_argument('--fail', action='append', default=[])
    p.add_argument('--narrow', action='store_true')
    p.add_argument('--status-writes', action='store_true')
    a = p.parse_args()
    global STATUS_GATE, V03, STOPPED, PRE_M118
    STATUS_GATE = a.status_gate
    STOPPED = a.stopped
    V03 = a.v03
    PRE_M118 = a.pre_m118 or a.v03
    if a.server_version:
        fake.SERVER_INFO = dict(fake.SERVER_INFO, version=a.server_version)
    a.sessions = Sessions(a.sessions)
    record(a.record, {'start': sys.argv[1:], 'env': {
        'keys': sorted(os.environ), 'LOOP_ROOT': os.environ.get('LOOP_ROOT')}})

    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        if 'id' not in message:
            continue
        rid, method, params = message['id'], message.get('method'), message.get('params') or {}
        meta = params.get('_meta') or {}
        if meta.get(fake.META_VERSION) != fake.VERSION:
            fake.error(rid, -32022, 'Unsupported protocol version',
                       {'supported': [fake.VERSION], 'requested': meta.get(fake.META_VERSION)})
        elif method == 'server/discover':
            fake.result(rid, {'supportedVersions': a.supported.split(',') if a.supported else [fake.VERSION],
                              'capabilities': {'tools': {}}, 'instructions': 'fake loop',
                              'ttlMs': 0, 'cacheScope': 'private'})
        elif method == 'tools/list':
            fake.result(rid, {'tools': [{'name': t, 'description': t, 'outputSchema': OBJ,
                                         'inputSchema': {'type': 'object', 'properties': {k: {} for k in tool_params(a, t)}}
                                         if t in PARAMS else OBJ}
                                        for t in tool_names(a)], 'ttlMs': 0, 'cacheScope': 'private'})
        elif method == 'tools/call':
            threading.Thread(target=call, args=(a, rid, params.get('name'), params.get('arguments') or {}),
                             daemon=True).start()
        else:
            fake.error(rid, -32601, f'Method not found: {method}')


if __name__ == '__main__':
    main()
