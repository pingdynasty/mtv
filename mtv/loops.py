"""One watched loop, served by its own `10km mcp` (spec §3; 10km's M1-M108).

    loop = Loop('alpha', 'alpha', '~/loops/alpha')        # <root>/central/loop/bin/10km mcp
    live = loop.call('loop.live')                          # 0.1's shape (M41 wrappers removed)
    loop.close()

mtv starts one MCP client per loop on demand and restarts it with backoff (1, 2,
4 ... 60 s, client.Reconnector) when it dies. While the server is down, or can't
be used (an old 10km, a revision mismatch, missing tools), every call raises
LoopUnavailable with the reason in plain words, and the page shows the loop as
unavailable. A tool's own failure (isError) is client.ToolError.

The server runs with mtv's environment minus anything naming a loop or a session
(LOOP_SESSION unset makes mtv the operator, M29) and minus mtv's token. With the
`tenkm` setting, a local loop runs `<tenkm>/bin/10km mcp` with LOOP_ROOT=<root>.
mtv doesn't source host.env: 10km reads it itself (M4).

A loop with an `exec` prefix (settings, e.g. ['docker', 'exec', '-i', 'beta']) runs
`<exec...> <root>/central/loop/bin/10km mcp [--read-only]`, `root` being the loop as
the prefix's command sees it: mtv never reads it on the host. The same environment
rules apply to the prefix's command (docker passes none of it into the container),
and an old 10km, a crash and the restarts work the same through it.
"""
import json
import os
import shlex
import sys
import threading
import time

from . import client
from .client import Client, ClientError, Reconnector, Backoff, ToolError  # noqa: F401 (re-exported)

# What server.py's routes call (spec §2's read-tool table): a server without one
# of them needs a 10km update (client.MissingToolsError).
READ_TOOLS = ('loop.live', 'loop.changes', 'loop.schema', 'cycles.list', 'cycles.get', 'tasks.get',
              'issues.list', 'issues.get', 'sessions.get', 'sessions.log',
              'sessions.timeline', 'sessions.worktrees', 'metrics.buckets', 'docs.get', 'repos.status',
              'status.report')
# The write tools mtv's actions call (M58-M60, M62-M65, M83); absent with --read-only (M31).
# mtv doesn't call sessions.done (a loop's agents mark their sessions done), nor issues.create_backlog
# (gone from 10km; issues.create, below, makes any issue).
WRITE_TOOLS = ('issues.answer', 'issues.resolve', 'loop.stop', 'loop.kill', 'loop.resume', 'loop.start',
               'loop.dispatch', 'sessions.stop_agent', 'sessions.cancel')
# The write tools that start sessions or agents (M89), used only with allow_sessions (spec §4):
# a server without them still serves every other action.
SESSION_TOOLS = ('sessions.start_one_shot',)
# Interactive sessions' tools (M96-M100), likewise optional: without them the console has no
# terminal, everything else works. sessions.terminal_read is the one read tool.
TERMINAL_TOOLS = ('sessions.start_interactive', 'sessions.restart_interactive', 'sessions.terminal_write',
                  'sessions.terminal_resize', 'sessions.terminal_read')
# Schedules (10km after 0.4, M115-M116), optional: a loop on an older 10km has none, and the
# Schedules page says it needs a 10km update. The read tools serve the page; the write tools
# its buttons (spec: actions), each refused on its own when the loop's server lacks it.
SCHEDULE_TOOLS = ('schedules.list',)           # the page lists them; it reads no one schedule (schedules.get)
SCHEDULE_WRITE_TOOLS = ('schedules.update', 'schedules.run')   # mtv doesn't create schedules
# Issue writes after answer and resolve (the 10km after 0.5: issues.update, M117, and issues.create),
# likewise optional: a server without one has its controls off, with the reason, and keeps every other action.
ISSUE_WRITE_TOOLS = ('issues.update', 'issues.create')
# Loop health (10km's M118-M121), each optional: loop.live's launch_backoff (M118, read from loop.live
# itself), the read tools gates.failures (M120) and host.stats (M121), and the write tool budget.set
# (M119, `10km config set budget.total`). A loop on an older 10km has none of them: the page hides what
# they show (the Gate failures page says the loop needs a 10km update), and everything else works.
GATES_TOOL = 'gates.failures'
HOST_TOOL = 'host.stats'
BUDGET_WRITE_TOOLS = ('budget.set',)
# A schedule as mtv's page reads it (schedules.list's rows, M115): the one place
# that knows 10km's field names. schedule() maps a row to these, tolerating 10km's raw columns
# (times as a JSON string, enabled as 0 or 1); fields a row lacks are null.
SCHEDULE_FIELDS = ('name', 'times', 'timezone', 'prompt', 'timeout', 'enabled', 'due_at', 'last_session',
                   'created_at', 'last_started_at', 'last_ended_at', 'last_status')
