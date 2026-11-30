"""mtv.client: an MCP stdio client for a loop's `10km mcp`.

MCP revision 2026-07-28 only (stateless, no handshake): newline-delimited
JSON-RPC 2.0 on the server's stdin and stdout, every request carrying
`io.modelcontextprotocol/protocolVersion`, `.../clientCapabilities` and
`.../clientInfo` in its `_meta`. Standard library only.

    argv = server_argv('~/loops/alpha')                     # .../central/loop/bin/10km mcp
    c = Client(argv, required_tools=('loop.live',)).start()  # server/discover, tools/list
    live = c.call('loop.live')                              # structuredContent, or ToolError
    c.close()

Requests are pipelined: a reader thread matches replies to requests by id, so a
slow call doesn't hold up others, and each call has its own time-out. The
server's stderr goes to mtv's log (the `mtv.client` logger), line by line, and
is never parsed.

What can go wrong, each its own exception (all ClientError but ToolError):

- OldTenkmError: the server exited non-zero before writing anything to stdout,
  as a 10km without `10km mcp` does ("needs a 10km update"). Keyed on the exit,
  not on any text.
- VersionMismatchError: the server doesn't speak 2026-07-28 (-32022, or a
  server/discover without it); names both revisions.
- ServerDied: the process exited (or stdout closed) with calls pending or later;
  every pending call fails and the client is dead from then on.
- MissingToolsError: tools/list lacks a tool mtv needs.
- CallTimeout: a call took longer than its time-out (the request is cancelled;
  the client stays usable).
- ProtocolError: a JSON-RPC error reply, or a reply that isn't valid JSON-RPC.
- ToolError: the tool ran and returned `isError: true`; carries its message.

Backoff and Reconnector restart a loop's client after it dies, waiting 1, 2, 4
... 60 s between attempts (mtv/loops.py uses them, one client per loop).
"""
import collections
import itertools
import json
import logging
import os
import posixpath
import subprocess
import threading
import time

from . import __version__

PROTOCOL_VERSION = '2026-07-28'
CLIENT_INFO = {'name': 'mtv', 'version': __version__}

META_VERSION = 'io.modelcontextprotocol/protocolVersion'
META_CAPABILITIES = 'io.modelcontextprotocol/clientCapabilities'
META_CLIENT = 'io.modelcontextprotocol/clientInfo'
META_SERVER = 'io.modelcontextprotocol/serverInfo'

METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
UNSUPPORTED_PROTOCOL_VERSION = -32022

DEFAULT_TIMEOUT = 30.0        # seconds per call
STOP_GRACE = 2.0              # seconds between closing stdin and killing the server
STDERR_TAIL = 5               # stderr lines kept for an OldTenkmError

log = logging.getLogger('mtv.client')


def server_argv(root, exec_prefix=None, read_only=False, tenkm=''):
    """The command that serves the loop at `root`: `<root>/central/loop/bin/10km mcp`,
    after `exec_prefix` (e.g. ['docker', 'exec', '-i', 'beta']) when given. Without
    a prefix the root is a local path (`~` expanded); with one it is the path as the
    prefix's command sees it, used as written. `tenkm`, a 10km checkout, serves a
    local loop instead (`<tenkm>/bin/10km mcp`; the caller sets LOOP_ROOT); it doesn't
    apply with a prefix. `read_only` adds `--read-only` (M31)."""
    if exec_prefix:
        tenkm_exe = posixpath.join(root, 'central', 'loop', 'bin', '10km')
    elif tenkm:
        tenkm_exe = os.path.join(os.path.abspath(os.path.expanduser(tenkm)), 'bin', '10km')
    else:
        tenkm_exe = os.path.join(os.path.abspath(os.path.expanduser(root)), 'central', 'loop', 'bin', '10km')
    return list(exec_prefix or []) + [tenkm_exe, 'mcp'] + (['--read-only'] if read_only else [])


# --- errors ----------------------------------------------------------------------

class ClientError(Exception):
    """The loop's server can't be used (or this call failed outside the tool)."""


class OldTenkmError(ClientError):
    """`10km mcp` exited non-zero before writing to stdout: a 10km without mcp."""

    def __init__(self, code, argv=(), stderr=()):
        self.code, self.argv, self.stderr = code, list(argv), list(stderr)
        super().__init__(
            f'needs a 10km update: `10km mcp` exited with '
            f'status {code} before answering, so this loop\'s 10km has no MCP server; update '
            "it by merging 10km's origin/main into the loop's central/loop")


