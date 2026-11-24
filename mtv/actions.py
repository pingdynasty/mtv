"""Actions: the page's commands, each a call of one of the loop's MCP tools.

Each action is a write tool of the loop's `10km mcp` (M58-M66), run under the
server's identity (mtv starts it with LOOP_SESSION unset: the operator, M29), so
msm's and 10km's own checks apply. `status` is the read tool status.report. mtv
passes its `operator` setting to issues.answer and issues.resolve; 10km appends
the note to the resolution (M60), mtv doesn't. Every write-tool call is appended
to an action log in mtv's state directory (`actions.jsonl`, the fields of mtv
0.1: at, loop, root, operator, argv, code, secs, err), `argv` being the command
the tool runs.

Operator sessions (spec §4): `session-start` is sessions.start_one_shot(user,
message) (M89), the message required (the console has no session without an
agent); `session-stop` and `session-cancel` are sessions.stop_agent and
sessions.cancel (M83). An action that starts a session or an agent, or types into
one, `drives` it: the server also needs allow_sessions for it (spec §4).

`metrics` is the read tool metrics.report(cycle?) (M109): like `status`, it doesn't
write, so it works with actions off and against a --read-only server. Actions mtv
0.1 had that no tool serves yet (`doctor`, `stop`) answer "not available".
"""
import json
import os
import threading
import time

from .client import ToolError
from .loops import LoopUnavailable

_LOCK = threading.Lock()
SEVERITIES = ('low', 'high', 'blocking')

# 0.1 commands with no tool in this version: name -> why.
NOT_AVAILABLE = {
    'doctor': "the loop's MCP server has no tool for 10km doctor; run it in a shell",
    'stop': "the loop's MCP server has no tool for 10km stop; use stop or kill (10km pause)",
}


# Session commands that take a session name: name -> (tool, `10km session` verb).
SESSION_COMMANDS = {
    'session-done': ('sessions.done', 'done'),            # M66
    'session-stop': ('sessions.stop_agent', 'stop'),      # M83
    'session-cancel': ('sessions.cancel', 'cancel'),      # M83
}


class Action:
    """One action: the tool, its arguments, the command it runs (for the page and the
    log), whether it writes, and whether it drives a session (starts a session or an
    agent, or types into one: needs allow_sessions too)."""
    __slots__ = ('cmd', 'tool', 'arguments', 'argv', 'writes', 'unavailable', 'drives')

    def __init__(self, cmd, tool, arguments, argv, writes=True, unavailable=None, drives=False):
        self.cmd, self.tool, self.arguments, self.argv = cmd, tool, arguments, argv
        self.writes, self.unavailable, self.drives = writes, unavailable, drives

    def __repr__(self):
        return f'Action({self.cmd!r}, {self.tool!r}, {self.arguments!r})'


def _s(p, k):
    v = p.get(k, '')
    return '' if v is None else str(v)


def build(cmd, p):
    """The Action for an allowed command and its parameters, or None (unknown
    command or a missing argument, as mtv 0.1)."""
    s = lambda k: _s(p, k)
    if cmd == 'status':
        return Action(cmd, 'status.report', {}, ['10km', 'status'], writes=False)
    if cmd == 'doctor':
        return Action(cmd, None, {}, ['10km', 'doctor'], writes=False, unavailable=NOT_AVAILABLE[cmd])
    if cmd == 'metrics':
        cycle = s('cycle') if s('cycle').isascii() else ''
        return Action(cmd, 'metrics.report', {'cycle': int(cycle)} if cycle.isdigit() else {},  # M109
                      ['10km', 'metrics'] + (['--cycle', cycle] if cycle.isdigit() else []), writes=False)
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
    if cmd in SESSION_COMMANDS:                         # M66, M83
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
    if cmd in ('answer', 'resolve'):                    # M58, M59, M60, M62
        if not s('id') or not s('resolution').strip():
            return None
        status = 'answered' if cmd == 'answer' else 'resolved'
        args = {'id': s('id'), 'resolution': s('resolution')}
        if s('operator'):
            args['operator'] = s('operator')
        return Action(cmd, 'issues.answer' if cmd == 'answer' else 'issues.resolve', args,
                      ['msm', 'issue', 'update', s('id'),
                       json.dumps({'status': status, 'resolution': s('resolution')})])
    if cmd == 'backlog':                                # M61, M62
        if not s('title').strip():
            return None
        severity = s('severity') if s('severity') in SEVERITIES else 'low'
        args = {'title': s('title'), 'description': s('description'), 'severity': severity}
        return Action(cmd, 'issues.create_backlog', args, ['msm', 'issue', 'create', json.dumps(
            {'type': 'backlog', 'title': s('title'), 'description': s('description'),
             'assignee_role': 'planner', 'severity': severity})])
    return None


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
            if action.writes:
                self.log(loop, who, action, {'code': None, 'err': str(e)}, time.time() - t0)
            raise
        if action.writes:
            self.log(loop, who, action, res, time.time() - t0)
        return res

    def log(self, loop, who, action, res, secs):
        rec = {'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'loop': loop.id, 'root': loop.root,
               'operator': who or None, 'argv': action.argv, 'code': res.get('code'), 'secs': round(secs, 2),
               'err': (res.get('err') or '')[-500:] or None}
        with _LOCK:
            os.makedirs(self.state_dir, exist_ok=True)
            with open(os.path.join(self.state_dir, 'actions.jsonl'), 'a', encoding='utf-8') as f:
                f.write(json.dumps(rec) + '\n')
