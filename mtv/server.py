"""HTTP server: static page, JSON API per loop, actions.

    GET  /                          the page
    GET  /static/...                bundled assets (ECharts, fonts)
    GET  /api/loops                 watched loops and their state in one line each
    GET  /api/<loop>/live           small live state, with an ETag (304 when unchanged)
    GET  /api/<loop>/{cycles,issues,cycle,task,issue,audit,audits,session,metrics,timeline,docs,log,status}
    GET  /api/<loop>/worktrees?name=<session>    sessions.worktrees, with explicit limits (M84)
    GET  /api/<loop>/opsession?name=<session>    an operator session's page: state and worktrees
    GET  /api/<loop>/opsessions                  the dashboard's panel of operator sessions
    POST /api/<loop>/action/<name>  run an allowed action, a write tool (when actions are on;
                                    launching a session also needs allow_sessions, spec §4)

Every /api/<loop>/... route is a call of the loop's MCP tools (mtv/loops.py), with
the limits mtv 0.1's page relied on passed explicitly (pages of 50, every audit, a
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
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import __version__
from .actions import Actions, build
from .client import ToolError
from .loops import LoopUnavailable

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')

# The explicit limits of mtv 0.1's data layer (10km's tests/mcpcalls.py MTV_LIMITS).
PAGE = 50                  # cycles and issues: pages of 50, at most 500
PAGE_MAX = 500
AUDITS_LIMIT = 500         # 0.1 listed every audit
TIMELINE_LIMIT = 3000      # 0.1 kept the last 3000 spans
LOG_TAIL = 2_000_000       # 0.1 read the last 2 MB of agent.log
BUCKETS = ('cycle', 'hour', 'day', 'month')
DOCS = ('GOALS', 'PLAN', 'LEARNINGS')
SESSION_NAME = re.compile(r'[A-Za-z0-9._-]+')
OPERATOR_NAME = re.compile(r'operator-(.+)-[^-]+')   # operator-<user>-<suffix> (10km's docs/usage.md)
MAX_COMMITS = 50           # sessions.worktrees' limits, passed explicitly (M84)
MAX_FILES = 200
ISSUES_FOR_SESSION = 50    # open issues naming a session, for its `escalated` state

# An operator session's states (spec §4 "Session page"), as the page words them.
STATE_LABELS = {
    'running': 'running',
    'exited': 'agent exited',
    'active': 'active, no agent from the console',
    'done': 'done, waiting for the Curator',
    'escalated': 'escalated',
    'merged': 'merged',
    'removed': 'removed, with no commits on main (cancelled, or merged with none)',
    'expired': 'expired',
}


def op_state(got, escalations=()):
    """The state of an operator session (spec §4) from sessions.get (M50, M85) and the open
    issues naming it: merged (removed from loop.db, with commits on main), removed (no
    commits), escalated (an open issue names it), done (waiting for the Curator), expired,
    running or exited (its agent's process, `alive`), or active (no agent run through the
    launcher: kind null, alive unknown)."""
    s = got.get('session')
    if s is None:
        return 'merged' if got.get('commits') else 'removed'
    if escalations:
        return 'escalated'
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
    return int(s) if s.lstrip('-').isdigit() else None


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

    def close(self):
        for l in self.loops.values():
            l.close()

    def actions_state(self, loop=None):
        """{enabled, reason, sessions: {enabled, reason}}: whether the page may run actions,
        and whether it may start sessions and agents (allow_sessions, spec §4), with why not."""
        st = self._actions_state(loop)
        st['sessions'] = self.sessions_state(loop, st)
        return st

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
        if c and not ch.get('changed') and c['actions'] == actions:
            return c['body'], c['etag']
        d = loop.call('loop.live')
        d['actions'] = actions
        d['loops'] = [{'id': i, 'name': self.loops[i].name} for i in self.order]
        d['version'] = __version__
        d['exec'] = loop.exec_prefix                               # a container loop's prefix
        body = json.dumps(d, default=str, separators=(',', ':')).encode()
        etag = '"' + hashlib.sha1(body).hexdigest()[:16] + '"'
        with self._lock:
            self._live[loop.id] = {'token': ch.get('token'), 'actions': actions, 'body': body, 'etag': etag}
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
        if path == 'audits':                                         # M49
            return self.get(loop, 'audits.list', {'limit': AUDITS_LIMIT})
        if path in ('cycle', 'audit'):                               # M46
            i = _int(a.get('id'))
            if i is None:
                raise NotFound('not found')
            return self.get(loop, path + 's.get', {'id': i})
        if path in ('task', 'issue'):
            if not a.get('id'):
                raise NotFound('not found')
            return self.get(loop, path + 's.get', {'id': a['id']})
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
        if path == 'status':                                         # M56
            return self.actions.run(loop, build('status', {}))
        if path == 'worktrees':                                      # M84
            name = a.get('name') or ''
            if not SESSION_NAME.fullmatch(name):
                raise NotFound('not found')
            return self.get(loop, 'sessions.worktrees', {'name': name, 'max_commits': MAX_COMMITS,
                                                         'max_files': MAX_FILES})
        if path == 'opsession':
            name = a.get('name') or ''
            if not SESSION_NAME.fullmatch(name):
                raise NotFound('not found')
            return self.op_session(loop, name)
        if path == 'opsessions':
            return self.op_sessions(loop)
        raise NotFound('not found')

    # ---------------------------------------------------------------- operator sessions (spec §4)
    def op_escalations(self, loop, name):
        """Open issues naming the session (issues.list's q: title, description, resolution; M47)."""
        r = self.get(loop, 'issues.list', {'status': 'open', 'q': name, 'offset': 0,
                                           'limit': ISSUES_FOR_SESSION})
        return [{k: i.get(k) for k in ('id', 'type', 'title', 'severity', 'assignee_role')}
                for i in r.get('rows') or []]

    def op_session(self, loop, name, got=None):
        """An operator session's page: its state (op_state), kind (M85), commits once merged
        (M85), the open issues naming it, and its worktrees (M84) while it has them. No 10km
        tool gives the agent's exit code, so `exit_code` is always null."""
        got = got or self.get(loop, 'sessions.get', {'name': name})
        s = got.get('session')
        esc = self.op_escalations(loop, name) if s is not None else []
        state = op_state(got, esc)
        out = {'name': name, 'user': op_user(name), 'role': s.get('role') if s else None,
               'kind': got.get('kind'), 'state': state, 'label': STATE_LABELS[state], 'exit_code': None,
               'alive': s.get('alive') if s else None, 'status': s.get('status') if s else 'removed',
               'created_at': s.get('created_at') if s else None, 'commits': got.get('commits') or [],
               'escalations': esc, 'worktrees': None, 'worktrees_error': None}
        if s is not None and s.get('status') in ('active', 'done'):
            try:
                out['worktrees'] = loop.call('sessions.worktrees', {'name': name, 'max_commits': MAX_COMMITS,
                                                                    'max_files': MAX_FILES})
            except ToolError as e:
                out['worktrees_error'] = str(e)
        return out

    def op_sessions(self, loop):
        """The dashboard's panel: each operator session still in loop.db (active, or done and
        waiting for the Curator) with its user, kind, age, state, commits ahead and
        uncommitted files, summed over its repos."""
        rows = []
        for s in loop.call('loop.live').get('sessions') or []:
            if s.get('role') != 'operator' or s.get('status') not in ('active', 'done'):
                continue
            try:
                d = self.op_session(loop, s['name'])
            except NotFound:
                continue
            w = (d['worktrees'] or {}).get('repos')
            rows.append({k: d[k] for k in ('name', 'user', 'kind', 'state', 'label', 'created_at')}
                        | {'ahead': sum(r.get('ahead') or 0 for r in w) if w is not None else None,
                           'uncommitted': sum(r.get('files_total') or 0 for r in w) if w is not None else None,
                           'worktrees_error': d['worktrees_error']})
        return {'sessions': rows}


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
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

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
            ctype = mimetypes.guess_type(p)[0] or 'application/octet-stream'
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
                    self.end_headers()
                    return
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
            action = build(parts[4], p)
            if not action:
                return self.send(400, {'error': f'unknown command or missing argument: {parts[4]}'})
            st = app.actions_state(loop)
            if action.writes and not st['enabled']:
                return self.send(403, {'error': st['reason'], 'argv': action.argv})
            if action.drives and not st['sessions']['enabled']:      # spec §4: allow_sessions
                return self.send(403, {'error': st['sessions']['reason'], 'argv': action.argv})
            if action.unavailable:
                return self.send(501, {'error': action.unavailable, 'argv': action.argv})
            try:
                r = app.actions.run(loop, action, who=app.operator)
            except LoopUnavailable as e:
                return self.send(503, {'error': str(e), 'unavailable': True, 'argv': action.argv})
            except Exception as e:                      # keep the server up; report the failure
                return self.send(500, {'error': f'{type(e).__name__}: {e}', 'argv': action.argv})
            app.forget(loop)
            self.send(200, r)

    return H


def serve(app, host, port):
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    return httpd