class VersionMismatchError(ClientError):
    """The server speaks other MCP revisions than mtv's."""

    def __init__(self, supported, requested):
        self.supported, self.requested = list(supported or []), requested
        theirs = ', '.join(map(str, self.supported)) or 'no revision it named'
        super().__init__(f'MCP revision mismatch: the loop\'s server supports {theirs}; '
                         f'mtv speaks {requested}')


class ServerDied(ClientError):
    """The server process exited, or closed its stdout."""

    def __init__(self, message, code=None):
        self.code = code
        super().__init__(message)


class MissingToolsError(ClientError):
    """tools/list lacks tools mtv needs."""

    def __init__(self, missing):
        self.missing = list(missing)
        super().__init__(f"the loop's MCP server lacks tools mtv needs: {', '.join(self.missing)} "
                         '(needs a 10km update)')


class CallTimeout(ClientError):
    """A call took longer than its time-out."""


class ProtocolError(ClientError):
    """A JSON-RPC error reply (code, message, data), or a malformed message."""

    def __init__(self, message, code=None, data=None):
        self.code, self.data = code, data
        super().__init__(message if code is None else f'{message} (JSON-RPC error {code})')


class ToolError(Exception):
    """The tool returned isError: true; str() is its message, `data` its
    structuredContent when it has one (a failed write's {code, stdout, stderr, secs},
    M34), else None."""

    def __init__(self, tool, message, data=None):
        self.tool, self.data = tool, data
        super().__init__(message)


# --- the client ------------------------------------------------------------------

class _Pending:
    __slots__ = ('event', 'reply')

    def __init__(self):
        self.event = threading.Event()
        self.reply = None    # the response message, or a ClientError


