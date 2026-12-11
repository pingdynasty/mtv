# Changelog

## [Unreleased]

## [0.6.0] - 2026-12-11

This release reads 10km 0.6.0's new tools (issue creation and updates, launch backoff, the
budget, gate failures and the host); on older loops those features are hidden or say the
loop needs a 10km update.

### Added

- Issue management with `--allow-actions`, for any issue, not only escalations to the operator:
  an open or answered issue's page has its severity (low, high or blocking: `issues.update`, M117,
  `msm issue update <id> {"severity":…}`), a text, *answer* (open issues) and *resolve* (open or
  answered), the text required; resolving, changing a severity and answering an issue assigned to
  another role ask first. Answers and resolutions pass the `operator` as before. The issues page
  has the severity control in each open or answered row. A loop whose 10km lacks `issues.update`
  has the severity control off on the issue page, with the reason (the issues page shows the
  severity as text); everything else works.
- New issues with `--allow-actions` (`issues.create`, `msm issue create`): *+ backlog* under *+
  launch session* in the sidebar, *new issue* on the issues page and *follow up* on an issue's page
  open the New issue page (`#/newissue`): type (backlog, escalation or any label), for the Planner,
  the Curator or one of the loop's schedules, severity, title (required), description and an
  optional `urgent_if`. It asks first, then opens the new issue's page. A loop whose 10km lacks
  `issues.create` has these off, with the reason.
- Search: a box in the sidebar searches the shown loop's issues, sessions and cycles (each
  kind by its read tool's `q`), with the results grouped by kind at `#/search/<q>`, each
  linking to its page, and *all N matching …* opening the History page filtered by the same
  text.
- The budget on *Cost and metrics*: spent of `budget.total` (`status.get`), what is left, the
  rate of spend per cycle (the last 5 closed cycles with spend) and per day (the last 24 hours
  and 7 days, from `metrics.buckets`), and when it runs out at that rate; or *no budget*,
  *not enough data*, *reached*. Read-only.
- Loop health, from the 10km after 0.5 (M118-M121), each part hidden on a loop whose 10km lacks it:
  - a launch backoff line on the dashboard (`loop.live`'s `launch_backoff`): each role with strikes
    in a row, of the limit, and while held until when and how long is left; when the strike limit
    stopped the loop, *resume* there too (with `--allow-actions`), whose confirmation says that it
    ends every role's streak;
  - *Gate failures* (`#/gates`, from the sidebar and the dashboard): a compact list of the failed
    gate runs (`gates.failures`), 20 more at each *load more* up to the latest 200, read in one
    request, with their cycle, session, repo, command and exit status or *killed*; a cycle's page and
    a session's page list their own, with duration and the end of their log (`gates.failures`'
    `session` where 10km has it, else among the latest 200 runs);
  - a host monitor on the dashboard (`host.stats`): CPU % between two readings from its CPU time
    counters where 10km gives them (else the CPU load leads), the load against the CPUs, and memory and the
    loop root's disk as used of the total with the percentage used, then available or free, in
    binary units (GiB, TiB), graphed since the page opened (at most 240 readings,
    one every 15 s or more, only while the dashboard is shown), the disk amber under 10% or 5 GB (4.7 GiB) free;
  - with `--allow-actions`, *set budget* on *Cost and metrics* (`budget.set`, `10km config set
    budget.total <n>`): a number above 0, asked first; the server takes only a finite JSON number
    above 0.
- Desktop notifications, off by default (*Settings*): while the page is open, one for each new
  blocking escalation to you, and one each time a running loop stops, with its reason, on any
  loop mtv watches; none for the state at load. Clicking one opens that loop and escalation.

### Changed

- The issue page's RECORD box holds the severity, `urgent_if` and *assigned to* (the Planner, the
  Curator, the operator or a schedule) with `--allow-actions`, sent together by *update*, one
  `issues.update` with the fields that changed, asked first with the command (the severity alone on
  a 10km whose `issues.update` takes nothing else). The issues list keeps its quick severity control.
- The dashboard's header no longer shows the loop's root.
- An open escalation to you whose assigner is a session can now be resolved from its page (not only
  answered); the confirmation says the session gets no answer to act on. The dashboard's boxes are
  unchanged.

## [0.5.0] - 2026-12-10