# 10km 0.2's status report as data (M114), optional: mtv feature-detects it in tools/list and
# falls back to status.report's text on a 10km 0.1.0 loop. Its `version` gives the loop's 10km.
STATUS_TOOL = 'status.get'
READ_TIMEOUT = 30.0
# status.report, status.get and writes have the server's 120 s time-out (M33, M56, M114);
# repos.status runs git.
SLOW = {'status.report': 135.0, 'status.get': 135.0, 'repos.status': 60.0}
WRITE_TIMEOUT = 135.0
VERSION_RETRY = 300.0      # seconds before a failed background status.get is tried again

# Never passed to a loop's server: they would point it at another loop or session,
# or hand it mtv's token.
DROP_ENV = ('LOOP_ROOT', 'MSM_DB', 'LOOP_SESSION', 'USAGE_LOG', 'MSM_LOG', 'MTV_TOKEN')


class LoopUnavailable(Exception):
    """The loop's server can't be used right now; the message says why, in plain words."""


def unwrap(tool, data):
    """M41: the 0.1 value for a tool whose 0.1 value isn't an object."""
    if tool == 'loop.schema':
        return [data.get('user_version'), data.get('supported'), data.get('missing')]
    if tool == 'docs.get':
        return data.get('text')
    if tool == 'repos.status':
        return data.get('repos')
    return data


def schedule(row):
    """A schedule row in SCHEDULE_FIELDS: times a list of strings, enabled a boolean, the others
    as 10km gives them (null when missing)."""
    r = {k: row.get(k) for k in SCHEDULE_FIELDS} if isinstance(row, dict) else dict.fromkeys(SCHEDULE_FIELDS)
    times = r['times']
    if isinstance(times, str):
        try:
            times = json.loads(times)
        except ValueError:
            times = [times]
    r['times'] = [str(t) for t in times] if isinstance(times, list) else []
    r['enabled'] = bool(r['enabled'])
    return r


def version_of(status):
    """{version, commit} from status.get's `version` ({tenkm, commit}, M114), or None."""
    v = status.get('version') if isinstance(status, dict) else None
    if not isinstance(v, dict) or not isinstance(v.get('tenkm'), str) or not v['tenkm']:
        return None
    commit = v.get('commit')
    return {'version': v['tenkm'], 'commit': commit if isinstance(commit, str) and commit else None}


def server_env(root=None, tenkm='', exec_prefix=None, drop=(), base=None):
    """The server's environment: mtv's (or base), less DROP_ENV and `drop`; LOOP_ROOT
    set to the loop's root when a `tenkm` checkout serves a local loop."""
    gone = set(DROP_ENV) | set(drop)
    env = {k: v for k, v in (os.environ if base is None else base).items() if k not in gone}
    if tenkm and not exec_prefix and root:
        env['LOOP_ROOT'] = os.path.abspath(os.path.expanduser(root))
    return env