class Client:
    """One `10km mcp` (or other MCP 2026-07-28 server) process on stdio.

    argv: the server command (see server_argv). required_tools: names tools/list
    must include (else MissingToolsError from start()). timeout: default seconds
    per call. env: the server's environment (default: mtv's). name: a label for
    log lines. protocol_version: what mtv asks for (tests only)."""

    def __init__(self, argv, required_tools=(), timeout=DEFAULT_TIMEOUT, env=None, name=None,
                 protocol_version=PROTOCOL_VERSION):
        self.argv = list(argv)
        self.required_tools = tuple(required_tools)
        self.timeout = timeout
        self.env = env
        self.name = name or (os.path.basename(self.argv[0]) if self.argv else 'mcp')
        self.protocol_version = protocol_version
        self.proc = None
        self.server_info = None      # serverInfo from server/discover's _meta
        self.instructions = None
        self.capabilities = None
        self.tools = {}              # name -> the tools/list entry, in list order
        self.dead = None             # the ClientError once the server is gone
        self.started_at = None
        self._ids = itertools.count(1)
        self._pending = {}
        self._lock = threading.Lock()        # _pending and dead
        self._write_lock = threading.Lock()
        self._got_output = False
        self._reader = None
        self._err_reader = None
        self._stderr_tail = collections.deque(maxlen=STDERR_TAIL)  # its last lines, for OldTenkmError

    # --- lifecycle ---

    def start(self):
        """Start the server, call server/discover and tools/list, and check them.
        Returns self; raises a ClientError (the client is then closed)."""
        try:
            self.proc = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, env=self.env)
        except OSError as e:
            self.dead = ServerDied(f"can't start the loop's MCP server ({' '.join(self.argv)}): {e}")
            raise self.dead
        self.started_at = time.monotonic()
        # stderr's reader first: the stdout reader joins it when the server exits, which a
        # server that fails at once does before a later-started thread has begun
        self._err_reader = threading.Thread(target=self._read_stderr, name=f'mcp-err {self.name}',
                                            daemon=True)
        self._err_reader.start()
        self._reader = threading.Thread(target=self._read_stdout, name=f'mcp-out {self.name}',
                                        daemon=True)
        self._reader.start()
        try:
            self.discover()
            self.list_tools()
            missing = [t for t in self.required_tools if t not in self.tools]
            if missing:
                raise MissingToolsError(missing)
        except ClientError:
            self.close()
            raise
        return self

    def close(self):
        """Close the server's stdin (it exits once it has answered what it read),
        then kill it if it hasn't exited within STOP_GRACE seconds."""
        proc = self.proc
        if proc is None:
            return
        with self._lock:
            if self.dead is None:
                self.dead = ServerDied('the client was closed')
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(STOP_GRACE)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        self._fail_pending(self.dead)

    @property
    def alive(self):
        return self.dead is None and self.proc is not None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.close()

    # --- requests ---

    def meta(self):
        """The _meta every request carries (MCP 2026-07-28)."""
        return {META_VERSION: self.protocol_version, META_CAPABILITIES: {},
                META_CLIENT: dict(CLIENT_INFO)}

    def request(self, method, params=None, timeout=None):
        """Send a request and wait for its result (a dict). Raises a ClientError."""
        if self.dead is not None:
            raise self.dead
        if self.proc is None:
            raise ClientError('the client is not started')
        timeout = self.timeout if timeout is None else timeout
        request_id = next(self._ids)
        params = dict(params or {}, _meta=self.meta())
        line = json.dumps({'jsonrpc': '2.0', 'id': request_id, 'method': method, 'params': params},
                          separators=(',', ':')).encode() + b'\n'
        slot = _Pending()
        with self._lock:
            if self.dead is not None:
                raise self.dead
            self._pending[request_id] = slot
        if not self._send(line):
            # The process is going: the reader will say how (crash or old 10km).
            slot.event.wait(STOP_GRACE + 3)
        if not slot.event.wait(timeout):
            with self._lock:
                self._pending.pop(request_id, None)
            if slot.reply is None:
                self._send(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/cancelled',
                                       'params': {'requestId': request_id,
                                                  'reason': 'timed out'}}).encode() + b'\n')
                raise CallTimeout(f'{method}: no reply within {timeout:g} s')
        reply = slot.reply
        if isinstance(reply, ClientError):
            raise reply
        if 'error' in reply:
            raise self._error(method, reply['error'])
        result = reply.get('result')
        if not isinstance(result, dict):
            raise ProtocolError(f'{method}: the reply has no result object')
        return result

    def _send(self, data):
        with self._write_lock:
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def _error(self, method, error):
        if not isinstance(error, dict):
            return ProtocolError(f'{method}: malformed error reply: {error!r}')
        code, message, data = error.get('code'), str(error.get('message', '')), error.get('data')
        if code == UNSUPPORTED_PROTOCOL_VERSION:
            data = data if isinstance(data, dict) else {}
            return VersionMismatchError(data.get('supported'),
                                        data.get('requested', self.protocol_version))
        return ProtocolError(f'{method}: {message}', code, data)

    def discover(self):
        """server/discover: checks the server supports mtv's revision; the result."""
        result = self.request('server/discover')
        supported = result.get('supportedVersions')
        if not isinstance(supported, list) or self.protocol_version not in supported:
            raise VersionMismatchError(supported if isinstance(supported, list) else [],
                                       self.protocol_version)
        self.server_info = (result.get('_meta') or {}).get(META_SERVER)
        self.instructions = result.get('instructions')
        self.capabilities = result.get('capabilities')
        return result

    def list_tools(self):
        """tools/list: the tools, by name in list order (also kept in self.tools)."""
        result = self.request('tools/list')
        tools = result.get('tools')
        if not isinstance(tools, list) or not all(isinstance(t, dict) and isinstance(t.get('name'), str)
                                                  for t in tools):
            raise ProtocolError('tools/list: the reply has no list of named tools')
        self.tools = {t['name']: t for t in tools}
        return self.tools

    def call(self, name, arguments=None, timeout=None):
        """tools/call: the tool's structuredContent. Raises ToolError for isError."""
        result = self.request('tools/call', {'name': name, 'arguments': dict(arguments or {})},
                              timeout)
        if result.get('isError'):
            texts = [c.get('text', '') for c in result.get('content') or []
                     if isinstance(c, dict) and c.get('type') == 'text']
            data = result.get('structuredContent')
            raise ToolError(name, '\n'.join(t for t in texts if t) or f'{name} failed',
                            data if isinstance(data, dict) else None)
        data = result.get('structuredContent')
        if not isinstance(data, dict):
            raise ProtocolError(f'{name}: the result has no structuredContent')
        return data

    # --- the reader threads ---

    def _read_stdout(self):
        out = self.proc.stdout
        reason = None
        try:
            for line in iter(out.readline, b''):
                self._got_output = True
                if not line.strip():
                    continue
                try:
                    message = json.loads(line.decode('utf-8'))
                except ValueError:
                    reason = ProtocolError(f'the server wrote something that is not JSON-RPC: '
                                           f'{line[:200]!r}')
                    break
                self._dispatch(message)
        except (OSError, ValueError):
            pass
        finally:
            out.close()
        if reason is not None:  # stdout can't be trusted any more: stop the server
            log.warning('%s: %s', self.name, reason)
            with self._lock:
                if self.dead is None:
                    self.dead = reason
            self.proc.kill()
        try:
            code = self.proc.wait(STOP_GRACE + 3)
        except subprocess.TimeoutExpired:
            code = None
        with self._lock:
            if self.dead is None:
                if code is not None and code > 0 and not self._got_output:
                    if self._err_reader is not None:
                        self._err_reader.join(1.0)       # its last stderr lines, for the reason
                    self.dead = OldTenkmError(code, self.argv, self._stderr_tail)
                elif code is None:
                    self.dead = ServerDied("the loop's MCP server closed its output")
                else:
                    self.dead = ServerDied(f"the loop's MCP server exited (status {code})", code)
            dead = self.dead
        self._fail_pending(dead)

    def _dispatch(self, message):
        if not isinstance(message, dict):
            log.warning('%s: ignored a message that is not an object: %r', self.name, message)
            return
        if 'method' in message:
            # The server sends no requests or notifications we use (M22): refuse
            # requests so it isn't left waiting, ignore notifications.
            if 'id' in message:
                self._send(json.dumps({'jsonrpc': '2.0', 'id': message['id'],
                                       'error': {'code': METHOD_NOT_FOUND,
                                                 'message': 'mtv serves no requests'}}).encode()
                           + b'\n')
            return
        request_id = message.get('id')
        with self._lock:
            slot = self._pending.pop(request_id, None) if isinstance(request_id, int) else None
        if slot is None:
            if 'error' in message:
                log.warning('%s: error reply to no pending request: %r', self.name, message['error'])
            return
        slot.reply = message
        slot.event.set()

    def _read_stderr(self):
        err = self.proc.stderr
        try:
            for line in iter(err.readline, b''):
                text = line.decode('utf-8', 'replace').rstrip('\n')
                if text:
                    self._stderr_tail.append(text)
                    log.info('%s: %s', self.name, text)
        except (OSError, ValueError):
            pass
        finally:
            err.close()

    def _fail_pending(self, error):
        with self._lock:
            pending, self._pending = self._pending, {}
        for slot in pending.values():
            slot.reply = error
            slot.event.set()


