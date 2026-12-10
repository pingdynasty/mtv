# Spec: `10km mcp`, and mtv as its client

Status: proposal, for a 10km loop to build. Owner: the operator. Targets 10km and mtv together.

## Goal

Each 10km loop serves its own state and its operator actions over MCP. mtv stops reading loop
files and becomes an MCP client of every loop it watches, local or in a container, through one
code path. The same server lets any MCP-capable agent (Claude Code, Kiro, …) observe or operate a
loop.

This is a clean break: no migration of existing loops, no fallback to mtv's current data layer,
no support for older MCP revisions. mtv 0.2 requires loops on a 10km that has `10km mcp`; older
loops update by merging `origin/main` as usual.

### Done means

- mtv 0.2 shows every fixture loop with the same data as mtv 0.1 (the parity gate, §6).
- The official MCP Python SDK's client can discover `10km mcp`, list its tools and call every
  one (the conformance gate, §6), and mtv's client works against a server built on that SDK.
- 10km's `docs/requirements-mcp.md` states every requirement the work meets (§0).
- Operator sessions work from the console, one-shot (task A) and interactive (task B), each to
  its own "Done when" in §4.
- Both repos' `make test` pass on Python 3.9 and the newest Python 3.
- The operator has run mtv 0.2 against a local loop and a container loop (§5, step 8).

## Non-goals

- Network transport (HTTP/SSE) in 10km. The server speaks stdio only; reaching it is the client's
  job (`docker exec -i`, `ssh`, or a local process).
- Authentication inside 10km. Who may start the process is who may use it. The session rules
  below are msm's cooperative rules, not a security boundary: anything in the loop's sandbox can
  already read loop.db and unset `LOOP_SESSION`.
- Writing to the loop by any path other than msm and the 10km commands.
- Older MCP revisions. Server and client implement one revision (below) and nothing else.
- Manual operator sessions (no agent) in the console. They still work from a shell
  (`10km session start <user> --no-agent`); mtv 0.2 doesn't start or manage them.

## 0. How the loop is set up

The building loop runs a stock 10km in its own `central/loop` and has two project repos beside
it:

    central/loop     the loop's own 10km, branch feature/mcp: stock 10km plus this loop's files
    central/10km     project repo: https://github.com/pingdynasty/10km, branch feature/mcp
    central/mtv      project repo: https://github.com/pingdynasty/mtv, branch feature/mcp

Every repo's `tenkm.mainBranch` is `feature/mcp`. The project branches start from 10km `main` and mtv
`main` plus the Makefile fix and CI workflow; they become pull requests to `main` after
release; the operator releases. Workers change `central/10km` and `central/mtv` only. Nothing in the project repos runs as the
loop's own 10km until the operator updates `central/loop` after release.

The loop runs on the operator's host, not in a container, with Claude Code for every role (the
`claude` preset in host.env) and `MAX_CONCURRENT_AGENTS=3`.

host.env (outside the repos, read by every agent and gate) provides:

| Variable | What |
|---|---|
| `PYTHON39_BIN` | a directory with Python 3.9's `python3`, for the Python 3.9 gates |
| `MCP_SDK_PYTHON` | the Python of a shared, pre-built virtualenv with the official MCP SDK (`mcp`), for the conformance gates |
| `MCP_WHEELS` | the wheels that virtualenv was built from, for building another without network access (`pip install --no-index --find-links "$MCP_WHEELS" mcp`) |

Gates and tests don't install anything from the network. Agents don't change host.env, the
virtualenv or the wheels; a gate that needs something else says so in its failure message.

### Requirements

10km's requirements are in its `docs/requirements.md`, the source of truth for 10km, which the
loop doesn't change. This work adds **`docs/requirements-mcp.md`** in the 10km repo: the
requirements for `10km mcp`, its tools, and the operator-session changes of §4, as a
deliverable the loop owns. It:

- follows the style of `docs/requirements.md`: short numbered statements of required behaviour,
  grouped under headings, with stable IDs (`Mn`, written `**Mn**`; new ones take the next number,
  removed numbers are not reused, nothing is renumbered);
- says what 10km must do, not how: no module names, data structures, libraries or algorithms;
- is written from this spec, before the code it describes, and kept up to date with it. The loop
  changes it without asking the operator; this spec is the brief it answers to;