class Loop:
    """One watched loop and its MCP client. Thread-safe.

    argv: the server command (default: client.server_argv for root, tenkm,
    read_only). env: its environment (default: server_env). backoff: restart
    delays (default 1, 2, 4 ... 60 s)."""

    def __init__(self, id, name, root, tenkm='', read_only=False, exec_prefix=None, argv=None, env=None,
                 backoff=None, drop_env=()):
        self.id, self.name, self.root = id, name, root
        self.exec_prefix = list(exec_prefix) if exec_prefix else None
        self.read_only = bool(read_only)
        self.argv = list(argv) if argv else client.server_argv(root, exec_prefix, self.read_only,
                                                                 tenkm=tenkm)
        self.env = env if env is not None else server_env(root, tenkm, exec_prefix, drop_env)
        self.reconnector = Reconnector(self._connect, backoff or Backoff())
        self._version = (None, None)       # (the client it is for, status.get's version)
        self._fetching = None              # the client a background status.get was started for
        self._failed_at = None             # when that call failed (clock()), or None
        self.clock = time.monotonic        # for the retry (tests replace it)
        self.version_thread = None         # that call's thread (tests join it)
        self._version_lock = threading.Lock()

    def _connect(self):
        return Client(self.argv, required_tools=READ_TOOLS, timeout=READ_TIMEOUT, env=self.env,
                      name=self.id).start()

    def client(self):
        """The live client, (re)starting the server when due; else LoopUnavailable."""
        try:
            return self.reconnector.get()
        except ClientError as e:
            raise LoopUnavailable(self._reason(e))

    def _reason(self, e):
        msg = str(e)
        if isinstance(e, client.OldTenkmError):
            msg += '. To update: ' + self.update_command()
            msg += ' (in an operator session, as 10km\'s prompts/session.md says)'
            if self.exec_prefix:
                msg += (f'. Or the exec command ({shlex.join(self.exec_prefix)}) itself failed, '
                        'e.g. the container isn\'t running')
                if e.stderr:
                    msg += f'; its last error: {e.stderr[-1]}'
        wait = self.reconnector.retry_in()
        if wait > 0:
            msg += f' (mtv retries in {wait:.0f} s)'
        return msg

    def update_command(self):
        """The commands that merge 10km's origin/main into the loop's central/loop, run
        through the exec prefix for a container loop."""
        if not self.exec_prefix:
            loop = os.path.join(self.root, 'central', 'loop')
            return f'git -C {loop} fetch origin && git -C {loop} merge origin/main'
        loop = self.root.rstrip('/') + '/central/loop'
        return ' && '.join(shlex.join(self.exec_prefix + ['git', '-C', loop] + a)
                           for a in (['fetch', 'origin'], ['merge', 'origin/main']))

    def call(self, tool, arguments=None, timeout=None):
        """The tool's result in mtv 0.1's shape. LoopUnavailable when the server can't
        be used; client.ToolError when the tool returns isError."""
        c = self.client()
        if timeout is None:
            timeout = (WRITE_TIMEOUT if tool in WRITE_TOOLS + SESSION_TOOLS + TERMINAL_TOOLS[:4] + SCHEDULE_WRITE_TOOLS
                       + ISSUE_WRITE_TOOLS + BUDGET_WRITE_TOOLS
                       else SLOW.get(tool, READ_TIMEOUT))
        try:
            return unwrap(tool, c.call(tool, arguments, timeout))
        except ToolError:
            raise
        except ClientError as e:
            raise LoopUnavailable(f'{tool}: {self._reason(e)}')

    def has_tool(self, tool):
        """Whether the loop's server lists `tool` (starting it if due; else LoopUnavailable)."""
        return tool in self.client().tools

    def version(self):
        """The loop's 10km, {version, commit}, without waiting: serverInfo's version (10km 0.2
        reports its __version__ there; a 10km 0.1.0 something else, such as a git describe)
        with commit None, until status.get (10km 0.2+) has given its `version`, with the
        commit. That comes from the status view (status()) or from one background call per
        server start, which the next call here picks up; a failed one is tried again after
        VERSION_RETRY seconds, on a later call. When the two versions differ, the
        running server is older than the loop's 10km (upgraded since it started): `server`
        names its version and `stale` is true. None while no server runs, or when neither says.
        """
        c = self.reconnector.current
        if c is None or not c.alive:
            return None
        info = c.server_info if isinstance(c.server_info, dict) else {}
        sv = info.get('version') if isinstance(info.get('version'), str) and info['version'] else None
        with self._version_lock:
            got = self._version[1] if self._version[0] is c else None
            retry = (self._fetching is c and self._failed_at is not None
                     and self.clock() - self._failed_at >= VERSION_RETRY)
            fetch = got is None and STATUS_TOOL in c.tools and (self._fetching is not c or retry)
            if fetch:
                self._fetching, self._failed_at = c, None   # one call at a time (single flight)
        if fetch:
            t = threading.Thread(target=self._fetch_version, args=(c,), name=f'version {self.id}', daemon=True)
            try:
                t.start()
                self.version_thread = t
            except RuntimeError as e:                    # no thread to be had: try again later
                self._version_failed(c, f"can't start its thread: {e}")
        if got is None:
            return {'version': sv, 'commit': None} if sv else None
        if sv and sv != got['version']:
            return dict(got, server=sv, stale=True)
        return got

    def _fetch_version(self, c):
        try:
            if self._keep_version(c, c.call(STATUS_TOOL, {}, SLOW[STATUS_TOOL])):
                return
            why = 'its answer has no version'
        except Exception as e:                           # a thread of its own: never let it die silently
            why = f'{type(e).__name__}: {e}'
        self._version_failed(c, why)

    def _version_failed(self, c, why):
        """Note, in one line, why status.get gave no version; retry it after VERSION_RETRY."""
        print(f'mtv: {self.id}: status.get for the 10km version failed ({why}); '
              f'serverInfo\'s version stands, retried in {VERSION_RETRY:.0f} s', file=sys.stderr, flush=True)
        with self._version_lock:
            if self._fetching is c:
                self._failed_at = self.clock()

    def _keep_version(self, c, status):
        """Keep status.get's version for client c; whether it had one."""
        v = version_of(status)
        if v is not None:
            with self._version_lock:
                if self.reconnector.current is c:        # not for a server started since
                    self._version = (c, v)
        return v is not None

    def status(self):
        """status.get's answer (M114), keeping its version for the client that gave it."""
        c = self.client()
        data = self.call(STATUS_TOOL)
        self._keep_version(c, data)
        return data

    def missing_write_tools(self, tools=WRITE_TOOLS):
        """Write tools the running server lacks (all of them with --read-only); None when
        no server is running."""
        c = self.reconnector.current
        if c is None or not c.alive:
            return None
        return [t for t in tools if t not in c.tools]

    def tool_params(self, tool):
        """The parameters (inputSchema's properties) the running server's `tool` takes, as a set; empty when
        it lacks the tool or no server is running. Newer 10kms add optional parameters to a tool (such as
        gates.failures' session and offset, issues.update's urgent_if and assignee_role); mtv uses one only
        when the loop's server lists it."""
        c = self.reconnector.current
        if c is None or not c.alive or tool not in c.tools:
            return set()
        props = (c.tools[tool].get('inputSchema') or {}).get('properties')
        return set(props) if isinstance(props, dict) else set()

    def missing_session_tools(self):
        """SESSION_TOOLS the running server lacks; None when no server is running."""
        return self.missing_write_tools(SESSION_TOOLS)

    def close(self):
        self.reconnector.close()


def servers_read_only(cfg):
    """Whether loops' servers start with --read-only: with mtv's --read-only, and
    whenever actions are off (mtv then calls no write tool)."""
    return bool(cfg.get('read_only') or not cfg.get('allow_actions'))


def from_config(cfg, **kw):
    """A Loop for each of the settings' loops (config.load's output)."""
    ro = servers_read_only(cfg)
    return [Loop(l['id'], l['name'], l['root'], tenkm=cfg.get('tenkm') or '', read_only=ro,
                 exec_prefix=l.get('exec'),
                 drop_env=(cfg.get('token_env') or 'MTV_TOKEN',), **kw)
            for l in cfg['loops']]
