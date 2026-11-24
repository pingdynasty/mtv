# Changelog

## Unreleased

- `scripts/isolated <command>`: runs a command (such as `make test`) cut off from any live 10km
  loop, with its tests in `make test`.
- `mtv/client.py`: an MCP (revision 2026-07-28) stdio client for a loop's `10km mcp`, with
  pipelined calls, per-call time-outs, clear errors for an old 10km, a revision mismatch, a
  crash, a missing tool and protocol errors, and restart with backoff. Not used by the server
  yet. Tested against a fake server (`make test`) and a server built on the official MCP SDK
  (`make conformance`, needs `MCP_SDK_PYTHON`).
- `make parity`: a real `10km mcp` (`$TENKM`, else `../10km`), driven by `mtv/client.py`, must
  give mtv 0.1's output (the golden files) on every fixture loop, and every read tool must have
  a golden file with content.
- mtv is now an MCP client of every loop: each `/api/<loop>/...` route is a tool call of the
  loop's own `10km mcp` (`<root>/central/loop/bin/10km mcp`, or `<tenkm>/bin/10km mcp` with
  `LOOP_ROOT` when `tenkm` is set), with the limits 0.1 used, so the API and the page are
  unchanged. One server per loop, started on demand and restarted after 1, 2, 4 ... 60 s; the loop
  shows as unavailable with the reason meanwhile, as "needs a 10km update" (with the merge command)
  for a 10km without `mcp`, or naming both MCP revisions on a mismatch. The live view's ETag
  follows `loop.changes`.
- Removed: `mtv/data.py` (mtv reads no loop files) and the subprocess runner with its `host.env`
  sourcing. Actions are write-tool calls; the action log (`actions.jsonl`) keeps 0.1's fields.
  10km appends the operator's name to answers. Starting an operator session from the page
  (0.1's no-agent launch) is gone until one-shot sessions arrive; `10km doctor` from the page
  answers "not available".
- `--read-only` (`read_only`): start every loop's server with `--read-only`. Servers also start
  read-only while actions are off.
- Operator sessions from the console (spec §4, task A): `--allow-sessions` (`allow_sessions`,
  default off, needs `allow_actions`) enables the launch page, which starts a one-shot session
  with your instructions (`sessions.start_one_shot`: `10km session start <user> --detach --
  <message>`) and opens its page; 0.1's no-agent launch is removed. Launch requests are refused
  (403) without both settings. New actions `session-stop` (`sessions.stop_agent`) and
  `session-cancel` (`sessions.cancel`) work with `allow_actions` alone, and are logged in
  `actions.jsonl`. An operator session's page shows its state (running, agent exited, done and
  waiting for the Curator, merged with its commits, escalated), its worktrees per repo (branch,
  ahead/behind, uncommitted files, diffstat), its agent.log while the agent runs, and stop agent,
  mark done and cancel session buttons with confirmations. The dashboard lists active operator
  sessions. New routes: `/api/<loop>/worktrees?name=` (`sessions.worktrees`),
  `/api/<loop>/opsession?name=` and `/api/<loop>/opsessions`.
- Interactive operator sessions (spec §4, task B): the launch page's *interactive* choice starts
  one (`sessions.start_interactive`) and opens its page, which shows the agent's terminal:
  xterm.js when `mtv/static/vendor/xterm.js` and `xterm.css` are there (not bundled yet; see the
  README), else read-only plain text. The page replays the last 1 MB of terminal.log, polls
  from its offset (250 ms while visible and busy, backing off), sends keystrokes and its size,
  and on exit shows the exit code and *restart agent* (`sessions.restart_interactive`). One tab
  types at a time, holding a writer lease from mtv's server; other tabs are read-only with
  *take over*. New route `/api/<loop>/terminal?name=&offset=&max_bytes=` (or `&replay=1`;
  `sessions.terminal_read`, 64 KB polls, at most 1 MB); new actions `session-start-interactive`,
  `session-restart`, `terminal-write`, `terminal-resize` and `terminal-lease`, which need
  `allow_actions` and `allow_sessions` (403 otherwise; a write without the lease is 409). The
  action log records a terminal opened (first keystroke or take-over) and by whom, never the
  keystrokes. An interactive session's exit code comes from `sessions.terminal_read`. Static
  files are served with fixed content types for `.js` and `.css`.
- Container loops: a loop's settings may have `exec`, a command prefix such as
  `["docker", "exec", "-i", "beta"]`; mtv then runs `<exec...> <root>/central/loop/bin/10km mcp
  [--read-only]`, `root` being the loop as the exec command sees it (used as written, not
  checked on the host). `tenkm` doesn't apply to such loops; two loops are the same only when
  both `exec` and `root` match. Restarts and "needs a 10km update" work through the prefix,
  whose merge commands and last error the message gives. The settings page and mtv's startup
  lines show the prefix.
- *Run 10km metrics* buttons call `metrics.report(cycle?)` (10km's M109) instead of answering
  "not available"; it is a read, so it works with actions off and on a `--read-only` server.

- xterm.js 6.0.0 and its fit addon 0.11.0 are bundled in `mtv/static/vendor/` (MIT; licences
  and `XTERM-NOTICE`, with each file's sha256, next to them), so interactive sessions' terminals
  take input out of the box. The page fits the terminal to its box with the addon and sends the
  fitted size; plain text remains the fallback when the files are missing.
- Session page: the exit code is `sessions.get`'s (10km's M110) for one-shot and interactive
  sessions ("agent exited 3", also on the dashboard's panel); a cancelled session (M111) has
  its own state, with when, by whom and each kept branch with its last commit, and no buttons.

## 0.1.0 (2026-11-23)

First release as mtv (previously the 10km console).

- Watches one or more loops in local folders or shared volumes, with a loop switcher.
- Dashboard with escalations first, loop controls, current cycle, repositories and sessions.
- History of cycles and issues (paged, searchable), audits, goals and plan, status report.
- Cost and metrics per month, day, hour or cycle; Kiro credits shown beside dollars; sessions
  timeline from the last hour to project start.
- Actions run each loop's own 10km (central/loop/bin, host.env sourced), with an action log;
  "tenkm" overrides the installation for all loops.
- Token for non-local access, generated and printed at startup when $MTV_TOKEN isn't set; settings in JSON.
- Charts with Apache ECharts, bundled for offline use (replaces Highcharts).
- Sessions timeline with a range slider, worker lanes; per-hour axes with dates.
- Loop controls stop, kill, start, resume and dispatch, each confirmed.
- 'Needs you' counts only escalations assigned to the operator.
- MIT licence; pip-installable with an `mtv` command.