- is linked from `docs/requirements.md` with one line, the only change the loop makes there.

10km's code and tests cite its IDs as they cite `Rn` today.

### Isolation

Workers and Curators run inside a live loop: `LOOP_ROOT`, `MSM_DB` and `LOOP_SESSION` are set,
and the live loop's `10km` and `msm` are on `PATH`. Tests must never see any of them. Each
project repo gets `scripts/isolated`, which runs a command:

- with `LOOP_ROOT`, `MSM_DB`, `USAGE_LOG`, `MSM_LOG` and `LOOP_SESSION` unset, and `TMPDIR` a
  fresh temporary directory (`PYTHON39_BIN`, `MCP_SDK_PYTHON` and `MCP_WHEELS` pass through);
- with every `central/*/bin` directory and any directory containing `msm` or `10km` removed from
  `PATH`, except the project repo's own `bin/` when that repo is 10km;
- refusing to start (exit 2, with a message) if `LOOP_ROOT` or `MSM_DB` would still be visible to
  the command.

Gates run tests only through `scripts/isolated` (§6), so isolation doesn't depend on Workers
remembering it. Workers are also told to use it for any manual test run.

## 1. Protocol and library

- MCP revision **2026-07-28** in both server and client, and no other. Read the spec for that
  revision (https://modelcontextprotocol.io/specification/2026-07-28, and its Key Changes page)
  before starting; where this document disagrees with it, the MCP spec wins and this document is
  fixed. What it means here:
  - **Stateless, no handshake.** There is no `initialize`, `notifications/initialized` or `ping`.
    Every request carries, in `_meta`, `io.modelcontextprotocol/protocolVersion` and
    `io.modelcontextprotocol/clientCapabilities` (required: a request missing either gets -32602)
    and, optionally, `io.modelcontextprotocol/clientInfo` (mtv always sends it); every result
    carries `io.modelcontextprotocol/serverInfo` in its `_meta`.
  - **`server/discover`** (required): its result has `supportedVersions` (`["2026-07-28"]`),
    `capabilities` (tools only) and `instructions`; `serverInfo` is in its `_meta`, as on every
    result. mtv calls it first on every new connection, and as its liveness check.
  - **Version mismatch:** a request for another revision gets `UnsupportedProtocolVersionError`
    (-32022), whose `data` is `{supported, requested}`. mtv shows the loop as unavailable, naming
    both revisions.
  - **Cancellation:** after `notifications/cancelled` for a running request, the server sends
    nothing more for it. Other notifications get no reply and are ignored.
  - **`resultType: "complete"`** on every result. Nothing here uses multi round-trip requests.
  - **`tools/list`** returns tools in a fixed order, with `ttlMs` and `cacheScope: "private"`.
  - **Cross-call state** is in explicit handles passed as tool arguments, as the revision
    expects: the `loop.changes` token and the terminal offsets (§4) are such handles.
  - Logging, Roots, Sampling and subscriptions (`subscriptions/listen`) are not used; the server
    logs to stderr.
- Standard library only at runtime, in both repos, Python 3.9+ (10km's and mtv's rule). Each
  repo has its own small protocol module (JSON-RPC framing, request ids, errors); the repos
  share no code.
- These are defaults, not hard constraints. Where keeping to one costs more than it gives (a
  runtime dependency, a newer Python), the loop may relax it and carries on: the Worker says so
  in its task report, and the Curator raises a non-blocking (`high`) operator escalation when it
  merges the change, naming what was relaxed, where, and why.
- The official SDK (`mcp` on PyPI, 2.3.0, which implements 2026-07-28) is a **test-only**
  dependency: the conformance gates use the shared virtualenv in `MCP_SDK_PYTHON` (§0).

## 2. 10km: `10km mcp`

### Command

    10km mcp [--read-only]

Starts an MCP server on stdin/stdout for the loop at `LOOP_ROOT`. Logs go to stderr. Exits when
stdin closes.

Typical invocations:

| Loop | Command |
|---|---|
| local | `<root>/central/loop/bin/10km mcp` |
| container | `docker exec -i <name> /home/monkey/loop/central/loop/bin/10km mcp` |
| remote | `ssh <host> docker exec -i <name> …` (same) |

10km finds its loop root from where it is and reads the loop's host.env and config.env itself,
so callers don't source host.env or set `PATH`, and must not depend on a host.env that does.

On a 10km without `mcp`, `10km mcp` exits non-zero, with its usage on stderr, before writing
anything to stdout (those releases don't print `unknown command`). That exit before any output
is how mtv recognises an old loop; it doesn't look for a phrase. The new 10km prints `unknown
command <name>` on stderr for any command it doesn't know.

### Protocol

- Stdio transport: newline-delimited JSON-RPC 2.0. Methods: `server/discover`, `tools/list`,
  `tools/call` (§1).
- `serverInfo`: `{"name": "10km", "version": <10km version>}`; `instructions` (in
  `server/discover`): one line naming the loop and its root.
- Results use `structuredContent` with an `outputSchema` declared per tool. The text `content`
  item is a short human-readable summary, not a second copy of the JSON (MCP's "SHOULD also
  return the serialised JSON" is a SHOULD; the payload budget wins).
- Concurrency: requests may be pipelined and answered out of order; replies carry the request
  `id`. Each `tools/call` runs on its own thread, so a slow call (`repos.status`,
  `status.report`, a write) never delays `loop.changes` or `server/discover`. Writes are serialised among
  themselves.

### Identity and permissions

The server's caller is whoever started it, with the environment it was started in:

- `LOOP_SESSION` unset → the **operator**. All tools available.
- `LOOP_SESSION` set → that **agent session**. Write tools run msm as that session, so msm's own
  rules apply (an agent can't resume a loop or answer the operator's escalations). The server
  adds no rules of its own. Agent sessions get the same read tools as the operator.
- `--read-only` → write tools are not listed, and calling one is the unknown-tool error
  (-32602).

Writes run msm or the 10km command in a subprocess with the same environment, never write the
database directly, and time out after 120 s (killing the subprocess). Every write returns
`{code, stdout, stderr, secs}`.

The server opens loop.db read-only (`mode=ro` URI). If the `-shm` file can't be created, the
error says so plainly.

### Change notification

- `loop.changes(since?)` returns `{token, changed}`. `token` is opaque and cheap: file sizes and
  mtimes of loop.db, its WAL, usage.jsonl and dispatch.json, plus the current 15-second time
  bucket, so `alive` and other process state can't go stale for longer than that (mtv 0.1 does
  the same: `Loop.signature()` and a 15 s rebuild). Without `since`, `changed` is `true`.
- agent.log isn't in the token; clients poll `sessions.log` for the session they show.
- Subscriptions (`subscriptions/listen`): not in this version.

### Tools

Names are dotted by area. Read tools take paging and size parameters; defaults suit agents
(see the payload budget in §6) and mtv passes explicit limits.

**Output shapes are fixed by mtv 0.1.** Each read tool returns exactly what the named mtv 0.1
function returns for the same loop (`mtv/data.py` of mtv 0.1, the 10km console: commit `72234c6`, which the tag `v0.1.0`
named until it moved to the first MCP release), except where the table
says otherwise. Before `data.py` is deleted, its output on every fixture loop is saved as golden
files (§6).

Read:

| Tool | Params | Returns (mtv 0.1 source) |
|---|---|---|
| `loop.live` | — | `Loop.live()`; after 10km 0.5 with `launch_backoff`, each role's strikes in a row (M118; optional: mtv's backoff banner is hidden without it) |
| `loop.changes` | `since?` | `{token, changed}` |
| `loop.schema` | — | `Loop.schema()` |
| `cycles.list` | `q?, offset=0, limit=20` | `Loop.cycles_page()`; `q` matches as in 0.1 |
| `cycles.get` | `id` | `Loop.cycle()` |
| `tasks.get` | `id` | `Loop.task()` |
| `issues.list` | `type?, status?, assignee_role?, assigner_role?, q?, offset=0, limit=20` | `Loop.issues_page()` |
| `issues.get` | `id` | `Loop.issue()` |
| `audits.list` | `limit=20` | `Loop.audits_list()` |
| `audits.get` | `id` | `Loop.audit()` |
| `sessions.get` | `name` | `Loop.session()`, plus for operator sessions `kind` and `commits` (§4) |
| `sessions.worktrees` | `name, max_commits=50, max_files=200` | new (§4): the session's worktrees, commits and uncommitted files |
| `sessions.log` | `name, tail_bytes=65536` | `Loop.agent_log()`, with `tail_bytes` in place of 0.1's fixed tail |
| `sessions.timeline` | `from?, to?, limit=500` | `Loop.timeline()` |
| `metrics.buckets` | `by=cycle\|hour\|day\|month, from?, to?` | `Loop.metrics()`; `from`/`to` new, default: everything for `cycle`/`day`/`month`, the last 7 days for `hour` |
| `docs.get` | `name=GOALS\|PLAN\|LEARNINGS` | one document from `Loop.docs()` |
| `repos.status` | — | `Loop.repos()` |
| `status.report` | — | `10km status` output, `{code, stdout, stderr, secs}` |
| `gates.failures` | `cycle?, session?, offset=0, limit=20, tail_bytes=400` (`session` and `offset`: newer; mtv falls back without them) | new (M120, after 10km 0.5): the latest failed gate runs, each with its log's end; optional: mtv's Gate failures are hidden without it |
| `host.stats` | — | new (M121, after 10km 0.5): the host's load, CPUs, memory and the loop root's disk; optional: mtv's host monitor is hidden without it |

`q` in 0.1 is a case-insensitive substring match; keep it.

Write (operator; or as the calling session, under msm's rules). Parameters follow mtv 0.1's
`actions.build()`:

| Tool | Params | Runs |
|---|---|---|
| `issues.answer` | `id, resolution, operator?` | `msm issue update <id> {"status":"answered","resolution":…}` |
| `issues.resolve` | `id, resolution, operator?` | `msm issue update <id> {"status":"resolved","resolution":…}` |
| `issues.update` | `id, severity?, urgent_if?, assignee_role?` | `msm issue update <id> {…}` with the fields given (M117, after 10km 0.5, severity only at first; optional: mtv's record controls are off without it, and offer the severity alone without the others) |
| `issues.create` | `type, title, assignee_role, description?, severity=low\|high\|blocking, urgent_if?` | `msm issue create {…}`, stdout the created issue as JSON (after 10km 0.5, in place of `issues.create_backlog`; optional: mtv's New issue form is off without it) |
| `loop.stop` | `reason?` | `10km pause [reason]` |
| `loop.kill` | `reason?` | `10km pause --now [reason]` |
| `loop.resume` | — | `10km resume` |
| `loop.start` | — | `10km start`, detached (new session, stdio closed) so run-loop outlives the server |
| `loop.dispatch` | — | `10km dispatch` |
| `budget.set` | `total` | `10km config set budget.total <total>`, a number above 0 (M119, after 10km 0.5; optional: mtv's budget control is off without it) |
| `sessions.start_one_shot` | `user, message` | `10km session start <user> --detach -- <message>` (§4, task A) |
| `sessions.start_interactive`, `sessions.restart_interactive`, `sessions.terminal_*` | see §4, task B | |
| `sessions.stop_agent` | `name` | `10km session stop <name>` (§4) |
| `sessions.cancel` | `name` | `10km session cancel <name>` (§4) |
| `sessions.done` | `name` | `10km session done <name>` |

- `operator`, when given, is appended to the resolution after a blank line, as
  `\n\n(by <operator> via <client>)`, as mtv 0.1 does; `<client>` is the `clientInfo` name in
  the request's `_meta` (`unknown` without one).
- `resolution` and `title` must be non-empty (after trimming); otherwise nothing runs and the
  result is `isError: true`, naming the argument.
- Write tools run msm or 10km in a subprocess, except `sessions.terminal_write` and
  `sessions.terminal_resize` (§4, task B): they change no loop state, only pass bytes to a
  running agent's terminal, so the server writes the session's FIFOs itself and typing doesn't
  wait for a subprocess. They still queue behind other writes and return the same
  `{code, stdout, stderr, secs}` shape.
- In a container, run-loop is the main process: `loop.start` there is reported as an error
  explaining that the container's run-loop is already the scheduler.
- Each write tool's description says plainly what it does and what it can't undo. `loop.kill`
  names the consequence (running agents stopped, sessions expired, unfinished work not merged).

Errors: tool failures, and arguments that fail a tool's `inputSchema` or its own checks, return
`isError: true` with the message (for example "Can't read loop.db: …"), as MCP 2026-07-28
requires. Protocol errors use JSON-RPC codes: -32601 unknown method; -32602 unknown tool, a
`tools/call` whose `name` or `arguments` is missing or of the wrong type, or missing required
`_meta`; -32022 unsupported protocol version. No rate limiting: stdio has one local caller.

### Data rules (carried over from mtv, now owned by 10km)

These handle what real loops contain; each needs a test in 10km's suite:

- usage.jsonl read incrementally from a remembered offset; a partial last line is ignored; a
  rotated or truncated file restarts the read. The offset lives in the server process; a new
  server reads from the start.
- `credits` (Kiro) kept separate from `total_cost_usd` (Claude); never added together.
- A `harness` value that isn't a plain name (older loops logged `VAR=value`) reported as
  `unknown`.
- Sessions removed from loop.db still appear from usage.jsonl.
- `alive` is `null` (unknown) when a session's working directory doesn't exist here.
- Cycles imported from project history (no planner session) are flagged `imported: true`.
- Days and months are local calendar dates; hours are UTC-aligned.
- WAL: open read-only; if the `-shm` file can't be created, say so plainly.
- agent.log: Claude `stream-json` and single-result JSON, Kiro output, and plain text lines.

### Tests (10km)

- Fixture loops: port mtv's `tests/fixtures.py` (imported history, Kiro credits, malformed usage
  lines, sessions whose folder is missing, a loop that has never run).
- An in-repo protocol test: start `10km mcp` as a subprocess, `server/discover`, `tools/list`, call
  every read tool against each fixture, validate each result against its `outputSchema`. A small
  standard-library validator is enough if it covers what the schemas use (`type`, `properties`,
  `required`, `items`, `enum`, nullable types); schemas use nothing else.
- Write tools against a fixture database with a stub msm and stub 10km: argv, environment
  (`LOOP_SESSION` passed through or unset), exit codes, the 120 s timeout, `--read-only`.
- The data rules above, each with a fixture.
- A test that the server never opens loop.db writable.

## 3. mtv 0.2: an MCP client

### Changes

- Remove `mtv/data.py` and direct file reads. Add `mtv/client.py`: an MCP stdio client (standard
  library) that starts the loop's `10km mcp` with the loop's `exec` prefix, calls `server/discover`,
  checks the tool list, and exposes the read and write tools as methods.
- Settings per loop:

  ```json
  {"name": "alpha", "root": "~/loops/alpha"}
  {"name": "beta", "exec": ["docker", "exec", "-i", "beta"], "root": "/home/monkey/loop"}
  ```

  `root` is where the loop is as seen by `exec` (inside the container for docker). Without
  `exec`, mtv runs `<root>/central/loop/bin/10km mcp` locally. mtv doesn't source host.env (10km
  reads it), and 0.1's sourcing in `actions.py` goes with the subprocess runner.
- The `tenkm` setting stays: it overrides which 10km checkout runs `10km mcp` for local loops.
  It doesn't apply to loops with `exec`.
- Remove `actions.py`'s subprocess runner: actions become write-tool calls. mtv passes
  `operator` to `issues.answer` and `issues.resolve`, and keeps its action log
  (`actions.jsonl`, same fields as 0.1) for every write-tool call it makes.
- The HTTP API and the page stay as they are; server.py maps each `/api/<loop>/…` route to a tool
  call. The live ETag comes from `loop.changes`.
- One client process per loop, restarted with backoff (1, 2, 4 … 60 s) when it exits; the loop
  shows as unavailable with the reason meanwhile.
- A loop whose `10km mcp` exits non-zero before writing anything to stdout is shown as "needs a
  10km update", with the command to merge it (older 10km prints its usage, not `unknown
  command`; mtv keys on the exit, not the text). No fallback reader.
- `--read-only` on mtv starts every server with `--read-only`.

### Tests (mtv)

- Client against a fake MCP server (a small Python script speaking the protocol), covering
  `server/discover`, the `_meta` on every request, tool calls, `isError`, a crash and restart, a missing tool, an old 10km
  (exits non-zero with its usage before any stdout), and a revision mismatch.
- Server routes map to the right tool calls with the right limits.
- The existing browser smoke test, against fake servers for the three fixture loops (optional:
  needs Playwright).

## 4. Operator sessions in the console

An operator session (see 10km's `docs/usage.md`) is a session with a worktree of every repo on a
branch of its own, and the operator's agent (`OPERATOR_AGENT`) working in it. When the session
is marked done, the Curator merges it. Today the agent runs in the operator's terminal, holding
it, with no agent.log and no handle, so nothing else can watch or stop it.

Two tasks make operator sessions work from the console. Both are sessions with an agent; the
console has no session without one, and mtv 0.1's no-agent launch is removed.

### Shared by both tasks

- **Runs through the launcher.** 10km runs `OPERATOR_AGENT` through `LAUNCHER`, as the
  Dispatcher runs agent roles: the handle goes on the session row, a line goes to usage.jsonl
  with role `operator`, and the launcher can stop it. The Dispatcher still never times out or
  stops operator sessions, they don't count toward `MAX_CONCURRENT_AGENTS`, and `pause --now`
  leaves them alone.
- **No permission limits in the harness.** Operator agents run with the harness's permission
  checks off, as the loop's agents do (`OPERATOR_AGENT` in host.env: for Claude Code,
  `--dangerously-skip-permissions`). The console doesn't add limits of its own; the sandbox is the
  boundary.
- **`10km session stop <name>`**: stops the session's agent. The session stays active and its
  committed work stays.
- **`10km session cancel <name>`**: ends an operator session without merging it. It stops the
  agent, removes the session's worktrees, directory and record, so the Curator never sees it, and
  keeps its branches, printing their names and last commits so the work can be recovered.
  Uncommitted changes are lost. Recorded in the action log.
- **`sessions.worktrees`** (read tool) returns, per repo: worktree path, branch, the main branch
  and its commit, commits on the session branch not on main (sha, subject, time; up to
  `max_commits`), the count of commits on main not on the branch, uncommitted files
  (`git status --porcelain`, up to `max_files`) and a diffstat against the merge base.
- **`sessions.get`** for an operator session adds `kind` (`one_shot` or `interactive`) and,
  once the session is removed, `commits`: commits on each main branch with its
  `Loop-Session:` trailer, as `10km metrics` finds them. It also adds the agent's last
  `exit_code` (null while it runs or when unknown), and a cancelled session stays findable:
  `sessions.get` says it was cancelled, when, and which branches keep its commits, so the
  console can tell it from one merged with no commits.
- **Session page** (both kinds): state (`running`, `agent exited` with its exit code, `done,
  waiting for the Curator`, `merged` with its commits), from the session's own record: open
  issues naming the session, of any type, are listed with links and don't change its state;
  per repo branch, commits ahead and behind, uncommitted files and diffstat;
  buttons *stop agent* and *cancel session* (*mark done* was removed: the agent marks its
  session done). *Cancel session*'s confirmation
  says the work won't be merged, lists the uncommitted files that will be lost, and names the
  branches that keep the commits.
- **Dashboard**: active operator sessions are in its sessions table with the others: user and
  kind, age, state, commits ahead, uncommitted files; each links to its page.
- **`allow_sessions`**, a new mtv setting (`--allow-sessions`; default `false`), separate from
  `allow_actions` and needing it. It covers starting and driving operator sessions; in 0.2 that
  is every session with an agent, and later manual sessions too. Anything that starts a
  session or an agent, or types into one (*launch*,
  *restart agent*, the terminal's input and resize) needs both. With `allow_actions` only, the
  console can stop and cancel, but not start agents or type into them; the launch
  page and terminal input are disabled with the reason, as 0.1 does for actions. The server
  refuses those requests too (403), not only the page. The README's Settings and Security
  sections describe it.
- Read-only mode, or actions off: state and worktrees only, no launch and no buttons.

### Task A: one-shot sessions

The operator writes instructions; the agent carries them out unattended, in a new session, and
the operator watches.

10km:

- `10km session start <user> --detach -- <message>`: creates the session and runs
  `OPERATOR_AGENT` with `ONE_SHOT=1` and the usual session intro plus the instructions, through
  the launcher, with output to `<session dir>/agent.log`. Prints the session name and returns at
  once. `--detach` without a message is an error.
- The agent follows `prompts/session.md` as today: in a one-shot run it commits and marks the
  session done itself when the instructions say so.

Console:

- The launch page: username, instructions (required), the exact command it runs, *launch*.
- The session page shows agent.log, refreshed while the agent is alive, plus the shared parts.

Tool: `sessions.start_one_shot(user, message)` (replaces 0.1's `session-start`).

**Done when:**

- From the console, the operator starts a one-shot session with instructions; the page shows the
  session within one refresh and its log while the agent runs; closing the browser doesn't stop
  the agent.
- *stop agent* stops it within `KILL_GRACE`; the session stays active with its commits.
- *cancel session* ends it: the agent is stopped, the session leaves the dashboard, the Curator
  doesn't merge it, and its branches remain with its commits.
- When the agent marks the session done, the page shows `done, waiting for the Curator`, then
  `merged` with the commits on main.
- 10km tests, with its fake agent: `--detach` returns at once and records the handle, agent.log
  and a usage line; `--detach` without a message fails; `session stop` stops the agent and
  leaves the session active; `session cancel` stops the agent, removes the session and its
  worktrees, keeps its branches, and the next curation doesn't pick it up; the Dispatcher leaves a running operator session alone;
  `sessions.worktrees` on a session with commits, uncommitted files and a moved main.
- mtv tests: the launch, stop and cancel routes call the right tools with the right parameters;
  launch is refused (403) without `allow_sessions`, while stop and cancel work with
  `allow_actions` alone; the
  smoke test covers the launch page and each session state.
- The operator has run one real one-shot session from the console on a local loop and on a
  container loop.

### Task B: interactive sessions

The operator talks with their agent in the browser, in a simple terminal on the session page,
as they would in a shell. The agent keeps running when the browser closes, and the operator can
come back to it.

10km:

- `10km session start <user> --terminal [--cols N --rows N]`: creates the session and runs
  `OPERATOR_AGENT` interactively (no `ONE_SHOT`) on a pseudo-terminal held by a small host
  process (standard library `pty`), started through the launcher and detached. The host:
  - appends everything the agent writes to `<session dir>/terminal.log` (raw bytes);
  - takes input from `<session dir>/terminal.in` (a FIFO) and window-size changes from
    `<session dir>/terminal.ctl`;
  - exits when the agent exits, recording the exit code.
- `10km session run <name> --terminal`: starts the agent again in an existing active session
  whose agent has exited (refused while one is alive). Output continues in the same
  terminal.log, after a separator line.
- In a terminal, without the console, `10km session start <user>` works as today.

Tools:

| Tool | Params | Returns / does |
|---|---|---|
| `sessions.start_interactive` | `user, cols=120, rows=36` | `10km session start <user> --terminal …` |
| `sessions.restart_interactive` | `name` | `10km session run <name> --terminal` |
| `sessions.terminal_read` | `name, offset=0, max_bytes=8192` | `{data (base64), offset, alive, code}`: terminal.log from `offset`; `max_bytes` up to 1 MB (the default keeps the payload budget; mtv passes its own) |
| `sessions.terminal_write` | `name, data (base64)` | writes to terminal.in; error when the agent isn't alive |
| `sessions.terminal_resize` | `name, cols, rows` | writes to terminal.ctl |

`terminal_write`, `terminal_resize` and the two start tools are write tools (not listed with
`--read-only`); `terminal_read` is a read tool.

Console:

- The launch page: username, *start*. The session opens on its page with the terminal.
- The terminal: a terminal emulator in the page, bundled with mtv and working offline, as
  ECharts is (xterm.js, MIT; its licence shipped next to it). It polls
  `terminal_read` from its last offset (every 250 ms while the page is visible, backing off when
  idle), sends keystrokes with `terminal_write`, and its size with `terminal_resize`. Opening
  the page later replays terminal.log from the start (or its last 1 MB) and continues.
- When the agent has exited: the exit code, and *restart agent*.
- Only one browser tab writes at a time: other tabs viewing the session are read-only, with a
  *take over* button.
- Keystrokes are actions: they need `allow_actions` and `allow_sessions`, and the same
  authentication and same-origin checks as every other action (mtv's Security section). mtv's action log records that a
  terminal was opened, by whom, not the keystrokes.

**Done when:**

- From the console, the operator starts an interactive session and holds a conversation with
  the agent (Claude Code's full-screen interface included): typing, editing a line, `Ctrl-C`,
  arrow keys and resizing the window all work.
- Closing the browser leaves the agent running; reopening the page shows what happened and
  continues the conversation.
- *stop agent* stops it within `KILL_GRACE`; *restart agent* starts a new one in the same
  session; once the agent marks the session done, the page follows it to `merged`;
  *cancel session* ends it unmerged, as in task A.
- A second tab sees the terminal read-only until it takes over.
- 10km tests, with a fake interactive agent (a script that echoes input and prints a prompt):
  the host records output, takes input and resizes, survives the caller exiting, records the
  exit code; `run --terminal` is refused while the agent is alive; `terminal_read` from an
  offset returns exactly the bytes after it; terminal tools are absent with `--read-only`.
- mtv tests: the terminal routes refuse without `allow_actions`, without `allow_sessions`, or from
  another origin; the smoke test
  types into the terminal against the fake agent and sees the echo.
- The operator has held a real interactive session from the console on a local loop and on a
  container loop.

## 5. Order of work

1. Setup, before anything else is merged:
   - 10km: `docs/requirements-mcp.md` (§0), first version;
   - mtv: golden files from 0.1's `data.py` on every fixture loop;
   - both: `scripts/isolated`, then the Curator switches the gates to their full form (§6).
2. 10km: the protocol module, the read tools and `loop.changes`, with the data rules and tests.
3. 10km: the write tools.
4. mtv: `client.py` and the route mapping; delete `data.py` and the subprocess runner.
5. Task A, one-shot sessions (§4): 10km, then mtv.
6. Task B, interactive sessions (§4): 10km, then mtv.
7. mtv: `exec` settings and container loops; docs.
8. **Operator:** run mtv 0.2 against a local loop and a container loop, and release. The loop
   doesn't release, tag or push.

## 6. Gates

Until `scripts/isolated` is merged, both tiers run, in `config.env`:

    10km: env -u LOOP_ROOT -u MSM_DB -u LOOP_SESSION make test
    mtv:  env -u LOOP_ROOT -u MSM_DB -u LOOP_SESSION make test

When it is merged, the Curator changes them (a commit to the loop repo's `config.env`, noted in
the cycle's curation) to the full form. `WORKER_GATES` (Workers, before done):

    10km: scripts/isolated make test
    mtv:  scripts/isolated make test

`VALIDATION_GATES` (Curator) runs those, and:

    10km: PATH="$PYTHON39_BIN:$PATH" scripts/isolated make test
    mtv:  PATH="$PYTHON39_BIN:$PATH" scripts/isolated make test
    10km: scripts/isolated make conformance
    mtv:  scripts/isolated make parity
    mtv:  scripts/isolated make conformance

The Curator adds each later gate (`parity`, `conformance`) once its target exists, in the same
way. A gate whose target doesn't exist yet isn't listed.

| Gate | Where | Checks |
|---|---|---|
| unit tests | both, `make test` | everything in the Tests parts of §2, §3 and §4 |
| parity | mtv, `make parity` | each read tool's output on each fixture loop equals the 0.1 golden file (from step 1) |
| conformance, server | 10km, `make conformance` | the official SDK's client (`MCP_SDK_PYTHON`) discovers `10km mcp` on each fixture, lists tools, calls each read tool, validates `structuredContent` against `outputSchema`; with `--read-only`, no write tools listed |
| conformance, client | mtv, `make conformance` | mtv's client against a server built on the official SDK: discover, call, `isError`, revision mismatch |
| payload budget | 10km, in `make test` | each read tool at default parameters returns under 16 KB on the largest fixture |
| isolation | both, in `make test` | `scripts/isolated` refuses when `LOOP_ROOT` or `MSM_DB` would leak, and strips `msm`/`10km` from `PATH` |
| Python versions | both | `make test` on Python 3.9 (`PYTHON39_BIN`) and the host's newest Python 3; also in each repo's GitHub workflow |

The conformance targets use `MCP_SDK_PYTHON`, and need no network. The Planner or the Curator may
change golden files when a difference from 0.1 is intended; the commit says which difference and
why.

## 7. Operator decisions

None open. The loop escalates any new decision only the operator can make
(`prompts/escalation.md`).