This release reads 10km 0.5.0's schedules (schema 5): the Auditor is one schedule among any
number, each running a prompt file as an agent session whose role is the schedule's name, and
audits are gone.

### Added

- A Schedules page (the sidebar's *Schedules*, `#/schedules`): each schedule's times and
  timezone, its prompt file, whether it is enabled, when it is next due, and its last run,
  linking to its session, with its status and duration; *its sessions* lists its runs (its role)
  on the Sessions page. With `--allow-actions`, *run now* (`schedules.run`) and *edit* (times,
  prompt, timezone, time-out, enabled: `schedules.update`, only what changed; a blank timezone or
  time-out clears it, to UTC or the role's time-out), each asking first, and a line pointing to
  an operator session for a new schedule. mtv doesn't create schedules. On a loop whose 10km has
  no schedules, the page says it needs a 10km update.
- A session whose role is a schedule's name (its run) links to that schedule from its page. The
  Sessions page's role filter and the timeline's lanes are the fixed roles (planner, worker,
  curator, operator), then the loop's schedules (the Auditor's, `auditor`); other roles still
  show, in a lane at the end. On a loop whose 10km has no schedules, `auditor` now comes after
  `operator`, no longer before it.
- The status view reads `10km status --json` format 3, which lists the schedules (when each is
  next due, its last run, and how many open issues are assigned to it) where format 2 counted
  audits.

### Removed

- The Audits page, its sidebar section, the dashboard's audit count and the status view's, and
  `/api/<loop>/audits` and `/api/<loop>/audit`: mtv no longer calls `audits.list` or
  `audits.get`, nor needs them (10km removes them).

## [0.4.0] - 2026-12-06

This release reads 10km 0.4.0's MCP interface (generic issues, integer issue ids, status
format 2), and still reads loops on 10km 0.3.x and older.

### Changed

- Issue ids are integers on a loop on 10km 0.4.0: the page refers to an issue as
  `issue<id>` (the status view, a session's open issues) and heads its page, box and row, and its
  line in the sidebar's *Needs you*, with `Issue <id>` (the issues page's id column shows the bare id), no longer with the `ESCn` of a title (titles 10km migrated keep theirs). An
  issue's page is `#/issue/<id>`, and answer and resolve pass the id as an integer. On a 10km
  0.3.x loop, ids are uuids and escalations are named `ESCn`, as before.
- The dashboard's LOOP box and the status view no longer show empty cycles, which 10km 0.4.0's
  release no longer counts (a 0.3.x loop's are ignored).
- Issues of types other than `escalation` show their type as a label.
- The issues page's type filter offers the loop's other types besides `all`, `escalation` and
  `backlog`.
- The status view reads `10km status --json` format 2: the open issues assigned to you, of any
  type, with their type, and the other open issues counted by role and type (for format 1's
  escalations to other roles and open backlog items); its *list them* lists every open issue
  assigned to you. Format 1, from 10km 0.2 and 0.3, is still read.
- No more marking sessions done from the console: an operator session's page no longer has
  *mark done*, and a loop agent's session page no longer has *10km session done*. The agent
  marks its own session done (`10km session done`). *Stop agent* and *cancel session* stay. The
  `session-done` action is gone, and so is the `backlog` action, which the page never used: mtv
  no longer calls `sessions.done` or `issues.create_backlog`, nor needs them for its actions.
- *Resolve* asks for confirmation, as the other actions that can't be undone do.
- The launch page's *cancel* button, which only goes back to the dashboard, is now *back*.
- A stopped loop is coloured by its reason: green when it is `done`, red otherwise, no longer
  amber; on the dashboard, the status view and the sidebar's cycle. The done escalation
  (blocking, to you, its title starting with `done`) is green on the dashboard and in *Needs
  you*, not red, and so is the tab icon's dot when it is the only blocking one (red still wins
  over green, green over amber). A stopped loop's state comes first: the dot is green for a loop
  stopped `done` and red for one stopped otherwise, whatever escalations are open. Each theme has a green of its own, used only for the
  done state.
- The sidebar collapses to a narrow strip (its « button) and expands again (»), kept per browser.
- Settings: *Versions* shows mtv's version, and each loop's 10km is shown with that loop under
  *Loops*; the explanatory text is gone, leaving the labels and values.

