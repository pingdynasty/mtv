"""Actions: the page's commands, each a call of one of the loop's MCP tools.

Each action is a write tool of the loop's `10km mcp` (M58-M60, M62-M65), run under the
server's identity (mtv starts it with LOOP_SESSION unset: the operator, M29), so
msm's and 10km's own checks apply. `status` is the read tool status.report. mtv
passes its `operator` setting to issues.answer and issues.resolve, and the issue's id as an
integer (10km after 0.3, R409), or as the string it is on a 10km 0.3.x loop; 10km appends
the note to the resolution (M60), mtv doesn't. Every write-tool call is appended
to an action log in mtv's state directory (`actions.jsonl`, the fields of mtv
0.1: at, loop, root, operator, argv, code, secs, err), `argv` being the command
the tool runs.

Operator sessions (spec §4): `session-start` is sessions.start_one_shot(user,
message) (M89), the message required (the console has no session without an
agent); `session-stop` and `session-cancel` are sessions.stop_agent and
sessions.cancel (M83). An action that starts a session or an agent, or types into
one, `drives` it: the server also needs allow_sessions for it (spec §4).

Interactive sessions (spec §4 task B): `session-start-interactive` is
sessions.start_interactive(user, cols, rows) and `session-restart`
sessions.restart_interactive(name) (M96); `terminal-write` (base64 `data`) and
`terminal-resize` are sessions.terminal_write and sessions.terminal_resize (M98, M99).
All four drive a session. The two terminal actions aren't logged (`logged` false): the
action log never holds keystrokes; the server logs that a terminal was opened instead.

Schedules (10km after 0.4, M116): `schedule-run` is schedules.run(name), run once now, and
`schedule-update` schedules.update(name, <the fields to change>: times, prompt, timezone,
timeout, enabled). A schedule runs its prompt file (a path in the loop repo) as an agent session.
mtv doesn't create schedules (schedules.create): an operator session does, with msm. Both
actions need allow_actions only. SCHEDULE_ACTIONS maps each to its tool.

Issues: `answer` and `resolve` are issues.answer and issues.resolve(id, resolution, operator?)
for any issue, not only the operator's escalations (msm's rules decide what may change), and
`issue-severity` is issues.update(id, severity) (10km after 0.5, M117), severity one of
SEVERITIES, and `issue-update` the issue page's record: issues.update(id, <the fields that changed>) of
ISSUE_UPDATE (severity; urgent_if, a string of at most 2000 characters, trimmed, empty clearing it; and
assignee_role, a non-empty string of at most 64; urgent_if null or empty clears it, sent as null), the last two only on a 10km whose issues.update takes
them (the server checks its parameters); it takes no operator (10km appends nothing) and an integer id only, since no 10km with
the tool has uuid ids. `issue-create` is issues.create(type, title, assignee_role, description?,
severity, urgent_if?) (the 10km after 0.5), run as `msm issue create <json>`, whose stdout is the
created issue as JSON; mtv passes only those fields, checked (ISSUE_LIMITS), and no operator. Both
need allow_actions only, and each is refused on its own when the loop's server lacks its tool
(ISSUE_ACTIONS), as the schedule actions are.

The budget (the 10km after 0.5, M119): `budget-set` is budget.set(total), which runs `10km config set
budget.total <total>`; `total` must be a JSON number (not a boolean or a string), finite and above 0,
and is passed on as given. With allow_actions mtv acts as a host-local operator, who may change this
setting. It needs allow_actions only and is refused on its own when the loop's server lacks the tool
(BUDGET_ACTIONS), as the issue and schedule actions are.

Actions mtv 0.1 had that no tool serves (`doctor`, `stop`, `metrics`) answer "not
available"; the page shows 10km metrics' figures from sessions.search and metrics.buckets.
"""
import json
import math
import os
import threading
import time

from .client import ToolError
from .loops import LoopUnavailable

_LOCK = threading.Lock()

