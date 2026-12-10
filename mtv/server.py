"""HTTP server: static page, JSON API per loop, actions.

    GET  /                          the page
    GET  /static/...                bundled assets (ECharts, xterm.js and its fit addon)
    GET  /api/loops                 watched loops and their state in one line each
    GET  /api/<loop>/live           small live state, with an ETag (304 when unchanged)
    GET  /api/<loop>/{cycles,issues,cycle,task,issue,sessions,session,metrics,timeline,docs,log}
    GET  /api/<loop>/schedules      schedules.list's rows (loops.schedule), or `unsupported` with why
    GET  /api/<loop>/status         status.get's object as `status` (10km 0.2), else status.report's text
    GET  /api/<loop>/gates?pages=N  gates.failures (M120): the latest N * GATES_PAGE (at most GATES_MAX), without logs, with `more`;
                                    ?cycle= or ?session=: those runs, with their logs; or `unsupported` with why
    GET  /api/<loop>/host           host.stats (M121), or `unsupported` with why
    GET  /api/<loop>/worktrees?name=<session>    sessions.worktrees, with explicit limits (M84)
    GET  /api/<loop>/opsession?name=<session>    an operator session's page: state and worktrees
    GET  /api/<loop>/opsessions                  operator sessions' states, for the dashboard's sessions
    GET  /api/<loop>/terminal?name=&offset=&max_bytes=   sessions.terminal_read (M97), 64 KB by default,
                                    at most 1 MB; with replay=1 instead, from the last 1 MB of the log
    POST /api/<loop>/action/<name>  run an allowed action, a write tool (when actions are on;
                                    launching a session, or typing into one, also needs allow_sessions)
    POST /api/<loop>/action/terminal-lease   become the one tab that types into a terminal

Every /api/<loop>/... route is a call of the loop's MCP tools (mtv/loops.py), with
the limits mtv 0.1's page relied on passed explicitly (pages of 50, a
3000-span timeline, a 2 MB agent.log tail, all metrics), so routes return 0.1's
shapes. The live view is rebuilt when loop.changes says the loop changed (M37-M39);
its ETag is a hash of the body. A loop whose server can't be used answers 503
with the reason.

Auth: requests from 127.0.0.1 need no token. Anything else needs
"Authorization: Bearer <token>" (or ?token= for the first page load, which
sets a cookie). With no token configured, only local requests are served,
unless the app is started with open_access (mtv --no-token).
"""
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import __version__
from .actions import BUDGET_ACTIONS, ISSUE_ACTIONS, ISSUE_UPDATE, SCHEDULE_ACTIONS, Actions, build, issue_id
from .client import ToolError
from .loops import (GATES_TOOL, HOST_TOOL, SCHEDULE_TOOLS, SCHEDULE_WRITE_TOOLS, STATUS_TOOL, TERMINAL_TOOLS,
                    LoopUnavailable, schedule)

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')

# The explicit limits of mtv 0.1's data layer (10km's tests/mcpcalls.py MTV_LIMITS).
PAGE = 50                  # cycles and issues: pages of 50, at most 500
PAGE_MAX = 500
TIMELINE_LIMIT = 3000      # 0.1 kept the last 3000 spans
LOG_TAIL = 2_000_000       # 0.1 read the last 2 MB of agent.log
BUCKETS = ('cycle', 'hour', 'day', 'month')
DOCS = ('GOALS', 'PLAN', 'LEARNINGS')
SESSION_NAME = re.compile(r'[A-Za-z0-9._-]+')
OPERATOR_NAME = re.compile(r'operator-(.+)-[^-]+')   # operator-<user>-<suffix> (10km's docs/usage.md)
MAX_COMMITS = 50           # sessions.worktrees' limits, passed explicitly (M84)
MAX_FILES = 200
GATES_PAGE = 20            # gates.failures (M120): the Gate failures page shows this many more at each load more
GATES_LIMIT = 50           # a cycle's or session's latest failed runs (10km caps limit at 200) ...
GATE_TAIL = 2000           # ... with the last 2000 bytes of each log (10km caps tail_bytes at 65536)
GATES_MAX = 200            # 10km's cap on limit: on a 10km without offset or session, the most mtv can see
UPDATE = 'needs a 10km update'
ISSUES_FOR_SESSION = 50    # open issues naming a session, listed on its page
TERM_POLL = 65536          # sessions.terminal_read's max_bytes for the page's polls (M97)
TERM_REPLAY = 1 << 20      # opening the page replays the last 1 MB of terminal.log (spec §4 task B)
TERM_CHUNK = 256 * 1024    # ... in chunks of this size
LEASE_TOKEN = re.compile(r'[A-Za-z0-9_-]{16,64}')   # a tab's proposed lease token
STATUS_FORMATS = (1, 2, 3)  # the `10km status --json` formats the page reads (10km's docs/usage.md):
                            # 1 from 10km 0.2 and 0.3, 2 (R394, other_issues) from 0.4, 3 (R394,
                            # schedules for audits) from the next
