"""`make conformance`: mtv's MCP client against a server built on the official SDK.

    MCP_SDK_PYTHON=/path/to/venv/bin/python python3 tests/conformance.py

Runs under mtv's Python (standard library); only the server (tests/sdk_server.py)
runs under MCP_SDK_PYTHON. Checks that mtv's client discovers the server
(MCP 2026-07-28, serverInfo), lists its tools, calls them and gets their
structuredContent, sees isError as a ToolError, reports a revision mismatch as
such (naming both revisions), and reports a tool it needs that isn't listed.
Exits 0 when all is well, 1 with the reasons, 2 when MCP_SDK_PYTHON is unset or
its SDK can't be imported. No network.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from mtv.client import (PROTOCOL_VERSION, Client, ClientError, MissingToolsError,  # noqa: E402
                        ProtocolError, ToolError, VersionMismatchError)

SERVER = os.path.join(HERE, 'sdk_server.py')
TOOLS = ['loop.changes', 'loop.live', 'echo', 'fail']


def die(message, code=2):
    print(f'conformance: {message}', file=sys.stderr)
    sys.exit(code)


class Checks:
    def __init__(self):
        self.failures = []

    def __call__(self, ok, what):
        print(f"{'ok  ' if ok else 'FAIL'} {what}")
        if not ok:
            self.failures.append(what)


def calls(c, check):
    """Discover, list and call on a started client."""
    check(bool(c.server_info) and c.server_info.get('name') == 'sdk-conformance',
          f'discover: serverInfo {c.server_info}')
    check('tools' in (c.capabilities or {}), f'discover: capabilities {c.capabilities}')
    check(list(c.tools) == TOOLS, f'tools/list: {list(c.tools)}')
    first = c.call('loop.changes')
    check(first.get('changed') is True and isinstance(first.get('token'), str),
          f'loop.changes(): {first}')
    again = c.call('loop.changes', {'since': first.get('token')})
    check(again == {'token': first.get('token'), 'changed': False},
          f'loop.changes(since=token): {again}')
    check(c.call('loop.live').get('id') == 'alpha', 'loop.live')
    check(c.call('echo', {'text': 'hello'}) == {'text': 'hello'}, 'echo')
    try:
        c.call('fail')
        check(False, 'fail: no isError')
    except ToolError as e:
        check('conformance failure' in str(e), f'fail: isError: {e}')
    try:  # the SDK reports an unknown tool as isError; 10km uses -32602
        c.call('no.such.tool')
        check(False, 'unknown tool: no error')
    except (ToolError, ProtocolError) as e:
        check(True, f'unknown tool: {type(e).__name__}: {e}')
    check(c.alive, 'client alive after errors')


def main():
    sdk = os.environ.get('MCP_SDK_PYTHON')
    if not sdk:
        die('MCP_SDK_PYTHON is not set; set it to the Python of a virtualenv with the official '
            'MCP SDK (mcp 2.3.0+, MCP 2026-07-28)')
    try:
        probe = subprocess.run([sdk, '-c', 'import mcp.server.mcpserver'], capture_output=True,
                               text=True, stdin=subprocess.DEVNULL)
    except OSError as e:
        die(f"can't run MCP_SDK_PYTHON={sdk}: {e}")
    if probe.returncode != 0:
        die(f"the official MCP SDK isn't importable from MCP_SDK_PYTHON={sdk}: "
            f"{(probe.stderr.strip().splitlines() or ['?'])[-1]}")
    argv = [sdk, SERVER]
    env = {k: v for k, v in os.environ.items()
           if k not in ('LOOP_ROOT', 'MSM_DB', 'LOOP_SESSION', 'USAGE_LOG', 'MSM_LOG')}
    check = Checks()

    try:
        with Client(argv, required_tools=TOOLS, env=env, name='sdk', timeout=30) as c:
            calls(c, check)
    except (ClientError, ToolError) as e:
        check(False, f'discover, list and call: {type(e).__name__}: {e}')

    try:
        Client(argv, env=env, name='sdk', protocol_version='2025-11-25').start().close()
        check(False, 'revision mismatch: not reported')
    except VersionMismatchError as e:
        check(e.supported == [PROTOCOL_VERSION] and e.requested == '2025-11-25'
              and PROTOCOL_VERSION in str(e) and '2025-11-25' in str(e),
              f'revision mismatch: {e}')
    except ClientError as e:
        check(False, f'revision mismatch: reported as {type(e).__name__}: {e}')

    try:
        Client(argv, required_tools=('loop.live', 'issues.list'), env=env, name='sdk').start().close()
        check(False, 'missing tool: not reported')
    except MissingToolsError as e:
        check(e.missing == ['issues.list'], f'missing tool: {e}')
    except ClientError as e:
        check(False, f'missing tool: reported as {type(e).__name__}: {e}')

    print(f"conformance: {'FAILED' if check.failures else 'OK'} (MCP {PROTOCOL_VERSION}, mtv client "
          f"on {sys.executable}, SDK server on {sdk})")
    return 1 if check.failures else 0


if __name__ == '__main__':
    sys.exit(main())