# 0.1 commands with no tool in this version: name -> why.
NOT_AVAILABLE = {
    'doctor': "the loop's MCP server has no tool for 10km doctor; run it in a shell",
    'stop': "the loop's MCP server has no tool for 10km stop; use stop or kill (10km pause)",
    'metrics': "10km metrics has no MCP tool; the page's Sessions and metrics views show its figures, "
               "or run it in a shell",
}


# Session commands that take a session name: name -> (tool, `10km session` verb).
SESSION_COMMANDS = {
    'session-stop': ('sessions.stop_agent', 'stop'),      # M83
    'session-cancel': ('sessions.cancel', 'cancel'),      # M83
}


class Action:
    """One action: the tool, its arguments, the command it runs (for the page and the
    log), whether it writes, and whether it drives a session (starts a session or an
    agent, or types into one: needs allow_sessions too)."""
    __slots__ = ('cmd', 'tool', 'arguments', 'argv', 'writes', 'unavailable', 'drives', 'logged')

    def __init__(self, cmd, tool, arguments, argv, writes=True, unavailable=None, drives=False, logged=True):
        self.cmd, self.tool, self.arguments, self.argv = cmd, tool, arguments, argv
        self.writes, self.unavailable, self.drives, self.logged = writes, unavailable, drives, logged

    def __repr__(self):
        return f'Action({self.cmd!r}, {self.tool!r}, {self.arguments!r})'


# Schedule actions: name -> the write tool (M116). The commands they run are 10km's (mcpwrite.py).
SCHEDULE_ACTIONS = {
    'schedule-run': 'schedules.run',
    'schedule-update': 'schedules.update',
}
SCHEDULE_CHANGES = ('times', 'prompt', 'timezone', 'timeout', 'enabled')   # what an update may give


SEVERITIES = ('low', 'high', 'blocking')               # an issue's severities (M61, M117)
ISSUE_ACTIONS = {'issue-severity': 'issues.update', 'issue-update': 'issues.update',
                 'issue-create': 'issues.create'}   # optional: action -> tool
# What issue-create may give, with its longest length: required non-empty (type, title, assignee_role) or
# optional (description, urgent_if); severity is one of SEVERITIES.
ISSUE_LIMITS = {'type': 64, 'title': 300, 'assignee_role': 64, 'description': 20000, 'urgent_if': 2000}
ISSUE_REQUIRED = ('type', 'title', 'assignee_role')
ISSUE_UPDATE = ('severity', 'urgent_if', 'assignee_role')   # what issue-update may change
BUDGET_ACTIONS = {'budget-set': 'budget.set'}           # optional: action -> tool (M119)