LEASE_TTL = 15.0           # seconds a terminal's writer lease lasts unless renewed
XTERM = ('xterm.js', 'xterm.css')    # in static/vendor/, with XTERM-LICENSE and XTERM-NOTICE (README)
FIT = 'addon-fit.js'                 # xterm.js's fit addon, in static/vendor/ with ADDON-FIT-LICENSE
TERMINAL_CMDS = ('session-start-interactive', 'session-restart', 'terminal-write', 'terminal-resize')
LEASED = ('terminal-write', 'terminal-resize')
# Content types of the bundled files, not left to the platform's mimetypes tables.
CTYPES = {'.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html', '.json': 'application/json',
          '.map': 'application/json', '.woff2': 'font/woff2', '.woff': 'font/woff', '.svg': 'image/svg+xml'}

# An operator session's states (spec §4 "Session page"), as the page words them.
STATE_LABELS = {
    'running': 'running',
    'exited': 'agent exited',
    'active': 'active, no agent from the console',
    'done': 'done, waiting for the Curator',
    'merged': 'merged',
    'removed': 'record removed, with no commits on the curated branch',
    'closed': 'closed, with no commits on the curated branch',
    'cancelled': 'cancelled',
    'expired': 'expired',
}


def op_state(got):
    """The state of an operator session (spec §4), from its own record only, sessions.get's
    (M50, M85, M111): cancelled (`session cancel`; never merged, even with commits on a curated
    branch), merged (closed, or its record removed, with commits on a curated branch), closed
    or removed (no such commits; removed: the operator deleted its record), expired, done (waiting for
    the Curator), running or exited (its agent's process, `alive`), or active (no agent run
    through the launcher: kind null, alive unknown). Open issues naming the session, of any
    type, escalations included, don't change its state: its page lists them."""
    s = got.get('session')
    if got.get('cancelled') is True or (s or {}).get('status') == 'cancelled':
        return 'cancelled'
    if s is None:
        return 'merged' if got.get('commits') else 'removed'
    if s.get('closed'):
        if got.get('commits'):
            return 'merged'
        return 'expired' if s.get('status') == 'expired' else 'closed'
    if s.get('status') in ('done', 'expired'):
        return s['status']
    if s.get('alive') is True:
        return 'running'
    if s.get('alive') is False:
        return 'exited'
    return 'active'


def op_user(name):
    m = OPERATOR_NAME.fullmatch(name or '')
    return m.group(1) if m else None


class NotFound(Exception):
    """The record doesn't exist (the tool's isError for an unknown id, M46)."""


def _int(v):
    s = str(v if v is not None else '').strip()
    if not s.lstrip('-').isdigit():
        return None
    try:
        return int(s)
    except ValueError:  # isdigit() also accepts digits int() refuses, such as '²'
        return None


def _num(v):
    try:
        return float(v) if v not in (None, '') else None
    except ValueError:
        return None


def _page(a):
    """offset and limit as 0.1 read them: bad values give 0 and 50; limit 1..500."""
    off, lim = _int(a.get('offset') or 0), _int(a.get('limit') or PAGE)
    if off is None or lim is None:
        return 0, PAGE
    return max(0, off), min(PAGE_MAX, max(1, lim))


# The actions-state key of each optional action and its tool (the page reads S.actions.severity, .create,
# .budget): a loop whose server lacks the tool has that action off, with the reason, and keeps the others.
OPTIONAL_STATE = {'issue-severity': 'severity', 'issue-update': 'update', 'issue-create': 'create',
                  'budget-set': 'budget'}
OPTIONAL_TOOLS = dict(ISSUE_ACTIONS, **BUDGET_ACTIONS)


