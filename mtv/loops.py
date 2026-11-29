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
import os
import shlex

from . import client
from .client import Client, ClientError, Reconnector, Backoff, ToolError  # noqa: F401 (re-exported)

# What server.py's routes call (spec §2's read-tool table): a server without one
# of them needs a 10km update (client.MissingToolsError).
READ_TOOLS = ('loop.live', 'loop.changes', 'loop.schema', 'cycles.list', 'cycles.get', 'tasks.get',
              'issues.list', 'issues.get', 'audits.list', 'audits.get', 'sessions.get', 'sessions.log',
              'sessions.timeline', 'sessions.worktrees', 'metrics.buckets', 'docs.get', 'repos.status',
              'status.report')
# The write tools mtv's actions call (M58-M66, M83); absent with --read-only (M31).
WRITE_TOOLS = ('issues.answer', 'issues.resolve', 'issues.create_backlog', 'loop.stop', 'loop.kill',
               'loop.resume', 'loop.start', 'loop.dispatch', 'sessions.done', 'sessions.stop_agent',
               'sessions.cancel')
# The write tools that start sessions or agents (M89), used only with allow_sessions (spec §4):
# a server without them still serves every other action.
SESSION_TOOLS = ('sessions.start_one_shot',)
# Interactive sessions' tools (M96-M100), likewise optional: without them the console has no
# terminal, everything else works. sessions.terminal_read is the one read tool.
TERMINAL_TOOLS = ('sessions.start_interactive', 'sessions.restart_interactive', 'sessions.terminal_write',
                  'sessions.terminal_resize', 'sessions.terminal_read')
# Read tools mtv calls only for an action: a server without one still serves the page,
# and the action says the loop needs a 10km update.
ACTION_READ_TOOLS = ('metrics.report',)                     # M109

READ_TIMEOUT = 30.0
# status.report and writes have the server's 120 s time-out (M33, M56); repos.status runs git.
SLOW = {'status.report': 135.0, 'metrics.report': 135.0, 'repos.status': 60.0}
WRITE_TIMEOUT = 135.0

# Never passed to a loop's server: they would point it at another loop or session,
# or hand it mtv's token.
DROP_ENV = ('LOOP_ROOT', 'MSM_DB', 'LOOP_SESSION', 'USAGE_LOG', 'MSM_LOG', 'MTV_TOKEN')


class LoopUnavailable(Exception):
    """The loop's server can't be used right now; the message says why, in plain words."""


def unwrap(tool, data):
    """M41: the 0.1 value for a tool whose 0.1 value isn't an object."""
    if tool == 'loop.schema':
        return [data.get('user_version'), data.get('supported'), data.get('missing')]
    if tool == 'audits.list':
        return data.get('rows')
    if tool == 'docs.get':
        return data.get('text')
    if tool == 'repos.status':
        return data.get('repos')
    return data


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
        if tool in ACTION_READ_TOOLS and tool not in c.tools:
            raise LoopUnavailable(f"the loop's MCP server has no {tool}: it needs a 10km update")
        if timeout is None:
            timeout = (WRITE_TIMEOUT if tool in WRITE_TOOLS + SESSION_TOOLS + TERMINAL_TOOLS[:4]
                       else SLOW.get(tool, READ_TIMEOUT))
        try:
            return unwrap(tool, c.call(tool, arguments, timeout))
        except ToolError:
            raise
        except ClientError as e:
            raise LoopUnavailable(f'{tool}: {self._reason(e)}')

    def missing_write_tools(self, tools=WRITE_TOOLS):
        """Write tools the running server lacks (all of them with --read-only); None when
        no server is running."""
        c = self.reconnector.current
        if c is None or not c.alive:
            return None
        return [t for t in tools if t not in c.tools]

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