# --- restarts --------------------------------------------------------------------

class Backoff:
    """Delays between restarts: first, 2*first, 4*first ... capped at `cap` seconds."""

    def __init__(self, first=1.0, cap=60.0):
        self.first, self.cap = first, cap
        self.failures = 0

    def failed(self):
        """Record a failure; the seconds to wait before the next attempt."""
        delay = min(self.cap, self.first * (2 ** self.failures))
        self.failures += 1
        return delay

    def reset(self):
        self.failures = 0


class Reconnector:
    """Keeps one live client for a loop, restarting it with backoff.

    connect() returns a started Client or raises a ClientError. get() returns the
    live client, connecting when the time has come; while waiting it raises the
    last error at once (so the loop shows as unavailable, with the reason). A
    client that stayed up for `backoff.cap` seconds or more resets the backoff."""

    def __init__(self, connect, backoff=None, clock=time.monotonic):
        self.connect = connect
        self.backoff = backoff or Backoff()
        self.clock = clock
        self.current = None
        self.error = None
        self.next_try = 0.0
        self._connected_at = None
        self._lock = threading.Lock()

    def get(self):
        with self._lock:
            c = self.current
            if c is not None and c.alive:
                return c
            now = self.clock()
            if c is not None:  # it died: wait before replacing it
                self.current = None
                self.error = c.dead or ServerDied("the loop's MCP server stopped")
                c.close()  # release its pipes (the process has gone, or is killed)
                if self._connected_at is not None and now - self._connected_at >= self.backoff.cap:
                    self.backoff.reset()
                self.next_try = now + self.backoff.failed()
            if now < self.next_try:
                raise self.error
            try:
                self.current = self.connect()
            except ClientError as e:
                self.error = e
                self.next_try = self.clock() + self.backoff.failed()
                raise
            self._connected_at = self.clock()
            self.error = None
            return self.current

    def retry_in(self):
        """Seconds until the next attempt (0 when one would be made now)."""
        return max(0.0, self.next_try - self.clock())

    def close(self):
        with self._lock:
            if self.current is not None:
                self.current.close()
                self.current = None