## [0.3.0] - 2026-12-03

mtv's version now follows the 10km version whose MCP interface it reads: 0.3.0 reads
10km 0.3.0's (`curated_branch`), and still reads 0.2.x loops. No other change from 0.2.2.

## [0.2.2] - 2026-12-03

### Changed

- An operator session's curated branch, the branch the loop merges into, is read from
  `sessions.worktrees`' `curated_branch`, as 10km 0.3.0 calls it, or `main_branch` from a loop
  on 10km 0.2.x. The pages say "curated branch" where they said "main": *commits on the curated
  branch* for a merged session, *commits not on the curated branch*, the states *closed, with no
  commits on the curated branch* and *record removed, ...*, and the branch's own name in *cancel
  session*'s confirmation and the note after it ("the curated branch" when the repo has none
  set), where mtv 0.2.1 says "not on undefined" for a loop on 10km 0.3.0.

## [0.2.1] - 2026-12-02

### Added

- The tab shows escalations waiting for you: their count in the title, `(2) mtv · alpha`, and a
  dot on the icon, red when one is blocking, amber otherwise.

### Fixed

- Metrics: *Cost by role* showed no bar for roles that report only Kiro credits, and said
  "bars in $": credits now have bars of their own, in amber, beside the dollars.
- A browser closing a connection mid-reply (a reload, a closed tab) printed two tracebacks:
  it is now one line on stderr, at most one a minute, with how many since.
- Image: no release got `:latest`: the job that set it couldn't fetch the release's own tag.

### Changed

- The dashboard has no separate *Operator sessions* box: operator sessions are in its sessions
  table with the others, with their user and kind as tags, the state their page shows as the
  status (running, agent exited, done, ...), commits ahead and uncommitted files. A row opens
  the session's page and its buttons. Closed ones stay on the Sessions page (History), and
  *+ launch session* in the sidebar starts one, as before.
- An operator session's state comes from its own record only: there is no *escalated* state.
  Open issues naming the session, of any type (an escalation or a backlog item), don't change
  it; its page lists them under *Open issues naming it* with their type, each linking to the
  issue, and a done session just shows as done, waiting for the Curator, without the "Done,
  but the Curator couldn't merge it" text.
- Image: each pushed release tag publishes `:X.Y.Z`, `:sha-<commit>` and `:latest`, so
  `:latest` is the release tagged last, not the highest version.

### Removed

- The image workflow's weekly rebuild of main, and `scripts/newest-release` and
  `scripts/still-newest`.

## [0.2.0] - 2026-12-01

Reads 10km 0.2's status report as data and shows each loop's 10km version; still works with
loops on 10km 0.1.0, which have neither.

### Added

- `/api/<loop>/status` gives 10km 0.2's `status.get` (M114), the object `10km status --json`
  prints, as `status`, when the loop's server lists the tool (feature-detected in tools/list)
  and its `format` is 1. Otherwise, on a 10km 0.1.0 loop or with a format mtv doesn't read
  (then with a `note` saying so), it gives `status.report`'s text as before.
