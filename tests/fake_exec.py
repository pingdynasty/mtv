"""A fake exec prefix (as `docker exec -i <container>`), for container-loop tests.

    python3 tests/fake_exec.py --map /in/container=/on/host [--record FILE] [--down] CONTAINER CMD...

Drops its own arguments and execs CMD with the --map prefix of each argument rewritten
(the loop's root as the container sees it becomes a host temporary directory), as
docker would run CMD inside the container. --record appends one JSON line per run:
{"exec": [CONTAINER, CMD...], "env": [the names in its environment]}. --down acts
as docker for a stopped container: an error on stderr, exit 1, nothing on stdout.
Standard library only.
"""
import argparse
import json
import os
import sys


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--map', required=True)
    p.add_argument('--record')
    p.add_argument('--down', action='store_true')
    p.add_argument('container')
    p.add_argument('cmd', nargs=argparse.REMAINDER)
    a = p.parse_args()
    inside, host = a.map.split('=', 1)
    if a.record:
        with open(a.record, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'exec': [a.container] + a.cmd, 'env': sorted(os.environ)}) + '\n')
    if a.down:
        sys.stderr.write(f'Error response from daemon: container {a.container} is not running\n')
        sys.exit(1)
    cmd = [host + c[len(inside):] if c == inside or c.startswith(inside + '/') else c for c in a.cmd]
    os.execv(cmd[0], cmd)


if __name__ == '__main__':
    main()
