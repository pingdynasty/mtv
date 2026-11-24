"""A fake MCP 2026-07-28 server on stdio, for mtv's client tests. Standard library.

    python3 tests/fake_mcp_server.py [--mode MODE] [--record FILE] [--drop TOOL]...
                                     [--supported V[,V...]] [--stderr TEXT]

Modes:
    normal    (default) answers server/discover, tools/list and tools/call
    old       a 10km without `mcp`: usage on stderr, exit 1, nothing on stdout
    mismatch  every request gets -32022 (supported: --supported, default 2099-01-01)
    garbage   writes a line that isn't JSON on the first request

--supported changes server/discover's supportedVersions in normal mode (a
mismatch reported by discover rather than by -32022). --drop leaves a tool out
of tools/list. --record appends every line received, as received, to FILE.
--stderr writes TEXT to stderr at start.

Tools: loop.live (a fixed object), echo (returns its arguments), fail (isError),
slow {secs} (sleeps, then returns), crash {code} (exits mid-call), loop.changes
{since?}. Each tools/call runs on its own thread, so a slow call doesn't block
the others; replies carry their request's id and may come out of order.
"""
import argparse
import json
import os
import sys
import threading
import time

VERSION = '2026-07-28'
SERVER_INFO = {'name': 'fake-10km', 'version': '0.0-test'}
META_VERSION = 'io.modelcontextprotocol/protocolVersion'
META_CAPABILITIES = 'io.modelcontextprotocol/clientCapabilities'

OBJ = {'type': 'object'}
TOOLS = [
    {'name': 'loop.live', 'description': 'live', 'inputSchema': OBJ, 'outputSchema': OBJ},
    {'name': 'loop.changes', 'description': 'changes', 'outputSchema': OBJ,
     'inputSchema': {'type': 'object', 'properties': {'since': {'type': ['string', 'null']}}}},
    {'name': 'echo', 'description': 'echo', 'inputSchema': OBJ, 'outputSchema': OBJ},
    {'name': 'fail', 'description': 'fail', 'inputSchema': OBJ, 'outputSchema': OBJ},
    {'name': 'slow', 'description': 'slow', 'outputSchema': OBJ,
     'inputSchema': {'type': 'object', 'properties': {'secs': {'type': 'number'}}}},
    {'name': 'crash', 'description': 'crash', 'outputSchema': OBJ,
     'inputSchema': {'type': 'object', 'properties': {'code': {'type': 'integer'}}}},
]

out_lock = threading.Lock()


def send(message):
    with out_lock:
        sys.stdout.write(json.dumps(message) + '\n')
        sys.stdout.flush()


def result(request_id, value):
    value = dict(value, resultType='complete', _meta={'io.modelcontextprotocol/serverInfo': SERVER_INFO})
    send({'jsonrpc': '2.0', 'id': request_id, 'result': value})


def error(request_id, code, message, data=None):
    err = {'code': code, 'message': message}
    if data is not None:
        err['data'] = data
    send({'jsonrpc': '2.0', 'id': request_id, 'error': err})


def tool_result(data):
    return {'content': [{'type': 'text', 'text': 'ok'}], 'structuredContent': data, 'isError': False}


def call(request_id, name, arguments):
    if name == 'loop.live':
        result(request_id, tool_result({'id': 'alpha', 'name': 'alpha', 'cycle': None}))
    elif name == 'loop.changes':
        result(request_id, tool_result({'token': 't1', 'changed': arguments.get('since') != 't1'}))
    elif name == 'echo':
        result(request_id, tool_result({'arguments': arguments}))
    elif name == 'fail':
        result(request_id, {'content': [{'type': 'text', 'text': "Can't read loop.db: no such file"}],
                            'isError': True})
    elif name == 'slow':
        time.sleep(float(arguments.get('secs', 1)))
        result(request_id, tool_result({'slept': arguments.get('secs', 1)}))
    elif name == 'crash':
        sys.stderr.write('fake: crashing\n')
        sys.stderr.flush()
        os._exit(int(arguments.get('code', 3)))
    else:
        error(request_id, -32602, f'Unknown tool: {name}')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--mode', default='normal', choices=['normal', 'old', 'mismatch', 'garbage'])
    p.add_argument('--record')
    p.add_argument('--drop', action='append', default=[])
    p.add_argument('--supported')
    p.add_argument('--stderr')
    a = p.parse_args()

    if a.stderr:
        sys.stderr.write(a.stderr + '\n')
        sys.stderr.flush()
    if a.mode == 'old':
        sys.stderr.write('usage: 10km <command> [args]\n  commands: init start pause resume status\n')
        sys.exit(1)
    supported = a.supported.split(',') if a.supported else None

    for line in sys.stdin:
        if a.record:
            with open(a.record, 'a') as f:
                f.write(line if line.endswith('\n') else line + '\n')
        if not line.strip():
            continue
        message = json.loads(line)
        if 'id' not in message:
            continue  # notifications: no reply
        rid, method, params = message['id'], message.get('method'), message.get('params') or {}
        meta = params.get('_meta') or {}
        if a.mode == 'garbage':
            sys.stdout.write('this is not json\n')
            sys.stdout.flush()
            continue
        if a.mode == 'mismatch':
            error(rid, -32022, 'Unsupported protocol version',
                  {'supported': supported or ['2099-01-01'], 'requested': meta.get(META_VERSION)})
            continue
        if META_VERSION not in meta or META_CAPABILITIES not in meta:
            error(rid, -32602, 'Invalid params: _meta is required')
            continue
        if meta[META_VERSION] != VERSION:
            error(rid, -32022, 'Unsupported protocol version',
                  {'supported': [VERSION], 'requested': meta[META_VERSION]})
            continue
        if method == 'server/discover':
            result(rid, {'supportedVersions': supported or [VERSION], 'capabilities': {'tools': {}},
                         'instructions': 'fake loop alpha', 'ttlMs': 0, 'cacheScope': 'private'})
        elif method == 'tools/list':
            result(rid, {'tools': [t for t in TOOLS if t['name'] not in a.drop], 'ttlMs': 0,
                         'cacheScope': 'private'})
        elif method == 'tools/call':
            threading.Thread(target=call, args=(rid, params.get('name'), params.get('arguments') or {}),
                             daemon=True).start()
        else:
            error(rid, -32601, f'Method not found: {method}')


if __name__ == '__main__':
    main()