- Each loop's 10km version: `/api/loops` and `/api/<loop>/live` give `tenkm`, `{version,
  commit}`: at once the server's serverInfo version with `commit` null (10km 0.2 reports its
  version there; a 10km 0.1.0 something else, such as a git describe), then, once status.get
  has answered (one background call per server start, never waited for and tried again 300 s
  after a failure, or the status view),
  its `version` with the commit; null when neither says. When the two differ, the server is
  older than the loop's 10km (upgraded since it started): `server` and `stale: true`, and the
  page says to restart mtv to reconnect. live's `version` stays mtv's.
- `/api/<loop>/opsessions` rows have `status` and `ended_at`, for each session's duration.
- The status view, on a 10km 0.2 loop, is a page built from status.get: the loop, the
  dispatcher (with OVERDUE), the budget, the current cycle with its tasks and how long it has
  run, active sessions (start, running for, of the time-out, process) and those waiting to be
  curated or closed (start, ran), escalations to you and answered issues (the first four of
  each, then "and N more: 1 high, 2 low" linking to the issue list), counts, repositories and
  the 10km version. On a 10km 0.1.0 loop it is status.report's text, as before.
- Versions, small: the sidebar shows mtv's version and the loop's 10km (version and commit,
  else what its server reports, else "unknown"); the settings page has a *Versions* row and
  each loop's 10km in its list of loops.

- Releases with tagged Docker images: `.github/workflows/image.yml` publishes
  `ghcr.io/<owner>/mtv`. A `vX.Y.Z` tag must match `__version__` and a `## [X.Y.Z]` section of
  CHANGELOG.md (`scripts/check-release`) and be on main; then the tests run, the image is
  smoke-tested on linux/amd64 (`mtv --version`, and `tests/image_smoke.py`: mtv's server on a
  fake loop, no git directory or credentials in the image) and that build is pushed by
  digest, with a linux/arm64 build; once the pushed amd64 image's layers are found to be the
  tested image's, the digest is tagged `:X.Y.Z` and `:sha-<commit>`, and a last job, one at a
  time across all runs, tags the newest release's `:X.Y.Z` image `:latest` (`scripts/newest-release`
  on the remote, right before, by `scripts/still-newest`), whichever tag's run it is. Builds of main, and a weekly rebuild
  of main, push `:main` and `:sha-<commit>`; main's runs are one at a time, so an older one
  can't move `:main` back, and each tag runs in its own group. README: a
  Releases section. Tested in `tests/test_release.py`.
- The test workflow runs on pull requests to main, and from the image workflow
  (`workflow_call`) on pushes to main and tags, no longer also on its own on pushes to main.

### Changed

- Durations where they were missing: the dashboard's cycle shows when it was planned and how
  long it has run (or took) instead of "planned 2h ago"; the operator sessions panel shows each
  session's start and duration instead of its age; an operator session's page its start and
  duration. (0.1.0 already showed start and duration in the sessions tables, and each cycle's
  duration in the cycles list and on its page.)
- `make parity` checks status.get when the 10km has it: on the 'basic' fixture its answer must
  equal `tests/golden_status/basic.json` (but for the clock and the version), and the hand-made
  `tests/golden_status/rich.json` must have the keys a real answer has. The fake server takes
  `--status FILE` (a 10km 0.2 server, with status.get) and `--server-version V`.

## [0.1.0] - 2026-11-30

mtv becomes an MCP client of each loop's own `10km mcp` (MCP revision 2026-07-28, over stdio)
and reads no loop files itself; it gains container loops, `--read-only`, and operator sessions
with an agent, one-shot or interactive in a terminal. The page and its JSON API keep 0.1's
shapes. Needs loops on a 10km that has `10km mcp`.

### Added

- Start-time columns (dashboard sessions and repositories, the Sessions page, cycles *planned*,
  issues *created*, kept branches) switch between the time and how long ago when you click
  their header (or press Enter or Space on it), kept per browser. Durations: the dashboard's
  sessions, the cycles list and each cycle's and session's record show how long it took (a
  cycle from planned to curated, a session from start to end), with "so far" while open; the
  "ago" and "so far" figures keep counting between changes.
- Favicon: the monkey, as an SVG served from /static/favicon.svg.
- `mtv/client.py`: an MCP stdio client (standard library) for a loop's `10km mcp`, with
  pipelined calls, per-call time-outs, and clear errors for an old 10km, a revision mismatch, a
  crash, a missing tool and protocol errors. Tested against a fake server (`make test`) and a
  server built on the official MCP SDK (`make conformance`, needs `MCP_SDK_PYTHON`).
- One server per loop (`mtv/loops.py`), started on demand and restarted after 1, 2, 4 ... 60 s;
  meanwhile the loop shows as unavailable with the reason, as "needs a 10km update" (with the
  merge commands) for a 10km whose `10km mcp` exits before answering or lacks a tool, or naming
  both MCP revisions on a mismatch.
- Container loops: a loop's settings may have `exec`, a command prefix such as
  `["docker", "exec", "-i", "beta"]`; mtv then runs `<exec...> <root>/central/loop/bin/10km mcp
  [--read-only]`, `root` being the loop as the exec command sees it (used as written, not
  checked on the host). `tenkm` doesn't apply to such loops; two loops are the same only when
  both `exec` and `root` match. Restarts and "needs a 10km update" work through the prefix,
  whose merge commands and last error the message gives. The settings page and mtv's startup
  lines show the prefix.