class App:
    """loops: mtv.loops.Loop objects. actions: an actions.Actions (default: one
    logging to cfg['state_dir'])."""

    def __init__(self, cfg, loops, actions=None, token=None, open_access=False):
        self.cfg = cfg
        self.loops = {l.id: l for l in loops}
        self.order = [l.id for l in loops]
        self.actions = actions or Actions(cfg.get('state_dir') or '.')
        self.token = token or None
        self.open_access = bool(open_access)
        self.allow = bool(cfg.get('allow_actions'))
        self.allow_sessions = bool(cfg.get('allow_sessions'))
        self.read_only = bool(cfg.get('read_only'))
        self.operator = cfg.get('operator') or ''
        self._live = {}
        self._lock = threading.Lock()
        self._leases = {}          # (loop id, session) -> {token, at, opened}: the tab that types

    def close(self):
        for l in self.loops.values():
            l.close()

    def actions_state(self, loop=None):
        """{enabled, reason, sessions: {enabled, reason}}: whether the page may run actions,
        and whether it may start sessions and agents (allow_sessions, spec §4), with why not."""
        st = self._actions_state(loop)
        st['sessions'] = self.sessions_state(loop, st)
        st['terminal'] = self.terminal_state(loop, st['sessions'])
        st['schedules'] = self.schedules_state(loop, st)
        for cmd, tool in OPTIONAL_TOOLS.items():         # M117, issues.create, M119: st['severity'], ['create'], ['budget']
            st[OPTIONAL_STATE[cmd]] = self.optional_state(loop, st, (tool,))
        st['update']['fields'] = self.update_fields(loop) if st['update']['enabled'] else []
        return st

    def update_fields(self, loop):
        """What the issue page's record may change: issues.update's parameters among ISSUE_UPDATE (severity
        alone on a 10km before urgent_if and assignee_role)."""
        params = loop.tool_params('issues.update') if loop is not None else set()
        return [k for k in ISSUE_UPDATE if k in params] or ['severity']

    def features(self, loop):
        """{gates, host}: whether the loop's server has gates.failures (M120) and host.stats (M121);
        the page shows the Gate failures link and the host monitor only then."""
        return {'gates': loop.has_tool(GATES_TOOL), 'host': loop.has_tool(HOST_TOOL)}

    def optional_state(self, loop, st, tools):
        """{enabled, reason}: whether the page may use optional write tools (actions on, and the
        loop's server has them; a server without them keeps every other action)."""
        if not st['enabled']:
            return {'enabled': False, 'reason': st['reason']}
        missing = loop.missing_write_tools(tools) if loop is not None else None
        if missing:
            return {'enabled': False, 'reason': f"The loop's MCP server lacks {', '.join(missing)}: "
                                                'it needs a 10km update.'}
        return {'enabled': True, 'reason': ''}

    def schedules_state(self, loop, st):
        """{enabled, reason}: whether the Schedules page may run schedules now and change their
        times, timezone, time-out and enabled (actions on, and the loop's server has the schedule
        write tools, M116; a server without them keeps every other action)."""
        return self.optional_state(loop, st, SCHEDULE_WRITE_TOOLS)

    def terminal_state(self, loop, sessions):
        """{enabled, reason, xterm, fit}: whether the page may start interactive sessions and
        type into their terminals (allow_sessions and the loop's terminal tools, M96-M100),
        whether xterm.js is bundled (else the terminal is shown as plain text, read-only), and
        whether its fit addon is (else the page estimates the terminal's size itself)."""
        vendor = lambda f: os.path.isfile(os.path.join(STATIC, 'vendor', f))
        files = {'xterm': all(vendor(f) for f in XTERM), 'fit': vendor(FIT)}
        if not sessions['enabled']:
            return {'enabled': False, 'reason': sessions['reason'], **files}
        missing = loop.missing_write_tools(TERMINAL_TOOLS) if loop is not None else None
        if missing:
            return {'enabled': False, 'reason': f"The loop's MCP server lacks {', '.join(missing)}: "
                                                'it needs a 10km update.', **files}
        return {'enabled': True, 'reason': '', **files}

    def sessions_state(self, loop, st):
        if not st['enabled']:
            return {'enabled': False, 'reason': st['reason']}
        if not self.allow_sessions:
            return {'enabled': False, 'reason': 'Starting sessions is off: start mtv with --allow-sessions '
                                                '(and --allow-actions) to launch operator sessions.'}
        missing = loop.missing_session_tools() if loop is not None else None
        if missing:
            return {'enabled': False, 'reason': f"The loop's MCP server lacks {', '.join(missing)}: "
                                                'it needs a 10km update.'}
        return {'enabled': True, 'reason': ''}

    def _actions_state(self, loop=None):
        if self.read_only:
            return {'enabled': False, 'reason': 'Read-only: mtv was started with --read-only, and so are '
                                                "the loops' servers."}
        if not self.allow:
            return {'enabled': False, 'reason': 'Read-only: start mtv with --allow-actions to enable actions.'}
        missing = loop.missing_write_tools() if loop is not None else None
        if missing:
            return {'enabled': False, 'reason': f"The loop's MCP server lacks {', '.join(missing)}: "
                                                'it needs a 10km update.'}
        return {'enabled': True, 'reason': ''}

    def live(self, loop):
        """Cached live JSON body and ETag; rebuilt when loop.changes says the loop changed
        (its token covers loop.db, usage.jsonl, dispatch.json and a 15 s time bucket, M38)."""
        with self._lock:
            c = self._live.get(loop.id)
        ch = loop.call('loop.changes', {'since': c['token']} if c else {})
        actions = self.actions_state(loop)
        features = self.features(loop)
        tenkm = loop.version()
        if (c and not ch.get('changed') and c['actions'] == actions and c['features'] == features
                and c['tenkm'] == tenkm):
            return c['body'], c['etag']
        d = loop.call('loop.live')
        d['actions'] = actions
        d['features'] = features
        d['loops'] = [{'id': i, 'name': self.loops[i].name} for i in self.order]
        d['version'] = __version__                                 # mtv's
        d['tenkm'] = tenkm                                         # the loop's 10km: {version, commit} or null
        d['exec'] = loop.exec_prefix                               # a container loop's prefix
        body = json.dumps(d, default=str, separators=(',', ':')).encode()
        etag = '"' + hashlib.sha1(body).hexdigest()[:16] + '"'
        with self._lock:
            self._live[loop.id] = {'token': ch.get('token'), 'actions': actions, 'features': features, 'tenkm': tenkm,
                                   'body': body, 'etag': etag}
        return body, etag

    def forget(self, loop):
        with self._lock:
            self._live.pop(loop.id, None)

    def summary(self):
        out = []
        for i in self.order:
            l = self.loops[i]
            e = {'id': i, 'name': l.name, 'root': l.root, 'exec': l.exec_prefix}
            try:
                live = l.call('loop.live')
                lp = live.get('loop') or {}
                e.update({k: lp.get(k) for k in ('current_cycle', 'phase', 'stopped', 'reason')})
                e['escalations'] = sum(1 for x in live.get('escalations') or []
                                       if x.get('assignee_role') == 'operator' and x.get('status') == 'open')
                v, ok, missing = l.call('loop.schema')
                e['schema'] = {'version': v, 'supported': ok, 'missing': missing}
                e['tenkm'] = l.version()
            except (LoopUnavailable, ToolError) as ex:
                e['error'] = str(ex)
            out.append(e)
        return out

    # ---------------------------------------------------------------- routes
    def get(self, loop, tool, arguments=None):
        """A read tool's result; NotFound for its isError (an unknown record)."""
        try:
            return loop.call(tool, arguments or {})
        except ToolError as e:
            raise NotFound(str(e))

    def route(self, loop, path, a):
        """The JSON for GET /api/<loop>/<path>?<a>; NotFound for a 404."""
        if path == 'cycles':                                         # M45, M48
            off, lim = _page(a)
            args = {'offset': off, 'limit': lim}
            if a.get('q'):
                args['q'] = a['q']
            return self.get(loop, 'cycles.list', args)
        if path == 'issues':                                         # M47, M48
            off, lim = _page(a)
            args = {'offset': off, 'limit': lim}
            for k in ('type', 'status', 'severity', 'assignee_role', 'assigner_role', 'q'):
                if a.get(k):
                    args[k] = a[k]
            return self.get(loop, 'issues.list', args)
        if path == 'schedules':                                      # M115
            if not loop.has_tool(SCHEDULE_TOOLS[0]):
                return {'rows': [], 'unsupported': "This loop's 10km has no schedules (schedules.list): it "
                                                   'needs a 10km update.'}
            return {'rows': [schedule(r) for r in self.get(loop, 'schedules.list').get('rows') or []]}
        if path == 'cycle':                                          # M46
            i = _int(a.get('id'))
            if i is None:
                raise NotFound('not found')
            return self.get(loop, 'cycles.get', {'id': i})
        if path == 'issue':                                          # M46; R409: an integer
            i = issue_id(a.get('id'))
            if i is None:
                raise NotFound('not found')
            return self.get(loop, 'issues.get', {'id': i})
        if path == 'task':
            if not a.get('id'):
                raise NotFound('not found')
            return self.get(loop, 'tasks.get', {'id': a['id']})
        if path == 'sessions':                                       # M113: the History page
            off, lim = _page(a)
            args = {'offset': off, 'limit': lim}
            for k in ('role', 'status', 'q'):                        # role: any (a schedule's name)
                if a.get(k):
                    args[k] = a[k]
            if a.get('closed') in ('true', 'false'):
                args['closed'] = a['closed'] == 'true'
            if _int(a.get('cycle')) is not None:
                args['cycle'] = _int(a.get('cycle'))
            return self.get(loop, 'sessions.search', args)
        if path == 'session':                                        # M50
            if not a.get('name'):
                raise NotFound('not found')
            return self.get(loop, 'sessions.get', {'name': a['name']})
        if path == 'metrics':                                        # M53: 0.1 gave all data, so from=0
            by = a.get('by') if a.get('by') in BUCKETS else 'cycle'
            args = {'by': by, 'from': _num(a.get('from')) or 0}
            if _num(a.get('to')) is not None:
                args['to'] = _num(a.get('to'))
            return self.get(loop, 'metrics.buckets', args)
        if path == 'timeline':                                       # M52
            args = {'from': _num(a.get('from')) or 0, 'limit': TIMELINE_LIMIT}
            if _num(a.get('to')):
                args['to'] = _num(a.get('to'))
            return self.get(loop, 'sessions.timeline', args)
        if path == 'docs':                                           # M54
            return {n: self.get(loop, 'docs.get', {'name': n}) for n in DOCS}
        if path == 'log':                                            # M51
            name = a.get('session') or ''
            if not SESSION_NAME.fullmatch(name):
                return {'exists': False, 'events': []}
            return self.get(loop, 'sessions.log', {'name': name, 'tail_bytes': LOG_TAIL})
        if path == 'status':                                         # M114, else M56
            return self.status(loop)
        if path == 'gates':                                          # M120
            if not loop.has_tool(GATES_TOOL):
                return {'rows': [], 'unsupported': f"This loop's 10km has no gate failures ({GATES_TOOL}): it {UPDATE}."}
            return self.gates(loop, a)
        if path == 'host':                                           # M121
            if not loop.has_tool(HOST_TOOL):
                return {'unsupported': f"This loop's 10km has no host monitor ({HOST_TOOL}): it {UPDATE}."}
            return self.health(loop, HOST_TOOL, {})
        if path == 'worktrees':                                      # M84
            name = a.get('name') or ''
            if not SESSION_NAME.fullmatch(name):
                raise NotFound('not found')
            return self.get(loop, 'sessions.worktrees', {'name': name, 'max_commits': MAX_COMMITS,
                                                         'max_files': MAX_FILES})
        if path == 'terminal':                                       # M97
            name = a.get('name') or ''
            if not SESSION_NAME.fullmatch(name):
                raise NotFound('not found')
            if a.get('replay'):
                return self.terminal_replay(loop, name)
            off, mb = _int(a.get('offset')), _int(a.get('max_bytes'))
            off = off if off is not None and off >= 0 else 0
            mb = min(TERM_REPLAY, max(1, mb)) if mb is not None else TERM_POLL
            return self.get(loop, 'sessions.terminal_read', {'name': name, 'offset': off, 'max_bytes': mb})
        if path == 'opsession':
            name = a.get('name') or ''
            if not SESSION_NAME.fullmatch(name):
                raise NotFound('not found')
            return self.op_session(loop, name)
        if path == 'opsessions':
            return self.op_sessions(loop)
        raise NotFound('not found')

    def gates(self, loop, a):
        """gates.failures for the page: with `cycle` or `session`, that one's latest GATES_LIMIT runs with their
        logs; else the latest `pages` * GATES_PAGE runs, at most GATES_MAX, without logs, in one call (so a run
        failing between two loads more can't show twice), and `more` when there are earlier ones within GATES_MAX.
        gates.failures' `offset` isn't used: the list reaches back GATES_MAX runs. On a 10km whose gates.failures
        lacks `session`, a session's runs are found among the latest GATES_MAX."""
        params = loop.tool_params(GATES_TOOL)
        cycle, session = _int(a.get('cycle')), a.get('session') or ''
        if session and not SESSION_NAME.fullmatch(session):
            return {'rows': []}
        if cycle is not None or session:
            args = {'limit': GATES_LIMIT, 'tail_bytes': GATE_TAIL}
            if cycle is not None:
                args['cycle'] = cycle
            if session and 'session' in params:
                args['session'] = session
            elif session:
                args['limit'] = GATES_MAX
            r = self.health(loop, GATES_TOOL, args)
            if session and 'session' not in params and 'rows' in r:
                r['rows'] = [x for x in r['rows'] if x.get('session') == session][:GATES_LIMIT]
            return r
        want = min(GATES_MAX, max(1, _int(a.get('pages')) or 1) * GATES_PAGE)
        r = self.health(loop, GATES_TOOL, {'limit': min(GATES_MAX, want + 1), 'tail_bytes': 0})
        if 'rows' not in r:
            return r
        rows = r['rows']
        return {'rows': [{k: v for k, v in x.items() if k not in ('log_tail', 'log_truncated')} for x in rows[:want]],
                'more': len(rows) > want}

    def health(self, loop, tool, args):
        """gates.failures or host.stats; their failure (isError: say, a sysctl that timed out) as
        `error` with its reason, for the page to show, not a 404."""
        try:
            return loop.call(tool, args)
        except ToolError as e:
            return {'error': str(e)}

    def status(self, loop):
        """The status view's report: from status.get (10km 0.2, M114) as `status`, the object
        `10km status --json` prints, when the loop's server lists it and its `format` is one
        mtv reads (STATUS_FORMATS); else status.report's text (M56) as `out`, mtv 0.1's
        {code, out, err, argv}, with `note` saying why when status.get was there."""
        note = None
        if loop.has_tool(STATUS_TOOL):
            argv = ['10km', 'status', '--json']
            try:
                data = loop.status()
            except ToolError as e:
                return {'code': None, 'status': None, 'out': '', 'err': str(e), 'argv': argv}
            if isinstance(data, dict) and data.get('format') in STATUS_FORMATS:
                return {'code': 0, 'status': data, 'out': '', 'err': '', 'argv': argv}
            fmt = data.get('format') if isinstance(data, dict) else None
            note = (f"This loop's 10km gives its status as format {fmt}, which this mtv doesn't read: "
                    'showing the text report. Update mtv to see it as a page.')
        r = self.actions.run(loop, build('status', {}))
        if note:
            r['note'] = note
        return r

    # ---------------------------------------------------------------- terminals (spec §4 task B)
    def terminal_replay(self, loop, name):
        """The first chunk of the last TERM_REPLAY bytes of terminal.log, with `start`, the
        offset it starts at. terminal_read doesn't give the log's size, so it is found with
        one-byte reads: doubling past TERM_REPLAY, then halving."""
        read = lambda off, n: self.get(loop, 'sessions.terminal_read', {'name': name, 'offset': off, 'max_bytes': n})
        has = lambda off: bool(read(off, 1).get('data'))      # the log is longer than off bytes
        start = 0
        if has(TERM_REPLAY):
            lo, hi = TERM_REPLAY, TERM_REPLAY * 2              # has(lo), and not has(hi) once found
            while has(hi):
                lo, hi = hi, hi * 2
            while hi - lo > 1:
                mid = (lo + hi) // 2
                lo, hi = (mid, hi) if has(mid) else (lo, mid)
            start = hi - TERM_REPLAY                           # hi: the log's size
        r = read(start, TERM_CHUNK)
        r['start'] = start
        return r

    def lease(self, loop, name, token, take):
        """The writer lease of a session's terminal: renewed for its holder; granted when no
        tab holds it (or the holder stopped renewing it for LEASE_TTL), or when `take` (take
        over), with the token the tab proposes (so a reply it never got can't lock it out)
        or else a new one. None when another tab holds it. A take-over is logged."""
        now, key = time.monotonic(), (loop.id, name)
        with self._lock:
            cur = self._leases.get(key)
            if cur and token and hmac.compare_digest(cur['token'], str(token)):
                cur['at'] = now
                return {'lease': cur['token'], 'writer': True}
            if cur and now - cur['at'] <= LEASE_TTL and not take:
                return None
            proposed = str(token) if token and LEASE_TOKEN.fullmatch(str(token)) else None
            new = self._leases[key] = {'token': proposed or secrets.token_urlsafe(18), 'at': now,
                                       'opened': bool(take)}
        if take:
            self.actions.opened(loop, self.operator, name, 'take over')
        return {'lease': new['token'], 'writer': True}

    def holds(self, loop, name, token):
        """Whether `token` is the session's current lease (renewing it); False otherwise."""
        with self._lock:
            cur = self._leases.get((loop.id, name))
            if not cur or not token or not hmac.compare_digest(cur['token'], str(token)):
                return False
            cur['at'] = time.monotonic()
            return True

    def first_write(self, loop, name, token):
        """Log the terminal as opened at the first write under a lease (not a take-over's)."""
        with self._lock:
            cur = self._leases.get((loop.id, name))
            if not cur or cur['token'] != token or cur['opened']:
                return
            cur['opened'] = True
        self.actions.opened(loop, self.operator, name, 'first write')

    # ---------------------------------------------------------------- operator sessions (spec §4)
    def op_escalations(self, loop, name):
        """Open issues naming the session, of any type (issues.list's q: title, description,
        resolution; M47), for its page's list; they don't change its state (op_state)."""
        r = self.get(loop, 'issues.list', {'status': 'open', 'q': name, 'offset': 0,
                                           'limit': ISSUES_FOR_SESSION})
        return [{k: i.get(k) for k in ('id', 'type', 'title', 'severity', 'assignee_role')}
                for i in r.get('rows') or []]

    def op_session(self, loop, name, got=None, issues=True):
        """An operator session's page: its state (op_state), kind (M85), commits once merged
        (M85), the open issues naming it (`escalations`, of any type), and its worktrees (M84) while it has them. Its
        `alive` is sessions.get's; for a done interactive session false once its exit code is
        recorded, true when terminal_read says so, else null (unknown).
        `exit_code` is sessions.get's (M110), for one-shot and interactive sessions alike:
        null while the agent runs or when unknown; a 10km older than M110 doesn't give it, and
        then an interactive session's is terminal_read's `code` (M97, read with max_bytes 0).
        A cancelled session (M111) adds `cancelled_at` and `branches`, each repo's kept
        branch with its last commit; its user is the record's."""
        got = got or self.get(loop, 'sessions.get', {'name': name})
        s = got.get('session')
        cancelled = got.get('cancelled') is True
        esc = (self.op_escalations(loop, name)                    # the page lists them; the
               if issues and s is not None and not s.get('closed') else [])   # dashboard doesn't
        state = op_state(got)
        code = got.get('exit_code') if isinstance(got.get('exit_code'), int) else None
        if ('exit_code' not in got and got.get('kind') == 'interactive' and s is not None
                and s.get('status') in ('active', 'done')):
            try:
                code = loop.call('sessions.terminal_read', {'name': name, 'offset': 0, 'max_bytes': 0}).get('code')
            except ToolError:
                code = None
        if code is not None and state == 'running':        # the exit is recorded before the process is gone
            state = 'exited'
        alive = (s.get('alive') if code is None else False) if s else None
        if (alive is None and code is None and got.get('kind') == 'interactive' and s is not None
                and s.get('status') == 'done' and not s.get('closed')):
            # sessions.get gives alive for active sessions only, and a 10km's terminal_read may say
            # false for any session that isn't active; a done one's agent may still be at its prompt
            # (it marks the session done, then reports). Only a recorded exit code (M97) shows it is
            # gone; else alive is true when terminal_read says so, unknown (null) otherwise.
            try:
                t = loop.call('sessions.terminal_read', {'name': name, 'offset': 0, 'max_bytes': 0})
                code = t.get('code') if isinstance(t.get('code'), int) else None
                alive = False if code is not None else True if t.get('alive') is True else None
            except ToolError:
                pass
        label = STATE_LABELS[state] + (f' {code}' if state == 'exited' and code is not None else '')
        out = {'name': name, 'user': (got.get('user') if cancelled else None) or op_user(name),
               'role': s.get('role') if s else None,
               'kind': got.get('kind'), 'state': state, 'label': label, 'exit_code': code,
               'alive': alive,
               'status': s.get('status') if s else 'cancelled' if cancelled else 'removed',
               'closed': bool(s.get('closed')) if s else True,
               'started_at': s.get('started_at') if s else None, 'ended_at': s.get('ended_at') if s else None,
               'commits': got.get('commits') or [],
               'cancelled': cancelled, 'cancelled_at': got.get('cancelled_at') if cancelled else None,
               'branches': (got.get('branches') or []) if cancelled else [],
               'escalations': esc, 'worktrees': None, 'worktrees_error': None}
        if s is not None and not s.get('closed') and s.get('status') in ('active', 'done'):
            try:
                out['worktrees'] = loop.call('sessions.worktrees', {'name': name, 'max_commits': MAX_COMMITS,
                                                                    'max_files': MAX_FILES})
            except ToolError as e:
                out['worktrees_error'] = str(e)
        return out

    def op_sessions(self, loop):
        """For the operator sessions' rows of the dashboard's sessions table: each operator
        session still in loop.db (active, or done and waiting for the Curator) with its user,
        kind, status, start and end (for its duration), state, commits ahead and uncommitted
        files, summed over its repos."""
        rows = []
        for s in loop.call('loop.live').get('sessions') or []:
            if s.get('role') != 'operator' or s.get('status') not in ('active', 'done'):
                continue
            try:
                d = self.op_session(loop, s['name'], issues=False)
            except NotFound:
                continue
            w = (d['worktrees'] or {}).get('repos')
            rows.append({k: d[k] for k in ('name', 'user', 'kind', 'state', 'label', 'exit_code', 'status',
                                                 'started_at', 'ended_at')}
                        | {'ahead': sum(r.get('ahead') or 0 for r in w) if w is not None else None,
                           'uncommitted': sum(r.get('files_total') or 0 for r in w) if w is not None else None,
                           'worktrees_error': d['worktrees_error']})
        return {'sessions': rows}


