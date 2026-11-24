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
    {"name": "beta",  "exec": ["docker", "exec", "-i", "beta"], "root": "/home/monkey/loop"}
  ],
  "allow_actions": false,
  "operator": "alice"
}
```

| Setting | Default | Meaning |
|---|---|---|
| `loops` | `[]` | Loop roots (the folder holding `.10km/`), with optional names. Command-line roots are added. A loop may have an `exec` prefix (see [Container loops](#container-loops)): its `root` is then the loop as the exec command sees it. Two entries are the same loop when both `exec` and `root` match. |
| `tenkm` | none | Optional override: serve every local loop with this 10km checkout (`<tenkm>/bin/10km mcp`, with `LOOP_ROOT=<root>`) instead of its own `central/loop`. It doesn't apply to loops with `exec`. |
| `host`, `port` | `127.0.0.1`, `8710` | Where to listen. |
| `allow_actions` | `false` | Enable the buttons that change a loop. While off, loops' servers start with `--read-only`. |
| `allow_sessions` | `false` | (`--allow-sessions`) Also let the console start operator sessions and their agents (the launch page). Needs `allow_actions`; see [Operator sessions](#operator-sessions). |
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

### Container loops

A loop in a container is reached through an `exec` prefix, a non-empty list of strings, instead
of a bind mount:

```json
{"name": "beta", "exec": ["docker", "exec", "-i", "beta"], "root": "/home/monkey/loop"}
```

mtv then runs `docker exec -i beta /home/monkey/loop/central/loop/bin/10km mcp` (with
`--read-only` when mtv's servers are read-only), so the loop's 10km runs inside the container,
with its limits. `root` is the loop's path as the exec command sees it (inside the container):
mtv uses it as written, without expanding `~`, making it absolute or checking it on the host,
and never reads the loop's files itself. `tenkm` doesn't apply. Use `-i` and not `-t`: mtv speaks
to the server over its stdin and stdout. The exec command gets mtv's environment less the loop and
session variables above (`docker exec` passes none of it into the container). Restarts and "needs
a 10km update" work as for a local loop; that message gives the merge commands through the exec
prefix, and, since a failing exec command (say, a stopped container) also exits before answering,
the exec command's last error. Any command that runs its arguments with stdio attached works as a
prefix, such as `["ssh", "loophost"]`. The settings page shows the prefix.

## Actions

With `--allow-actions`, the page can answer or resolve escalations, add backlog items, stop, kill,
start, resume, dispatch and mark a session done. Each is a call of one of the loop server's write
tools (`issues.answer`, `loop.kill`, `sessions.done`, ...), which runs the loop's own `msm` or
`10km` command, so the commands' own checks apply (for example, resume is refused while a blocking
escalation is open). Answers and resolutions pass the `operator` name, and 10km appends
`(by <operator> via mtv)`. Every action is logged with the operator's name in `actions.jsonl`.
*Run 10km metrics* (on the cost and metrics page, and per cycle) calls the read tool
`metrics.report` (with the cycle), so it works with actions off and on a `--read-only` server; a
10km without that tool is reported as needing an update. `10km doctor` has no tool yet and runs
from a shell.

### Operator sessions

An operator session is a session with a worktree of every repo on its own branch and your agent
(`OPERATOR_AGENT`) working in it; when it is marked done, the Curator merges it (10km's
`docs/usage.md`). The console has no session without an agent.

- **Launch** (needs `--allow-sessions` and `--allow-actions`): the launch page takes your
  username and the instructions (required), shows the command it runs,
  `10km session start <user> --detach -- <instructions>` (the tool `sessions.start_one_shot`),
  and opens the new session's page. The agent runs unattended in the background, with its
  harness's permission checks off, as the loop's agents do; closing the browser doesn't stop it.
- **Session page**: its state (running; agent exited; done, waiting for the Curator; merged,
  with its commits on main; escalated, when an open issue names it), and per repo its branch,
  commits ahead and behind, uncommitted files and diffstat (`sessions.worktrees`); agent.log,
  refreshed while the agent runs. With actions on: *stop agent* (`10km session stop`),
  *mark done* (`10km session done`) and *cancel session* (`10km session cancel`: the work
  isn't merged, uncommitted changes are lost, the branches keep the commits). Their
  confirmations list the uncommitted files that would be lost.
- **Dashboard**: a panel of the operator sessions still in the loop (user, kind, age, state,
  commits ahead, uncommitted files), each linking to its page.

- **Interactive sessions** (the launch page's *interactive* choice; same settings): you talk
  with your agent in a terminal on the session's page. *Start* runs
  `10km session start <user> --terminal --cols N --rows N` (`sessions.start_interactive`,
  sized to fit the page) and opens the session. The agent runs on a pseudo-terminal held in
  the background by 10km, so closing the browser doesn't stop it; opening the page again
  replays the last 1 MB of its terminal.log and carries on. The page reads the terminal every
  250 ms while it is visible and busy, less often when idle or hidden, sends your keystrokes
  (`sessions.terminal_write`) and its size (`sessions.terminal_resize`). When the agent exits,
  the page shows its exit code and *restart agent* (`10km session run <name> --terminal`).
  Only one browser tab types at a time: it holds a writer lease from mtv's server, renewed
  every 5 s and lost after 15 s without renewal; other tabs show the terminal read-only, with
  *take over*. The shared buttons (*stop agent*, *mark done*, *cancel session*) work as for
  one-shot sessions.
- **The terminal emulator** is [xterm.js](https://xtermjs.org/) 6.0.0 with its fit addon
  (`@xterm/addon-fit` 0.11.0), both MIT, bundled unmodified like ECharts and loaded from mtv's
  own server: `mtv/static/vendor/xterm.js`, `xterm.css` and `addon-fit.js`, with their licences
  next to them (`XTERM-LICENSE`, `ADDON-FIT-LICENSE`) and `XTERM-NOTICE` giving each file's
  package, version and sha256. The fit addon sizes the terminal to its box, and mtv sends that
  size to the agent's terminal. If the files are missing, the page shows the terminal as plain
  text (escape sequences stripped), read-only, with a note saying so.

With actions off, or `--read-only`, the console shows sessions' state, worktrees and terminal
output only: no launch, no buttons and no typing. An interactive session's exit code comes
from `sessions.terminal_read`; 10km's tools don't report a one-shot agent's exit code yet, so
its page says "agent exited" without one.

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
- `allow_sessions` is a separate switch, off by default, because a session's agent runs
  unattended with its harness's permission checks off: anyone who can use the console with it
  on can have an agent change the loop's repos. The server refuses (403) any request that
  starts a session or an agent, or types into one, unless both `allow_actions` and
  `allow_sessions` are on; with `allow_actions` alone it can still stop, cancel and mark
  sessions done. The same token and same-origin checks apply as to other actions.
- A terminal is a shell-like channel into an agent with its permission checks off. Typing,
  resizing, *restart agent*, starting an interactive session and taking the writer lease are
  actions: refused (403) without `allow_actions` and `allow_sessions`, from another origin,
  or with `--read-only`; a keystroke without the tab's current lease is refused (409).
  Reading a terminal is like reading agent.log: any authorised viewer can. The action log
  (`actions.jsonl`) records that a terminal was opened for typing (at the first keystroke or a
  take-over), by whom, but never the keystrokes; restarts and starts are logged like other
  actions.
- For HTTPS, put mtv behind a reverse proxy (for example Caddy or nginx).

## Where to run it

Because mtv runs the loop's own code, it belongs in the loop's sandbox:

- **Same VM or host, same user as the loop:** the loop's code runs with exactly the constraints
  the loop already has. This is the recommended setup. Note that anything running as that user,
  including the loop's agents, can read mtv's environment (`/proc/<pid>/environ` on Linux), so
  treat `$MTV_TOKEN` as readable by the loop.
- **Inside the loop's container** (`docker exec -d myloop mtv /home/monkey/loop --host 0.0.0.0`,
  with the port published to `127.0.0.1`): the same, plus the container's limits.
- **On the host, for a container loop:** give the loop an `exec` prefix
  (`["docker", "exec", "-i", "myloop"]`, see [Container loops](#container-loops)), so its
  `10km mcp` runs in the container, with no bind mount. mtv's user then needs access to the
  docker daemon, which is root-equivalent on the host.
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

- Interactive operator sessions: talk with your agent in a terminal on the session page.

The server tests run against fake `10km mcp` servers (`tests/fake_loop_server.py`) that answer
from the golden files, mtv 0.1's output on the synthetic loops of `tests/fixtures.py` (imported
history, Kiro credits, malformed usage lines, sessions whose folder is missing, a loop that has
never run). `tests/op_sessions.py` adds operator sessions in each state (`--sessions`).

Layout:

    mtv/loops.py     one watched loop: its `10km mcp` client, restarted with backoff
    mtv/actions.py   the allowed actions as write-tool calls, and the action log
    mtv/client.py    MCP client for a loop's `10km mcp`
    mtv/server.py    HTTP server: page, JSON API per loop (routes as tool calls), auth
    mtv/cli.py       command line and settings
    mtv/static/      the page and its bundled chart library

## License

mtv is MIT licensed: see LICENSE. Apache ECharts (`mtv/static/vendor/echarts.min.js`) is
Apache-2.0: see `mtv/static/vendor/ECHARTS-LICENSE` and `ECHARTS-NOTICE`. xterm.js, once
bundled (`mtv/static/vendor/xterm.js`, `xterm.css`), is MIT: see `mtv/static/vendor/XTERM-LICENSE`.