- `--read-only` (`read_only`): start every loop's server with `--read-only` (no write tools).
- The page's URL names its loop (`?loop=<id>`): each tab can show its own loop, and bookmarks
  and the browser's back and forward keep it.
- Session history: a **Sessions** page under History lists every session of the loop, open and
  closed, newest first, filtered by role, status, open or closed and name, with each one's
  start, time, agent time, turns, tokens and cost, and the total cost of those shown (10km's
  `sessions.search`); each cycle's page has the same table for its sessions. A closed
  session's page shows its record (started, ended, closed, cost) and, when the loop keeps logs
  (`HISTORY_LOGS=on`), its agent log. Needs a 10km whose sessions are closed, not deleted
  (schema 3): session fields are `started_at` and `ended_at` (null while active), where 0.1 had
  `created_at` and `updated_at`.
- The *Run 10km metrics* buttons are removed, with 10km's `metrics.report` tool: their
  figures (per session: agent time, turns, tokens, cost) are on the Sessions page and each
  cycle's page, from `sessions.search`. `10km metrics` runs from a shell.
- One-shot operator sessions (spec §4, task A): `--allow-sessions` (`allow_sessions`, default
  off, needs `allow_actions`) enables the launch page, which starts a session with your
  instructions (`sessions.start_one_shot`: `10km session start <user> --detach -- <message>`)
  and opens its page. The session page shows its state (running, agent exited, done and
  waiting for the Curator, merged with its commits, escalated), its worktrees per repo (branch,
  ahead/behind, uncommitted files, diffstat), its agent.log while the agent runs, and *stop
  agent*, *mark done* and *cancel session* with confirmations listing the uncommitted files.
  The dashboard lists active operator sessions. New actions `session-start` (needs
  `allow_sessions`), `session-stop` (`sessions.stop_agent`) and `session-cancel`
  (`sessions.cancel`), the last two with `allow_actions` alone. New routes
  `/api/<loop>/worktrees?name=` (`sessions.worktrees`), `/api/<loop>/opsession?name=` and
  `/api/<loop>/opsessions`.
- Interactive operator sessions (spec §4, task B): the launch page's *interactive* choice
  starts one (`sessions.start_interactive`) and opens its page, which shows the agent's
  terminal: the bundled xterm.js (below), else read-only plain text. The page replays the last
  1 MB of terminal.log, polls
  from its offset (250 ms while visible and busy, backing off), sends keystrokes and its size,
  and on exit shows the exit code and *restart agent* (`sessions.restart_interactive`). One tab
  types at a time, holding a writer lease from mtv's server; other tabs are read-only with
  *take over*. New route `/api/<loop>/terminal?name=&offset=&max_bytes=` (or `&replay=1`;
  `sessions.terminal_read`, 64 KB polls, at most 1 MB); new actions `session-start-interactive`,
  `session-restart`, `terminal-write`, `terminal-resize` and `terminal-lease`, which need
  `allow_actions` and `allow_sessions` (403 otherwise; a write without the lease is 409). The
  action log records a terminal opened (first keystroke or take-over) and by whom, never the
  keystrokes.
- `make parity`: a real `10km mcp` (`$TENKM`, else `../10km`), driven by `mtv/client.py`, must
  give mtv 0.1's output (the golden files) on every fixture loop, and every read tool must have
  a golden file with content.
- `scripts/isolated <command>`: runs a command (such as `make test`) cut off from any live 10km
  loop, with its tests in `make test`.
- xterm.js 6.0.0 and its fit addon 0.11.0 are bundled in `mtv/static/vendor/` (MIT; licences
  and `XTERM-NOTICE`, with each file's sha256, next to them), so interactive sessions' terminals
  take input out of the box. The page fits the terminal to its box with the addon and sends the
  fitted size; plain text remains the fallback when the files are missing.
- Session page: the exit code is `sessions.get`'s (10km's M110) for one-shot and interactive
  sessions ("agent exited 3", also on the dashboard's panel); a cancelled session (M111) has
  its own state, with when, by whom and each kept branch with its last commit, and no buttons.
- A test that the README's Settings table lists every setting `config.py` accepts, and that the
  README's relative links resolve.

### Changed

- A tab proposes its terminal writer lease's token, and keeps it before the reply comes: leaving
  the page while the request was in flight no longer leaves a lease only the server knew,
  making the tab read-only ("another tab is typing") for up to 15 s when it came back.
- The MCP client starts its stderr reader before its stdout reader: a loop's server that exited at
  once could make the stdout reader join a thread not yet started, and the call wait for its
  time-out instead of reporting why the server died.
- A session's usage, summed over its runs, and the Sessions page leave out fields no run has
  data for (turns, tokens, cache reads, and cost from a harness that reports neither dollars nor
  credits) instead of showing "—" or "$0.00"; Sessions table columns no session on the page has
  are left out.
- A session's agent.log shows what the agent said and its results as markdown (headings,
  lists, code, links); tool calls and other lines stay plain text.