# A browser that closes a connection mid-reply (a reload, a closed tab, a poll it gave up on)
# is not a failure: one line on stderr, at most one a minute, with how many since.
DISCONNECTS = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


class Disconnects:
    def __init__(self, every=60.0, clock=time.monotonic, out=None):
        self.every, self.clock, self.out = every, clock, out
        self.lock = threading.Lock()
        self.last = None
        self.quiet = 0

    def note(self, addr, e):
        with self.lock:
            now = self.clock()
            if self.last is not None and now - self.last < self.every:
                self.quiet += 1
                return
            more = f" ({self.quiet} more since the last)" if self.quiet else ""
            self.last, self.quiet = now, 0
        print(f"mtv: {addr[0] if addr else 'a client'} closed the connection ({type(e).__name__}){more}",
              file=self.out or sys.stderr, flush=True)


DISCONNECT_LOG = Disconnects()


def make_handler(app):
    class H(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        server_version = f'mtv/{__version__}'

        def log_message(self, *a):
            pass

        # ------------------------------------------------------------ helpers
        def send(self, code, body, ctype='application/json', etag=None, extra=None):
            if not isinstance(body, bytes):
                body = (json.dumps(body, default=str, separators=(',', ':')) if ctype == 'application/json'
                        else body).encode()
            self.send_response(code)
            self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith(('text/', 'application/j')) else ''))
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('X-Content-Type-Options', 'nosniff')
            if etag:
                self.send_header('ETag', etag)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header('Content-Length', str(len(body)))
            self.flush(None if self.command == 'HEAD' else body)

        def flush(self, body=None):
            """End the headers and write body; a browser that has gone away (a reload, a
            closed tab) is one line on stderr, not an error, and the connection is closed."""
            try:
                self.end_headers()
                if body:
                    self.wfile.write(body)
            except DISCONNECTS as e:
                self.close_connection = True
                DISCONNECT_LOG.note(self.client_address, e)

        def local(self):
            return self.client_address[0] in ('127.0.0.1', '::1', '::ffff:127.0.0.1')

        def authed(self, q):
            if app.open_access:
                return True
            if self.local() and not app.token:
                return True
            if not app.token:
                return False
            got = ''
            h = self.headers.get('Authorization', '')
            if h.startswith('Bearer '):
                got = h[7:].strip()
            if not got:
                for part in (self.headers.get('Cookie') or '').split(';'):
                    k, _, v = part.strip().partition('=')
                    if k == 'mtv_token':
                        got = v
            got = got or q.get('token', '')
            return bool(got) and hmac.compare_digest(got, app.token)

        def same_origin(self):
            o = self.headers.get('Origin')
            if o is None:
                return True
            host = self.headers.get('Host', '')
            return urlparse(o).netloc == host

        # ------------------------------------------------------------ GET
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            u = urlparse(self.path)
            a = {k: v[0] for k, v in parse_qs(u.query).items()}
            if not self.authed(a):
                return self.send(401, {'error': 'unauthorized: pass a token'})
            extra = {}
            if a.get('token') and app.token and hmac.compare_digest(a['token'], app.token):
                extra['Set-Cookie'] = f'mtv_token={app.token}; HttpOnly; SameSite=Strict; Path=/'
            try:
                if u.path in ('/', '/index.html'):
                    with open(os.path.join(STATIC, 'index.html'), 'rb') as f:
                        return self.send(200, f.read(), 'text/html', extra=extra)
                if u.path.startswith('/static/'):
                    return self.static(u.path[len('/static/'):])
                if u.path == '/api/loops':
                    return self.send(200, {'version': __version__, 'loops': app.summary(), 'actions': app.actions_state()})
                parts = u.path.split('/')
                if len(parts) >= 4 and parts[1] == 'api':
                    loop = app.loops.get(parts[2])
                    if not loop:
                        return self.send(404, {'error': f'no loop {parts[2]!r}'})
                    return self.api(loop, '/'.join(parts[3:]), a)
                self.send(404, {'error': 'not found'})
            except LoopUnavailable as e:
                self.send(503, {'error': str(e), 'unavailable': True})
            except Exception as e:                      # keep the server up; report the failure
                self.send(500, {'error': f'{type(e).__name__}: {e}'})

        def static(self, rel):
            p = os.path.normpath(os.path.join(STATIC, rel))
            if not p.startswith(STATIC + os.sep) or not os.path.isfile(p):
                return self.send(404, {'error': 'not found'})
            ctype = (CTYPES.get(os.path.splitext(p)[1].lower()) or mimetypes.guess_type(p)[0]
                     or ('text/plain' if os.path.basename(p).endswith(('LICENSE', 'NOTICE')) else None)
                     or 'application/octet-stream')
            with open(p, 'rb') as f:
                body = f.read()
            self.send(200, body, ctype, extra={'Cache-Control': 'public, max-age=86400'})

        def api(self, loop, path, a):
            if path == 'live':
                body, etag = app.live(loop)
                if self.headers.get('If-None-Match') == etag:
                    self.send_response(304)
                    self.send_header('ETag', etag)
                    self.send_header('Content-Length', '0')
                    return self.flush()
                return self.send(200, body, etag=etag)
            try:
                r = app.route(loop, path, a)
            except NotFound:
                return self.send(404, {'error': 'not found'})
            return self.send(200, r)

        # ------------------------------------------------------------ POST
        def do_POST(self):
            u = urlparse(self.path)
            a = {k: v[0] for k, v in parse_qs(u.query).items()}
            if not self.authed(a):
                return self.send(401, {'error': 'unauthorized: pass a token'})
            if not self.same_origin():
                return self.send(403, {'error': 'cross-origin request refused'})
            parts = u.path.split('/')
            if len(parts) != 5 or parts[1] != 'api' or parts[3] != 'action':
                return self.send(404, {'error': 'not found'})
            loop = app.loops.get(parts[2])
            if not loop:
                return self.send(404, {'error': f'no loop {parts[2]!r}'})
            try:
                n = int(self.headers.get('Content-Length') or 0)
                p = json.loads(self.rfile.read(min(n, 1_000_000)) or b'{}')
                if not isinstance(p, dict):
                    raise ValueError
            except ValueError:
                return self.send(400, {'error': 'bad json'})
            p['operator'] = app.operator
            if parts[4] == 'terminal-lease':
                return self.terminal_lease(loop, p)
            action = build(parts[4], p)
            if not action:
                return self.send(400, {'error': f'unknown command or missing argument: {parts[4]}'})
            st = app.actions_state(loop)
            if action.writes and not st['enabled']:
                return self.send(403, {'error': st['reason'], 'argv': action.argv})
            if action.drives and not st['sessions']['enabled']:      # spec §4: allow_sessions
                return self.send(403, {'error': st['sessions']['reason'], 'argv': action.argv})
            if action.cmd in SCHEDULE_ACTIONS:                       # M116
                if not st['schedules']['enabled']:
                    return self.send(403, {'error': st['schedules']['reason'], 'argv': action.argv})
            if action.cmd in OPTIONAL_TOOLS and not st[OPTIONAL_STATE[action.cmd]]['enabled']:
                return self.send(403, {'error': st[OPTIONAL_STATE[action.cmd]]['reason'], 'argv': action.argv})
            extra = sorted(set(action.arguments) - {'id'} - set(st['update']['fields'])) if action.cmd == 'issue-update' else []
            if extra:                                       # a 10km whose issues.update takes severity only
                return self.send(403, {'error': f"The loop's issues.update doesn't take {', '.join(extra)}: it needs a "
                                                '10km update.', 'argv': action.argv})
            if action.cmd in TERMINAL_CMDS and not st['terminal']['enabled']:
                return self.send(403, {'error': st['terminal']['reason'], 'argv': action.argv})
            if action.cmd in LEASED and not app.holds(loop, p.get('name'), p.get('lease')):
                return self.send(409, {'error': 'Another tab is typing into this terminal: take over to type '
                                                'here.', 'writer': False, 'argv': action.argv})
            if action.unavailable:
                return self.send(501, {'error': action.unavailable, 'argv': action.argv})
            try:
                r = app.actions.run(loop, action, who=app.operator)
            except LoopUnavailable as e:
                return self.send(503, {'error': str(e), 'unavailable': True, 'argv': action.argv})
            except Exception as e:                      # keep the server up; report the failure
                return self.send(500, {'error': f'{type(e).__name__}: {e}', 'argv': action.argv})
            if action.cmd == 'terminal-write' and r.get('code') == 0:
                app.first_write(loop, p['name'], p.get('lease'))
            if action.cmd not in LEASED:                # typing changes no loop state
                app.forget(loop)
            self.send(200, r)

        def terminal_lease(self, loop, p):
            """{name, lease?, take?} -> {lease, writer: true}, or {lease: null, writer: false} while
            another tab holds it (a write without the lease is the 409).
            A drives action: refused (403) as typing is."""
            name = str(p.get('name') or '')
            if not SESSION_NAME.fullmatch(name):
                return self.send(400, {'error': 'missing argument: name'})
            st = app.actions_state(loop)
            if not st['enabled']:
                return self.send(403, {'error': st['reason']})
            for part in ('sessions', 'terminal'):
                if not st[part]['enabled']:
                    return self.send(403, {'error': st[part]['reason']})
            r = app.lease(loop, name, p.get('lease'), bool(p.get('take')))
            if r is None:                               # an answer, not a failure: read-only tabs ask every 5 s
                return self.send(200, {'lease': None, 'writer': False,
                                       'reason': 'Another tab is typing into this terminal.'})
            self.send(200, r)

    return H


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        e = sys.exc_info()[1]
        if isinstance(e, DISCONNECTS):                  # e.g. reading the next request: one line
            return DISCONNECT_LOG.note(client_address, e)
        super().handle_error(request, client_address)


def serve(app, host, port):
    httpd = Server((host, port), make_handler(app))
    httpd.daemon_threads = True
    return httpd
