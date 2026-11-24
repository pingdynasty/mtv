# mtv, the monkey televisor

A web console for [10km](https://github.com/pingdynasty/10km) loops: escalations, the current
cycle, sessions, repositories, history, cost and metrics, with a small set of operator actions.

mtv is an MCP client of every loop it watches: each loop's own `10km mcp` serves its state and
operator actions (MCP revision 2026-07-28, over stdio), and mtv reads no loop files itself. It
needs loops on a 10km that has `10km mcp`; an older loop is shown as needing a 10km update.
Python 3.9+, standard library only. The page bundles its chart library
(Apache ECharts) and works offline. Demo: [tenkm.org](https://tenkm.org/).

## Install

    pip install git+https://github.com/pingdynasty/mtv     # or: python3 -m pip install .
    mtv --help

Or run it from a checkout without installing: `python3 -m mtv`.

## Run it

    mtv ~/loops/myloop                       # read-only, http://127.0.0.1:8710/
    mtv ~/loops/a ~/loops/b --open           # several loops, with a switcher
    mtv --allow-actions ~/loops/myloop

Or put the loops in a settings file, `~/.config/mtv/config.json` (or `$MTV_CONFIG`, or `--config`):

```json
{
  "loops": [
    {"name": "alpha", "root": "~/loops/alpha"},
    {"name": "beta",  "root": "~/loops/beta"}
  ],
  "allow_actions": false,
  "operator": "alice"
}
```

| Setting | Default | Meaning |
|---|---|---|
| `loops` | `[]` | Loop roots (the folder holding `.10km/`), with optional names. Command-line roots are added. |
| `tenkm` | none | Optional override: serve every local loop with this 10km checkout (`<tenkm>/bin/10km mcp`, with `LOOP_ROOT=<root>`) instead of its own `central/loop`. |
| `host`, `port` | `127.0.0.1`, `8710` | Where to listen. |
| `allow_actions` | `false` | Enable the buttons that change a loop. While off, loops' servers start with `--read-only`. |
| `read_only` | `false` | (`--read-only`) Start every loop's server with `--read-only`: no write tools, so no actions even with `allow_actions`. |
| `operator` | `$USER` | Name recorded with each action, and appended to escalation answers. |
| `token_env` | `MTV_TOKEN` | Environment variable holding the access token for non-local requests. Generated and printed at startup if unset. |
| `state_dir` | `~/.local/state/mtv` | Where mtv keeps its action log (`actions.jsonl`). |

## How mtv reaches a loop

For each loop, mtv starts the loop's own MCP server, `<root>/central/loop/bin/10km mcp`, when it
first needs the loop, and keeps one running per loop. 10km reads the loop's `host.env` and
`config.env` itself; mtv sources nothing. The server runs with mtv's environment, less
`LOOP_ROOT`, `MSM_DB`, `LOOP_SESSION`, `USAGE_LOG`, `MSM_LOG` and mtv's token, so it acts as the
operator. Each page request is a tool call (`loop.live`, `cycles.list`, ...), and the live view is
refreshed when `loop.changes` says the loop changed.

If the server exits, mtv restarts it after 1, 2, 4 ... up to 60 seconds; meanwhile the page shows
the loop as unavailable, with the reason. A loop whose `10km mcp` exits before answering (a 10km
from before `mcp`) is shown as needing a 10km update, with the command to merge it; a server
that speaks another MCP revision is shown with both revisions.

## Actions

With `--allow-actions`, the page can answer or resolve escalations, add backlog items, stop, kill,
start, resume, dispatch and mark a session done. Each is a call of one of the loop server's write
tools (`issues.answer`, `loop.kill`, `sessions.done`, ...), which runs the loop's own `msm` or
`10km` command, so the commands' own checks apply (for example, resume is refused while a blocking
escalation is open). Answers and resolutions pass the `operator` name, and 10km appends
`(by <operator> via mtv)`. Every action is logged with the operator's name in `actions.jsonl`.
Starting an operator session from the page is not available yet; `10km doctor` and
`10km metrics` have no tool yet and run from a shell.

mtv trusts a watched loop as much as it trusts itself: the loop's code runs with mtv's user and
in mtv's environment. Run mtv inside the same sandbox as the loop, not outside it (see below).

## Security

- mtv listens on 127.0.0.1 by default and serves requests from this machine without a token.
- On any other address, requests need a token: `Authorization: Bearer …`, or open the page once
  with `?token=<token>`, which sets a cookie.
  - **`$MTV_TOKEN` set** (or the variable named by `token_env`): that token is used and never printed.
  - **Not set:** mtv generates one for the run and prints it with a login link, so
    `docker logs <container>` shows it. It changes on every restart.
  - **`--no-token`:** no access control at all. Anyone who can reach the port can use mtv,
    including its actions if they're enabled. Use it only behind a proxy or network that does its
    own authentication.
- Action requests from another origin are refused.
- For HTTPS, put mtv behind a reverse proxy (for example Caddy or nginx).

## Where to run it

Because mtv runs the loop's own code, it belongs in the loop's sandbox:

- **Same VM or host, same user as the loop:** the loop's code runs with exactly the constraints
  the loop already has. This is the recommended setup. Note that anything running as that user,
  including the loop's agents, can read mtv's environment (`/proc/<pid>/environ` on Linux), so
  treat `$MTV_TOKEN` as readable by the loop.
- **Inside the loop's container** (`docker exec -d myloop mtv /home/monkey/loop --host 0.0.0.0`,
  with the port published to `127.0.0.1`): the same, plus the container's limits.