- The dashboard's sessions table shows each session's start time and duration instead of
  *since*. The Sessions page's *time* column is *duration*, and every duration reads as 45s,
  12m, 1h5m or 2d4h instead of whole minutes.
- Dashboard: once a cycle closes, the headline and sidebar name the cycle being planned (the
  Planner's, else the next) instead of "Cycle N is planning" for the closed one; sessions come
  before repositories; other open escalations are a table; an escalation card's title and
  description open it. The loop selector no longer shows a "N waiting" count, which didn't
  update. A selected escalation in the sidebar is highlighted in the box's colour. A cycle's
  headline is set smaller than a page title.
- Security: the page's markdown renderer (reports, issues, audits, plan documents) drops NUL
  characters from its input, which could otherwise smuggle raw HTML past its escaping.
- A done operator session's page says it waits for the Curator (or, escalated, to answer the
  issue) and offers *cancel session*, plus, for an interactive session, *stop agent* until its
  agent's exit is recorded; its terminal is read-only once the agent has exited, with no
  *restart agent*. A tab keeps its terminal's writer lease across reloads and revisits instead
  of being read-only until the lease ran out.
- CI on pull requests to main and pushes to main (no longer on other pull requests) runs, on
  Python 3.9 and 3.14, `make test`, then the browser smoke test (`make smoke`, with Playwright
  pinned per Python and its Chromium; `SMOKE_REQUIRED=1` makes a missing Playwright a failure
  rather than a skip), `make parity` against 10km's main and `make conformance` with the MCP SDK.
- `make test` runs the unit tests in parallel worker processes (`tests/run.py`, standard
  library; `JOBS=N`, default the CPUs and at least 2; a test past `TIMEOUT`, 300 s, or whose
  worker dies is an error, and the run ends with a summary), and the server tests stop their HTTP server without
  waiting out its half-second poll: well under a minute instead of about a minute and a half.
- Every `/api/<loop>/...` route is a tool call of the loop's own `10km mcp`
  (`<root>/central/loop/bin/10km mcp`, or `<tenkm>/bin/10km mcp` with `LOOP_ROOT` when `tenkm`
  is set), with the limits 0.1 used, so the API and the page are unchanged. The live view's
  ETag follows `loop.changes`. The servers start read-only while actions are off.
- Actions are write-tool calls, so 10km's and msm's own checks apply; the action log
  (`actions.jsonl`) keeps 0.1's fields. mtv passes `operator` with answers and resolutions, and
  10km appends it.
- `tenkm` now names the checkout whose `10km mcp` serves every local loop.
- Static files are served with fixed content types for `.js` and `.css`.
- README: Settings as one table (type, default, flag) including the per-loop keys, what changed
  from 0.1, how mtv reaches a loop, actions and what is logged, operator sessions, Security
  (tokens, same origin, read-only, `allow_actions`/`allow_sessions` and their 403s, the terminal
  lease, docker access), a pruned roadmap. `docs/spec-10km-mcp.md` is the current design brief.

### Removed

- `mtv/data.py`: mtv reads no loop files.
- The subprocess runner in `actions.py`, with its `host.env` sourcing: 10km reads `host.env`.
- 0.1's launch of an operator session without an agent: the console has no session without
  one. `10km doctor` from the page answers "not available" (no tool yet).

## Before 0.1.0: the 10km console (2026-11-23)

First version as mtv (previously the 10km console), never tagged as a release: it read each
loop's files itself (`mtv/data.py`). The README, the tests and the golden files call it mtv 0.1.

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