def budget_total(v):
    """A budget total as budget.set takes it: an int or float, not a boolean, finite and above 0;
    else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        ok = math.isfinite(v) and v > 0
    except OverflowError:                               # an integer too large for a float
        return None
    return v if ok else None


def budget_arg(v):
    """The total as `10km config set` gets it (10km's mcpwrite.py budget_set)."""
    return str(v) if isinstance(v, int) else repr(float(v))


def _s(p, k):
    v = p.get(k, '')
    return '' if v is None else str(v)


def issue_id(v):
    """An issue id as the loop's tools take it: an integer (10km after 0.3, R409, M41), from a
    number or a string of ASCII digits (or `issue<digits>`, as 10km names issues in text), else
    the string itself (10km 0.3.x's uuids, never all digits); None for none (empty, a boolean,
    a number below 1 or not whole)."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return v if v >= 1 else None
    if isinstance(v, float):
        return int(v) if v.is_integer() and v >= 1 else None
    s = str(v).strip()
    if s.startswith('issue') and s[5:].isdigit() and s.isascii():
        s = s[5:]
    if s.isdigit() and s.isascii():
        return int(s) if int(s) >= 1 else None
    if s.startswith('-') and s[1:].isdigit() and s.isascii():
        return None
    return s or None


def build(cmd, p):
    """The Action for an allowed command and its parameters, or None (unknown
    command or a missing argument, as mtv 0.1)."""
    s = lambda k: _s(p, k)
    if cmd == 'status':
        return Action(cmd, 'status.report', {}, ['10km', 'status'], writes=False)
    if cmd == 'doctor':
        return Action(cmd, None, {}, ['10km', 'doctor'], writes=False, unavailable=NOT_AVAILABLE[cmd])
    if cmd == 'metrics':
        return Action(cmd, None, {}, ['10km', 'metrics'], writes=False, unavailable=NOT_AVAILABLE[cmd])
    if cmd == 'pause':                                  # M63
        reason = s('reason').strip()
        now = bool(p.get('now'))
        return Action(cmd, 'loop.kill' if now else 'loop.stop', {'reason': reason} if reason else {},
                      ['10km', 'pause'] + (['--now'] if now else []) + ([reason] if reason else []))
    if cmd == 'resume':
        return Action(cmd, 'loop.resume', {}, ['10km', 'resume'])
    if cmd == 'start':                                  # M64
        return Action(cmd, 'loop.start', {}, ['10km', 'start'])
    if cmd == 'stop':
        return Action(cmd, None, {}, ['10km', 'stop'] + (['--now'] if p.get('now') else []),
                      unavailable=NOT_AVAILABLE[cmd])
    if cmd == 'dispatch':
        return Action(cmd, 'loop.dispatch', {}, ['10km', 'dispatch'])
    if cmd in SESSION_COMMANDS:                         # M83
        if not s('name'):
            return None
        tool, verb = SESSION_COMMANDS[cmd]
        return Action(cmd, tool, {'name': s('name')}, ['10km', 'session', verb, s('name')])
    if cmd == 'session-start':                          # M89; spec §4: no session without an agent
        user, message = s('user').strip(), s('message')
        if not user or not message.strip():
            return None
        return Action(cmd, 'sessions.start_one_shot', {'user': user, 'message': message},
                      ['10km', 'session', 'start', user, '--detach', '--', message], drives=True)
    if cmd in SCHEDULE_ACTIONS:                         # M116
        return _schedule(cmd, p)
    if cmd in TERMINAL_COMMANDS:                        # spec §4 task B (M96, M98, M99)
        return _terminal(cmd, p)
    if cmd == 'issue-severity':                         # M117: whitelisted fields only
        iid, sev = issue_id(p.get('id')), p.get('severity')
        if not isinstance(iid, int) or sev not in SEVERITIES:
            return None
        return Action(cmd, ISSUE_ACTIONS[cmd], {'id': iid, 'severity': sev},
                      ['msm', 'issue', 'update', str(iid), json.dumps({'severity': sev})])
    if cmd == 'issue-create':
        return _create(p)
    if cmd == 'issue-update':
        return _update(p)
    if cmd == 'budget-set':                             # M119: a positive finite number only
        total = budget_total(p.get('total'))
        if total is None:
            return None
        return Action(cmd, BUDGET_ACTIONS[cmd], {'total': total},
                      ['10km', 'config', 'set', 'budget.total', budget_arg(total)])
    if cmd in ('answer', 'resolve'):                    # M58, M59, M60, M62
        iid = issue_id(p.get('id'))                     # an integer (R409), or 10km 0.3.x's uuid
        if iid is None or not s('resolution').strip():
            return None
        status = 'answered' if cmd == 'answer' else 'resolved'
        args = {'id': iid, 'resolution': s('resolution')}
        if s('operator'):
            args['operator'] = s('operator')
        return Action(cmd, 'issues.answer' if cmd == 'answer' else 'issues.resolve', args,
                      ['msm', 'issue', 'update', str(iid),
                       json.dumps({'status': status, 'resolution': s('resolution')})])
    return None


def _update(p):
    """issue-update's Action: an integer id and at least one of ISSUE_UPDATE, each checked (severity of the
    enum; urgent_if a string within ISSUE_LIMITS, trimmed, or null, '' and null clearing it (sent as null); assignee_role a non-empty string
    within ISSUE_LIMITS); None otherwise."""
    iid = issue_id(p.get('id'))
    if not isinstance(iid, int):
        return None
    out = {}
    for k in ISSUE_UPDATE:
        if k not in p:
            continue
        v = p[k]
        if k == 'severity':
            if v not in SEVERITIES:
                return None
        elif k == 'urgent_if' and v is None:
            pass
        else:
            if not isinstance(v, str):
                return None
            v = v.strip()
            if len(v) > ISSUE_LIMITS[k] or (k == 'assignee_role' and not v):
                return None
            if k == 'urgent_if' and not v:
                v = None                                # cleared: null, as the page's confirmation shows it
        out[k] = v
    if not out:
        return None
    return Action('issue-update', ISSUE_ACTIONS['issue-update'], {'id': iid, **out},
                  ['msm', 'issue', 'update', str(iid), json.dumps(out)])


def _create(p):
    """issue-create's Action: the whitelisted fields, trimmed (but the description), within ISSUE_LIMITS;
    None when one is missing, empty when required, not a string, or too long."""
    out = {}
    for k, n in ISSUE_LIMITS.items():
        v = p.get(k)
        if v is None or (k not in ISSUE_REQUIRED and v == ''):
            if k in ISSUE_REQUIRED:
                return None
            continue
        if not isinstance(v, str):
            return None
        v = v if k == 'description' else v.strip()
        if len(v) > n or (k in ISSUE_REQUIRED and not v):
            return None
        if v.strip():
            out[k] = v
    sev = p.get('severity', 'low')
    if sev not in SEVERITIES:
        return None
    out['severity'] = sev
    return Action('issue-create', ISSUE_ACTIONS['issue-create'], out, ['msm', 'issue', 'create', json.dumps(out)])


TERMINAL_COMMANDS = ('session-start-interactive', 'session-restart', 'terminal-write', 'terminal-resize')
TERM_SIZE = (1, 1000)                                   # M90, M99: cols and rows each from 1 to 1000


def _size(p, k, default=None):
    v = p.get(k, default)
    if isinstance(v, bool) or not isinstance(v, int) or not TERM_SIZE[0] <= v <= TERM_SIZE[1]:
        return None
    return v


def _terminal(cmd, p):
    name = _s(p, 'name')
    if cmd == 'session-start-interactive':
        user, cols, rows = _s(p, 'user').strip(), _size(p, 'cols', 120), _size(p, 'rows', 36)
        if not user or cols is None or rows is None:
            return None
        return Action(cmd, 'sessions.start_interactive', {'user': user, 'cols': cols, 'rows': rows},
                      ['10km', 'session', 'start', user, '--terminal', '--cols', str(cols), '--rows', str(rows)],
                      drives=True)
    if not name:
        return None
    if cmd == 'session-restart':
        return Action(cmd, 'sessions.restart_interactive', {'name': name},
                      ['10km', 'session', 'run', name, '--terminal'], drives=True)
    if cmd == 'terminal-write':                         # no command runs (M32): argv names the tool
        data = p.get('data')
        if not isinstance(data, str) or not data:
            return None
        return Action(cmd, 'sessions.terminal_write', {'name': name, 'data': data},
                      ['sessions.terminal_write', name], drives=True, logged=False)
    cols, rows = _size(p, 'cols'), _size(p, 'rows')
    if cols is None or rows is None:
        return None
    return Action(cmd, 'sessions.terminal_resize', {'name': name, 'cols': cols, 'rows': rows},
                  ['sessions.terminal_resize', name, str(cols), str(rows)], drives=True, logged=False)


def _schedule_fields(p, names):
    """The schedule fields of `p` among `names`, checked as the page sends them: times a list of
    non-empty strings (blank ones dropped; at least one), prompt a non-empty string (a file path),
    timezone a string, or null or '' for UTC
    (sent as null), timeout a whole number of seconds from 1, or null to clear it (its role's then),
    enabled a boolean. None when one is malformed; 10km checks the rest (cron expressions, zones)."""
    out = {}
    for k in names:
        if k not in p or (p[k] is None and k not in ('timezone', 'timeout')):
            continue
        v = p[k]
        if v is None:                                   # R58: null clears timezone and timeout
            out[k] = None
            continue
        if k == 'times':
            if not isinstance(v, list) or not all(isinstance(t, str) for t in v):
                return None
            v = [t.strip() for t in v if t.strip()]
            if not v:
                return None
        elif k == 'prompt':
            if not isinstance(v, str) or not v.strip():
                return None
            v = v.strip()
        elif k == 'timezone':
            if not isinstance(v, str):
                return None
            v = v.strip() or None                       # UTC
        elif k == 'timeout':
            if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                return None
        elif k == 'enabled':
            if not isinstance(v, bool):
                return None
        out[k] = v
    return out


def _schedule(cmd, p):
    name = _s(p, 'name').strip()
    if not name:
        return None
    tool = SCHEDULE_ACTIONS[cmd]
    if cmd == 'schedule-run':
        return Action(cmd, tool, {'name': name}, ['10km', 'schedule', 'run', name])
    fields = _schedule_fields(p, SCHEDULE_CHANGES)
    if not fields:                                      # malformed, or changes nothing
        return None
    return Action(cmd, tool, {'name': name, **fields}, ['msm', 'schedule', 'update', name, json.dumps(fields)])


def _result(action, data):
    """A tool's {code, stdout, stderr, secs} (M34, M56) as mtv 0.1's {code, out, err, argv}."""
    data = data or {}
    return {'code': data.get('code'), 'out': data.get('stdout') or '', 'err': data.get('stderr') or '',
            'argv': action.argv}


class Actions:
    """Runs actions as tool calls and keeps the action log."""

    def __init__(self, state_dir):
        self.state_dir = state_dir

    def run(self, loop, action, who=''):
        """{code, out, err, argv}, as mtv 0.1. Raises LoopUnavailable (the call
        couldn't be made; logged when it writes)."""
        t0 = time.time()
        try:
            res = _result(action, loop.call(action.tool, action.arguments))
        except ToolError as e:                          # M19, M20, M34
            res = _result(action, e.data) if e.data and 'code' in e.data else {
                'code': None, 'out': '', 'err': str(e), 'argv': action.argv}
            if not res['err']:
                res['err'] = str(e)
        except LoopUnavailable as e:
            if action.writes and action.logged:
                self.log(loop, who, action, {'code': None, 'err': str(e)}, time.time() - t0)
            raise
        if action.writes and action.logged:
            self.log(loop, who, action, res, time.time() - t0)
        return res

    def log(self, loop, who, action, res, secs):
        self.append({'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'loop': loop.id, 'root': loop.root,
                     'operator': who or None, 'argv': action.argv, 'code': res.get('code'),
                     'secs': round(secs, 2), 'err': (res.get('err') or '')[-500:] or None})

    def opened(self, loop, who, name, how):
        """Log that a terminal was opened for writing (`how`: 'first write' or 'take over'),
        by whom; never what is typed (spec §4 task B)."""
        self.append({'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'loop': loop.id, 'root': loop.root,
                     'operator': who or None, 'argv': ['mtv', 'terminal', 'open', name], 'event': 'terminal opened',
                     'how': how, 'code': 0, 'secs': 0, 'err': None})

    def append(self, rec):
        with _LOCK:
            os.makedirs(self.state_dir, exist_ok=True)
            with open(os.path.join(self.state_dir, 'actions.jsonl'), 'a', encoding='utf-8') as f:
                f.write(json.dumps(rec) + '\n')