- **On the host, for a container loop:** bind-mount the loop folder
  (`-v ~/loops/myloop:/home/monkey/loop`) and keep actions off: the loop's `10km mcp` would run
  on the host, not in the container. Reaching it through `docker exec -i`, with no bind mount,
  is planned (see the roadmap).
- **A separate sidecar container** is a different sandbox from the loop's. Keep it read-only.

SQLite in WAL mode needs write access to `.10km/` even for reading (for its `-shm` file), so run
mtv, whose user runs a local loop's `10km mcp`, as the loop's user (uid 1000 in the 10km image)
or group.

## Development

    make test        # unit tests (standard library only)
    make smoke       # optional browser smoke test (needs: pip install playwright && playwright install chromium)
    make conformance # mtv's MCP client against a server built on the official MCP SDK (needs MCP_SDK_PYTHON)
    make parity      # a real `10km mcp` against mtv 0.1's golden files (needs a 10km checkout)

`make conformance` runs mtv's client under `python3` against `tests/sdk_server.py`, which runs
under `$MCP_SDK_PYTHON`, the Python of a virtualenv with the official MCP SDK (`mcp` 2.3.0+, MCP
2026-07-28; test-only, no network). Without it, the target fails with exit 2 and says so.

`make parity` checks that a real `10km mcp` serves what mtv 0.1 showed: `tests/parity.py` builds
each fixture loop, starts `<10km>/bin/10km mcp` on it through `mtv/client.py`, makes one call
per golden file in `tests/golden/<fixture>/` and compares the output with the file (after
undoing 10km's stated differences from 0.1 and normalising paths, `alive` and the time). It also
fails if a read tool has no golden file with content. The 10km is `$TENKM` if set, else the
sibling checkout `../10km`; without one that has `mcp`, the target fails with exit 2 and says so.
`make test` doesn't need a 10km.

`scripts/isolated <command>` runs a command cut off from any live 10km loop: `LOOP_ROOT`,
`MSM_DB`, `USAGE_LOG`, `MSM_LOG` and `LOOP_SESSION` unset, a fresh `TMPDIR`, and the loop's
`msm` and `10km` off `PATH`. Run tests through it when working inside a loop:

    scripts/isolated make test

## Roadmap

- Container loops through `docker exec -i … 10km mcp` (an `exec` setting per loop).
- Operator sessions with an agent, started from the page.

The server tests run against fake `10km mcp` servers (`tests/fake_loop_server.py`) that answer
from the golden files, mtv 0.1's output on the synthetic loops of `tests/fixtures.py` (imported
history, Kiro credits, malformed usage lines, sessions whose folder is missing, a loop that has
never run).

Layout:

    mtv/loops.py     one watched loop: its `10km mcp` client, restarted with backoff
    mtv/actions.py   the allowed actions as write-tool calls, and the action log
    mtv/client.py    MCP client for a loop's `10km mcp`
    mtv/server.py    HTTP server: page, JSON API per loop (routes as tool calls), auth
    mtv/cli.py       command line and settings
    mtv/static/      the page and its bundled chart library

## License

mtv is MIT licensed: see LICENSE. Apache ECharts (`mtv/static/vendor/echarts.min.js`) is
Apache-2.0: see `mtv/static/vendor/ECHARTS-LICENSE` and `ECHARTS-NOTICE`.
