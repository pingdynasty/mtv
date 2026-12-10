# mtv, the monkey televisor

A web console for [10km](https://github.com/pingdynasty/10km) loops: escalations, the current
cycle, sessions, schedules, repositories, history, cost and metrics, with a small set of operator actions
and operator sessions (an agent working on the loop's repos, started and watched from the page).

mtv is an MCP client of every loop it watches: each loop's own `10km mcp` serves its state and
operator actions (MCP revision 2026-07-28, over stdio), and mtv reads no loop files itself. It
needs loops on a 10km that has `10km mcp`; an older loop is shown as needing a 10km update.
Python 3.9+, standard library only. The page bundles its chart library
(Apache ECharts) and works offline. Demo: [tenkm.org](https://tenkm.org/). The design of mtv
as an MCP client is in [docs/spec-10km-mcp.md](docs/spec-10km-mcp.md).

## Install

    pip install git+https://github.com/pingdynasty/mtv     # or: python3 -m pip install .
    mtv --help

Or run it from a checkout without installing: `python3 -m mtv`, or from the image:
`docker run ghcr.io/pingdynasty/mtv:latest --help` (see [Where to run it](#where-to-run-it)).

## Run it

    mtv ~/loops/myloop                       # read-only, http://127.0.0.1:8710/
    mtv ~/loops/a ~/loops/b --open           # several loops, with a switcher
    mtv --allow-actions ~/loops/myloop       # with the buttons that change a loop
    mtv --allow-actions --allow-sessions ~/loops/myloop   # ... and operator sessions
    mtv --read-only ~/loops/myloop           # loops' servers without write tools, whatever else is set

The page's address names the loop it shows (`?loop=<id>`, followed by the view, e.g.
`?loop=a#/session/<name>`), so each tab can show a different loop and a bookmark opens the same
loop and view; without it, the page opens the loop last chosen in this browser. The address never keeps
`?token=`: the page drops it once the cookie is set, so on another machine a bookmark needs the
token again after the browser restarts (the cookie lasts the browser session).

At startup mtv starts each loop's `10km mcp` and prints one line per loop (its root, its exec
prefix if any, or why it is unavailable), then the address and whether actions and sessions
are on.

### What changed from the console before 0.1.0

- Before 0.1.0, mtv read each loop's database and files itself (`mtv/data.py`) and ran its `msm`
  and `10km` commands, sourcing `host.env`. Now it does neither: every page request and every action
  is a tool call of the loop's own `10km mcp`, so a loop needs a 10km that has it. The page
  and its JSON API are unchanged.
- Loops in containers are reached through an `exec` prefix (`docker exec -i ...`) instead of a
  bind mount.
- `--read-only` starts every loop's server without write tools.
- The *Run 10km metrics* buttons are gone: the Sessions page under History and each cycle's
  page show each session's times, agent time, turns, tokens and cost; `10km metrics` and
  `10km doctor` run from a shell.
- 0.1's launch of an operator session without an agent is gone: with `--allow-sessions`, the
  console starts one-shot and interactive operator sessions, each with your agent.

See [CHANGELOG.md](CHANGELOG.md) for the details.

## Settings

Settings come from a JSON file: `--config PATH`, else `$MTV_CONFIG`, else
`~/.config/mtv/config.json` (a missing default file is fine when loops are given on the command
line; a missing `--config` file is an error). Command-line loop roots are added to the file's
loops, and command-line flags override the file's settings. An unknown top-level key is an error.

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

| Setting | Type | Default | Flag | Meaning |
|---|---|---|---|---|
| `loops` | list | `[]` | `LOOP_ROOT ...` | The loops to watch: objects with the keys below, or a root as a plain string. Two entries are the same loop when both `exec` and `root` match. |
| `loops[].root` | string | required | | The loop's root (the folder holding `.10km/`). Without `exec`, a local path: `~` is expanded and it is made absolute. With `exec`, the loop as the exec command sees it, used as written. |
| `loops[].name` | string | the root's last component (for an `exec` loop whose root has none, the prefix's last word) | | Shown in the switcher; its slug is the loop's id in URLs (`-2`, `-3` ... added to repeats). |
| `loops[].exec` | list of strings | none | | A command prefix that runs the loop's `10km mcp`, such as `["docker", "exec", "-i", "beta"]`: see [How mtv reaches a loop](#how-mtv-reaches-a-loop). Non-empty, each string non-empty. |
| `tenkm` | string (path) | none | `--tenkm DIR` | Serve every local loop with this 10km checkout (`<tenkm>/bin/10km mcp`, with `LOOP_ROOT=<root>`) instead of its own `central/loop`. Doesn't apply to loops with `exec`. |
| `host` | string | `127.0.0.1` | `--host H` | Address to listen on. |
| `port` | integer | `8710` | `--port N` | Port to listen on. |
| `allow_actions` | boolean | `false` | `--allow-actions` | Enable the buttons that change a loop (see [Actions](#actions)). While off, loops' servers start with `--read-only`. |
| `allow_sessions` | boolean | `false` | `--allow-sessions` | Also let the console start operator sessions and their agents, and type into their terminals. Needs `allow_actions`; see [Operator sessions](#operator-sessions). |
| `read_only` | boolean | `false` | `--read-only` | Start every loop's server with `--read-only`: no write tools, so no actions even with `allow_actions`. |
| `operator` | string | `$USER` | `--operator NAME` | Name recorded with each action in the action log, and passed with escalation answers and resolutions. |
| `token_env` | string | `MTV_TOKEN` | | Environment variable holding the access token (see [Security](#security)). |
| `state_dir` | string (path) | `~/.local/state/mtv` | | Where mtv keeps its action log, `actions.jsonl`. |

Flags with no setting: `--config PATH`, `--no-token` (see [Security](#security)), `--open`
(open the page in a browser) and `--version`.

## How mtv reaches a loop

For each loop, mtv runs the loop's own MCP server, `<root>/central/loop/bin/10km mcp`
(`<tenkm>/bin/10km mcp` with `LOOP_ROOT=<root>` when `tenkm` is set), with `--read-only` when
actions are off or `read_only` is set, and keeps one running per loop. 10km reads the loop's
settings itself; mtv sources nothing. The server runs with mtv's environment,
less `LOOP_ROOT`, `MSM_DB`, `LOOP_SESSION`, `USAGE_LOG`, `MSM_LOG` and mtv's token variable, so
it acts as the operator. Each page request is a tool call (`loop.live`, `cycles.list`, ...),
and the live view is refreshed when `loop.changes` says the loop changed.

mtv works with loops on 10km 0.1.0 and later, and finds out what a loop's server offers from
its tools/list. With 10km 0.2's `status.get` (`10km status --json`'s report as data), the status
view is built from it (loop, dispatcher, budget, the current cycle and its tasks, active
sessions and those waiting to be curated with their start and duration, your escalations and
answered issues, the first four of each and how many more by severity, counts, repositories),
and its `version` gives the loop's 10km and commit; on a 10km 0.1.0 loop, the status view is
`status.report`'s text and the version is what the server reports in serverInfo (a 10km 0.1.0
has no release number of its own there). mtv shows the serverInfo version at once and the
commit once status.get has answered (one background call per server start, tried again 300 s
after a failure, or the status view);
if the two versions differ, the loop's 10km was upgraded after its server started, and the page
says to restart mtv to reconnect. The sidebar shows mtv's version and the loop's 10km; the
settings page shows mtv's under *Versions*, and each loop's 10km with that loop under *Loops*.

Issues: from 10km 0.4, an issue's id is a number and its type any label.
mtv refers to an issue as `issue<id>` (`issue12`, in the status view and a session's open
issues; its page is `#/issue/12`) and heads its page, box and row, and its line in the sidebar's
*Needs you*, with `Issue 12`. It shows a type other
than `escalation` as a label, and the issues page filters by `all`, `escalation`, `backlog` and
each other type the loop has. The sidebar's *Needs you*, the tab, the dashboard's boxes and the
list of loops show `loop.live`'s open escalations (type `escalation`) assigned to the operator,
so an issue of another type assigned to the operator appears only in the status view, the
issues page and the page of a session it names. The status view reads
`10km status --json` format 3, which lists every open issue assigned to the operator, counts
the other open issues by role and type, and lists the schedules; and format 2 (10km 0.4), the same
with audits for schedules (mtv no longer shows audits). On a loop before 10km 0.4, issue ids are
uuids, an escalation is named by the `ESCn` in its title, and the status view reads format 1, as before.

Schedules: from the 10km after 0.4, a loop runs scheduled agent sessions, the Auditor among
them (the built-in `auditor` schedule); audits are gone (an Auditor run leaves its findings as
commits and issues, as other sessions do). The sidebar's *Schedules* page (`#/schedules`;
`#/schedules/<name>` marks one) lists each schedule (`schedules.list`): its name, times and
timezone (UTC when none), its prompt file, whether it is enabled, when it is next due (or *after
cycles*, for `@cycles N` only), and its last run, linking to that session's page, with its status
and how long it took. Every schedule is a role: its runs have its name as their role, and are
named `schedule-<name>-<n>-<random>` (older Auditor sessions keep `auditor<n>-<random>`, role
`auditor`). *Its sessions* opens the Sessions page (History) filtered by that role, and a
session whose role is a schedule's name links to it from its page. The Sessions page's role
filter and the timeline's lanes list the fixed roles (planner, worker, curator, operator), then
the loop's schedules; a session of any other role still shows, its lane last. The status view
shows how many open issues are assigned to each schedule. On a loop on an older 10km, the page
says the loop needs a 10km update; everything else works as before. mtv doesn't create
schedules: see [Actions](#actions).

A stopped loop is shown in green when its reason is `done`, and in red for any other reason or
none (the dashboard's LOOP box, the status view's state, the sidebar's cycle); a running one in
the theme's accent colour. The done escalation, the blocking one to you whose title starts with
`done`, is green on the dashboard, in *Needs you* and as the tab icon's dot (unless another
blocking one is open: red wins over green, green over amber); other blocking escalations stay red.
The tab icon's dot shows a stopped loop's state first, green for `done` and red otherwise, before
any escalation. Each theme has its own green, used only for this done state.

If the server exits, mtv restarts it after 1, 2, 4 ... up to 60 seconds; meanwhile the page shows
the loop as unavailable, with the reason. A loop whose `10km mcp` exits before answering (a 10km
from before `mcp`) is shown as needing a 10km update, with the commands that merge 10km's
`origin/main` into the loop's `central/loop`; a server that speaks another MCP revision is shown
with both revisions, and one that lacks a tool the page needs as needing a 10km update.

### Container and remote loops

A loop in a container, or on another host, is reached through an `exec` prefix, a non-empty list of strings, instead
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
prefix. For a loop on another host, over ssh:

```json
{"name": "gamma", "exec": ["ssh", "-T", "-o", "BatchMode=yes", "loophost"], "root": "/home/alice/loops/gamma"}
```

`BatchMode` (never prompt) is needed: use a key or an ssh agent, and connect once by hand so the
host key is known; `-T` (no terminal) is a safeguard. The remote shell re-parses the command, so
`root` must be an absolute path without spaces. The remote `python3` must be 3.9 or later: if the default one is older, add `"PATH=/opt/python3/bin:$PATH"`
as the prefix's last word. The settings page and mtv's startup lines show the prefix.

## Search, budget and notifications

- **Search.** The sidebar's search box (under *+ launch session*) searches the shown loop: its
  issues (`issues.list`'s `q`: title, description and resolution), sessions (`sessions.search`'s
  `q`: the session's name) and cycles (`cycles.list`'s `q`: headline and report), each matched
  by the loop's server, case-insensitive. The results page (`#/search/<q>`) lists the first 10
  of each kind, grouped, with the matches marked; each row opens its page, and *all N matching …*
  opens the Issues, Sessions or Cycles page (History) filtered by the same text. It searches as
  you type (after 0.3 s, or at Enter).
- **Budget.** *Cost and metrics* starts with the loop's budget, from `status.get`'s `budget`
  (`10km config set budget.total N`; 10km 0.2 and later): spent of the total and what is left,
  in the budget's unit (dollars, or credits once any run reports them; the two are never
  added), and the rate of spend from `metrics.buckets`: per cycle, the average of the last 5
  closed cycles with spend; per day, over the last 24 hours and the last 7 days (hour buckets,
  each window cut to the loop's age, and no rate under an hour); and when the budget runs out
  at the 7 days' rate (else the 24 hours'), with about how many cycles that leaves. It says
  *no budget* when none is set, *not enough data* without spend to project from, and *reached*
  once spent. It is read-only, and is read again only when the loop's spend changes
  (`status.get` is slow). On a loop whose 10km has no `status.get`, it says the loop needs a
  10km update. With `--allow-actions` it also sets the budget: see [Loop health](#loop-health).
- **Desktop notifications.** Off by default; *Settings* turns them on (kept per browser, like
  the theme), which asks the browser's permission. While the page is open, it notifies once
  for each new blocking escalation assigned to you on any loop mtv watches (the done one says
  *done*), and once each time a running loop stops, with its reason; never for what it finds
  when the page loads or the setting is turned on. It reads the shown loop's live state, as
  the tab's dot does, and every refresh interval the other loops' (`/api/<loop>/live`, which
  answers 304 while a loop is unchanged). Clicking a notification focuses the tab and opens
  that loop, on the escalation's page. A loop that stops for a blocking escalation gives both, and
  a stop made from mtv notifies too. Browsers allow notifications only over https or from
  localhost; elsewhere the setting says it isn't available.

## Loop health

From the 10km after 0.5 (10km's M118-M121). Each part is optional: on a loop whose 10km lacks it,
the page leaves it out (the Gate failures page, opened by its address, says the loop needs a 10km
update), and everything else works.

- **Launch backoff.** When any role has strikes in a row (`loop.live`'s `launch_backoff`: failed
  launches, or sessions that ended without being done, as the Dispatcher counts them), the
  dashboard shows a line under its heading with each such role, its strikes of the limit
  (`LAUNCH_STRIKE_LIMIT`; *no limit* when 0) and, while its launches are held, until when and
  how long is left; red once a role is at the limit. When the Dispatcher stopped the loop at the
  limit, the heading shows its reason (`launch backoff: N strikes of <role> in a row`), and the
  line says so and has *resume* (with `--allow-actions`, as the LOOP box's): `10km resume` ends
  every role's streak, and its confirmation says so whenever a role has strikes.
- **Gate failures.** *Gate failures* in the sidebar, and *gate failures →* on the dashboard, open
  `#/gates`: a compact list of the failed gate runs (`gates.failures`: an exit status other than 0,
  or killed), newest first, 20 at first and 20 more at each *load more*, up to the latest 200 (each
  time the shown ones are read again in one request, so a run failing meanwhile can't show twice), each with when it ended
  (or started, for a killed run), its cycle and session (links), repo, command, and exit status or
  *killed*. A cycle's page and a session's page list their own failed runs, when they have any,
  with how long each took and the end of its log (up to about 2000 characters) as plain text (10km
  strips terminal escapes; the page escapes the rest), or that its log is gone. On a 10km whose
  `gates.failures` has no `session`, mtv finds a session's runs among the latest 200.
- **Host monitor.** The dashboard's host row (`host.stats`, read by the loop's 10km on the loop's
  host): CPU %, from the host's CPU time counters (`cpu`) between two readings, once there are two
  (a reading whose counters went back or stood still is skipped; without counters, as on macOS or on
  an older 10km, the CPU load leads instead), then the CPU load (1, 5 and 15 minutes) against the
  CPU count; and memory and the loop root's file
  system each as used of the total, with the percentage used, then what is available or free, in
  binary units (GiB, TiB), each graphed since the page opened. The page keeps
  the readings itself, per loop, at most 240 (an hour at the fastest rate), and reads one with the
  live view's refresh, at most every 15 s per loop, only while the dashboard is shown and the page
  is visible. The disk is shown in amber, with a
  warning, when less than 10% of it or less than 5 GB (4.7 GiB) is free. A figure the host doesn't report
  is left out.
- **Setting the budget.** With `--allow-actions`, the budget box on *Cost and metrics* has a
  *set budget* field: a number above 0, in the budget's unit. It asks first, showing the command
  (`budget.set`: `10km config set budget.total <n>`), then reads the budget again. The previous
  total is not kept. The server takes only a JSON number, finite and above 0. A loop whose 10km
  lacks `budget.set` has the field off, with the reason.

## Actions

With `--allow-actions`, the page can manage issues, stop, kill, start, resume and
dispatch the loop, set its budget (see [Loop health](#loop-health)), stop or cancel an operator session, and on the Schedules page run a schedule
once, now (*run now*, `10km schedule run`), and change its times, prompt file, timezone, time-out
and whether it is enabled (*edit*, `msm schedule update`, sending only the fields that changed: a change of
times or timezone sets when it is next due from now; a blank timezone is UTC, and a blank
time-out clears it, so runs take their role's). Each asks for confirmation first. It doesn't
create schedules: the page points to an operator session for that, which runs `msm schedule
create`. A loop
whose server lacks `schedules.run` or `schedules.update` has these two off, with the reason, and
its other actions on.

Issues: an issue's page has, for any open or answered issue (backlog items and issues assigned
to the loop's roles as well as escalations to you), in its RECORD box, its severity (low, high or
blocking), `urgent_if` (a text; empty clears it, sent as null) and *assigned to* (the Planner, the Curator, the
operator or one of the loop's schedules), sent together by *update*: one `msm issue update <id>
{…}` with the fields that changed, through `issues.update`, asked first with the command, and then
the box shows what the loop holds (on a 10km whose `issues.update` takes the severity alone, the
other two are shown as text, with why). Below it, a text, and *answer*
(an open issue only: the role that raised it acts on the answer) and *resolve* (open or answered:
it is closed, with the text as its resolution). The text is required; answering an issue assigned
to another role than yours, resolving, and changing a severity ask for confirmation first. The
issues page has a quick severity control (that field alone) in the rows of open and answered issues; the dashboard's
escalation boxes answer and resolve as before. A resolved issue has no controls. A loop whose
server lacks `issues.update` (a 10km before it) shows the record's values as text on the issue page,
with the reason (the issues page shows the severity as text), and its other actions on. Without
`--allow-actions` there are no issue controls (an escalation to you shows its box, disabled, with
why).

New issues: *+ backlog*, under *+ launch session* in the sidebar, opens the New issue page
(`#/newissue`) for a backlog item for the Planner, severity low; the issues page's *new issue*
opens the same form, and an issue's *follow up* opens it with the description `Follow-up to
issue<N>: `. The form takes the type (`backlog`, `escalation` or any label), whom it is for (the
Planner, the Curator or one of the loop's schedules), the severity, a title (required), a
description and, optionally, when it becomes urgent (`urgent_if`). *create* asks first, runs `msm
issue create` through `issues.create` as the operator, then opens the new issue's page. A loop
whose server lacks `issues.create` (a 10km before it) has these off, with the reason.

mtv doesn't mark sessions done: the loop's agents do. Each is a call of one of the loop server's write
tools (`issues.answer`, `loop.kill`, `sessions.cancel`, ...), which runs the loop's own `msm` or
`10km` command, so the commands' own checks apply (for example, resume is refused while a blocking
escalation is open). Answers and resolutions pass
the `operator` name, and 10km appends `(by <operator> via mtv)`. A loop whose server lacks one of
the write tools has its actions off, with the reason.

Every write-tool call mtv makes is logged in `<state_dir>/actions.jsonl`, one JSON object per
line with 0.1's fields: `at`, `loop`, `root`, `operator`, `argv` (the command the tool runs),
`code`, `secs` and `err`; a call that couldn't be made is logged with `code` null. Keystrokes and
terminal resizes are not logged (see [Security](#security)). Reads aren't logged.

`10km metrics` and `10km doctor` have no tool and run from a shell; the page shows the
figures of `10km metrics` (per session: times, agent time, turns, tokens, cost) on the Sessions
page under History and on each cycle's page, from `sessions.search`. Figures no run reports
(turns and tokens from some harnesses, cost from one that reports neither dollars nor credits)
are left out, and so are table columns no session on the page has. Start-time columns show
the time, or how long ago: click a column's header to switch (kept per browser). Sessions and
cycles show how long they took (a cycle from planned to curated), or "so far" while open.

The sidebar's « button collapses it to a narrow strip, and » expands it again (kept per
browser, like the theme).

### Operator sessions

An operator session is a session with a worktree of every repo on its own branch and your agent
(`OPERATOR_AGENT`) working in it; when it is marked done, the Curator merges it (10km's
`docs/usage.md`). The console has no session without an agent.

- **Launch** (needs `--allow-sessions` and `--allow-actions`): the launch page takes your
  username and the instructions (required), shows the command it runs,
  `10km session start <user> --detach -- <instructions>` (the tool `sessions.start_one_shot`),
  and opens the new session's page. The agent runs unattended in the background, with its
  harness's permission checks off, as the loop's agents do; closing the browser doesn't stop it.
- **Session page**: its state (running; agent exited, with its exit code; done, waiting for the
  Curator; merged, with its commits on the curated branch; cancelled, with when, by whom and each kept branch
  with its last commit, and no buttons), from the session's own record; the open issues naming
  it, of any type, each linking to its page (they don't change its state); and per repo its branch,
  commits ahead and behind, uncommitted files and diffstat (`sessions.worktrees`); agent.log,
  refreshed while the agent runs. With actions on: *stop agent* (`10km session stop`) and
  *cancel session* (`10km session cancel`: the work isn't merged, uncommitted changes are
  lost, the branches keep the commits; its confirmation lists the uncommitted files that would
  be lost). These two need `allow_actions` only. There is no *mark done*: your agent marks its
  session done (`10km session done`) when its instructions say so. A done session, waiting for
  the Curator, offers only *cancel session*, and, for an interactive one, *stop agent* until its
  agent's exit is recorded (an agent marks its session done, then reports).
- **Dashboard**: operator sessions are in the sessions table with the others: role `operator`
  with the user and kind as tags, and as status the state the session page shows, with commits
  ahead and uncommitted files. A row opens the session's page. Closed operator sessions are on
  the Sessions page (History; role *operator*); *+ launch session* in the sidebar starts one.

- **Interactive sessions** (the launch page's *interactive* choice; same settings): you talk
  with your agent in a terminal on the session's page. *Start* runs
  `10km session start <user> --terminal --cols N --rows N` (`sessions.start_interactive`,
  sized to fit the page) and opens the session. The agent runs on a pseudo-terminal held in
  the background by 10km, so closing the browser doesn't stop it; opening the page again
  replays the last 1 MB of its terminal.log and carries on. The page reads the terminal every
  250 ms while it is visible and busy, less often when idle or hidden, sends your keystrokes
  (`sessions.terminal_write`) and its size (`sessions.terminal_resize`). When the agent exits,
  the page shows its exit code and *restart agent* (`10km session run <name> --terminal`), for
  an active session; once the session is done and its agent has exited, the terminal is a
  read-only record.
  Only one browser tab types at a time: it holds a writer lease from mtv's server, renewed
  every 5 s and lost after 15 s without renewal; other tabs show the terminal read-only, with
  *take over*. A tab keeps its lease across reloads (in sessionStorage, claimed at load, so a
  duplicated tab doesn't share it). The shared buttons (*stop agent*, *cancel session*) work as for
  one-shot sessions.
- **The terminal emulator** is [xterm.js](https://xtermjs.org/) 6.0.0 with its fit addon
  (`@xterm/addon-fit` 0.11.0), both MIT, bundled unmodified like ECharts and loaded from mtv's
  own server: `mtv/static/vendor/xterm.js`, `xterm.css` and `addon-fit.js`, with their licences
  next to them (`XTERM-LICENSE`, `ADDON-FIT-LICENSE`) and `XTERM-NOTICE` giving each file's
  package, version and sha256. The fit addon sizes the terminal to its box, and mtv sends that
  size to the agent's terminal. If the files are missing, the page shows the terminal as plain
  text (escape sequences stripped), read-only, with a note saying so.

With actions off, or `--read-only`, the console shows sessions' state, worktrees and terminal
output only: no launch, no buttons and no typing. A session's exit code, one-shot or
interactive, comes from `sessions.get`'s `exit_code` (10km's M110; a 10km older than that gives
an interactive session's from `sessions.terminal_read` and a one-shot's not at all).

What is logged for sessions: launches, interactive starts, restarts, *stop agent* and
*cancel session*, like other actions; for a terminal, that it was opened for typing (at the
first keystroke under a lease, or at a take-over), by whom, never the keystrokes.

mtv trusts a watched loop as much as it trusts itself: the loop's code runs with mtv's user and
in mtv's environment. Run mtv inside the same sandbox as the loop, not outside it (see
[Where to run it](#where-to-run-it)).

## Security

- **Nothing beyond the host by default.** mtv listens on 127.0.0.1, with actions and sessions
  off. With no token configured, it serves only requests from this machine, without a token.
- **Tokens.** When mtv listens on any other address, or a token is set, every request needs the
  token, local ones included: `Authorization: Bearer …`, or open the page once with
  `?token=<token>`, which sets a cookie (`HttpOnly`, `SameSite=Strict`).
  - **`$MTV_TOKEN` set** (or the variable named by `token_env`): that token is used, also on
    127.0.0.1, and never printed. It is never read from a loop's files, and never passed to a
    loop's server.
  - **Not set, non-local address:** mtv generates one for the run and prints it with a login
    link, so `docker logs <container>` shows it. It changes on every restart.
  - **`--no-token`:** no access control at all. Anyone who can reach the port can use mtv,
    including its actions if they're enabled. Use it only behind a proxy or network that does its
    own authentication.
- **Same origin.** Every action request (a POST) whose `Origin` names another host is refused
  (403).
- **Read-only.** With `allow_actions` off (the default) or `--read-only`, loops' servers start
  with `--read-only`, so they have no write tools at all, and mtv refuses every action that writes (403); the read
  *status* still works.
  The page shows why its buttons are off.
- **`allow_actions` as the operator.** With `allow_actions`, mtv acts as an operator on the
  loop's host: besides the loop's state, it may change the loop's settings, so far the budget
  (`10km config set budget.total`), which only the operator may do.
- **`allow_actions` and `allow_sessions`.** `allow_sessions` is a separate switch, off by
  default, because a session's agent runs unattended with its harness's permission checks off:
  anyone who can use the console with it on can have an agent change the loop's repos. The
  server refuses (403), not only the page, any request that starts an operator session or its
  agent, or types into one, unless both `allow_actions` and `allow_sessions` are on; with
  `allow_actions` alone it can still stop and cancel sessions. A schedule's *run now* needs
  `allow_actions` only, like *dispatch* and *resume*: the loop then starts its own scheduled
  session, running what the schedule already says (mtv never sets that). The same token and same-origin checks
  apply as to other actions.
- **Terminals.** A terminal is a shell-like channel into an agent with its permission checks off.
  Typing, resizing, *restart agent*, starting an interactive session and taking the writer lease
  are actions: refused (403) without `allow_actions` and `allow_sessions`, from another origin,
  or with `--read-only`; a keystroke without the tab's current lease is refused (409).
  Reading a terminal is like reading agent.log: any authorised viewer can. The action log
  (`actions.jsonl`) records that a terminal was opened for typing (at the first keystroke or a
  take-over), by whom, but never the keystrokes; restarts and starts are logged like other
  actions.
- **Docker.** A container loop's `exec` prefix makes mtv run `docker exec`, so mtv's user needs
  access to the docker daemon, which is root-equivalent on the host.
- For HTTPS, put mtv behind a reverse proxy (for example Caddy or nginx).

## Where to run it

Because mtv runs the loop's own code, it belongs in the loop's sandbox:

- **Same VM or host, same user as the loop:** the loop's code runs with exactly the constraints
  the loop already has. This is the recommended setup. Note that anything running as that user,
  including the loop's agents, can read mtv's environment (`/proc/<pid>/environ` on Linux), so
  treat `$MTV_TOKEN` as readable by the loop.
- **On the host, for a container loop:** give the loop an `exec` prefix
  (`["docker", "exec", "-i", "myloop"]`, see [Container and remote loops](#container-and-remote-loops)), so its
  `10km mcp` runs in the container, with no bind mount. mtv's user then needs access to the
  docker daemon, which is root-equivalent on the host.
- **On another machine, for a remote loop:** an `ssh` prefix runs its `10km mcp` on the loop's
  host as the ssh user; nothing is installed or opened there beyond ssh.
- **A separate sidecar container** is a different sandbox from the loop's. Keep it read-only.
  The image has no docker CLI or ssh client, so it watches a bind-mounted local loop:
  `docker run -v <loop>:<loop> -p 127.0.0.1:8710:8710 ghcr.io/pingdynasty/mtv:0.4.0 <loop> --host 0.0.0.0`
  It is read-only by default, and the generated token is in `docker logs`. Its user, uid 1000,
  must be able to write the loop's `.10km/` (see below).

SQLite in WAL mode needs write access to `.10km/` even for reading (for its `-shm` file), so the
user that runs a loop's `10km mcp` (mtv's user, the ssh user, or the `docker exec` user) must be
the loop's user (uid 1000 in the 10km image) or in its group.

## Development

    make test        # unit tests, in parallel processes (standard library only)
    make smoke       # browser smoke test (needs: pip install playwright && playwright install chromium)
    make conformance # mtv's MCP client against a server built on the official MCP SDK (needs MCP_SDK_PYTHON)
    make parity      # a real `10km mcp` against the pre-0.1.0 console's golden files (needs a 10km checkout)

`make test` is the quick check to run before every commit: all of `tests/test_*.py` (the
client, the loops, the server and its API against fake `10km mcp` servers, the settings, the
docs), well under a minute. It needs nothing beyond Python 3.9+ and git: no 10km, no MCP SDK,
no Playwright. `tests/run.py` hands the tests out one at a time to worker processes, as many as
there are CPUs but at least 2 (`make test JOBS=4`; `JOBS=1` runs one test at a time). It lists
failures as they happen and ends with a summary: the failures' tracebacks, the slowest tests and
the counts. A test that runs past 300 s (`make test TIMEOUT=60`) has its worker killed and
counts as an error, as does one whose worker dies or whose module fails to import; Ctrl-C stops
the run (exit 130). `python3 tests/run.py -v TestServer` runs only the tests whose id contains
`TestServer`, with a line and a time for each (and a skipped test's reason).

The GitHub workflow (`.github/workflows/test.yml`) runs on pull requests to main, and on pushes
to main and release tags from the image workflow (see [Releases](#releases)), on Python 3.9 and 3.14 (pinned): `make test`, then `make smoke` (Playwright, pinned per
Python, with its Chromium), `make parity` against 10km's main (checked out beside mtv) and `make
conformance` with the MCP SDK in a virtualenv of its own. To run them locally as CI does:

    python3 -m venv /tmp/pw && /tmp/pw/bin/pip install playwright==1.65.2 && /tmp/pw/bin/python -m playwright install chromium
    PATH=/tmp/pw/bin:$PATH make smoke
    make parity                                   # with 10km checked out at ../10km, or TENKM=<checkout>
    MCP_SDK_PYTHON=<venv with mcp 2.3.0>/bin/python make conformance

`make smoke` opens every view of the page in Chromium against fake servers and fails on any
script error or empty chart (a few minutes). Without Playwright it prints a note and exits 0, so
it stays optional locally; with `SMOKE_REQUIRED=1`, as in CI, it fails with exit 2 instead.

`make conformance` runs mtv's client under `python3` against `tests/sdk_server.py`, which runs
under `$MCP_SDK_PYTHON`, the Python of a virtualenv with the official MCP SDK (`mcp` 2.3.0+, MCP
2026-07-28; test-only, no network). Without it, the target fails with exit 2 and says so.

`make parity` checks that a real `10km mcp` serves what the pre-0.1.0 console showed: `tests/parity.py` builds
each fixture loop, starts `<10km>/bin/10km mcp` on it through `mtv/client.py`, makes one call
per golden file in `tests/golden/<fixture>/` and compares the output with the file (after
undoing 10km's stated differences from 0.1 and normalising paths, `alive` and the time). It also
fails if a read tool has no golden file with content. The 10km is `$TENKM` if set, else the
sibling checkout `../10km`; without one that has `mcp`, the target fails with exit 2 and says so.

`scripts/isolated <command>` runs a command cut off from any live 10km loop: `LOOP_ROOT`,
`MSM_DB`, `USAGE_LOG`, `MSM_LOG` and `LOOP_SESSION` unset, a fresh `TMPDIR`, and the loop's
`msm` and `10km` off `PATH`. Run tests through it when working inside a loop:

    scripts/isolated make test

The server tests run against fake `10km mcp` servers (`tests/fake_loop_server.py`) that answer
from the golden files, the pre-0.1.0 console's output on the synthetic loops of `tests/fixtures.py` (imported
history, Kiro credits, malformed usage lines, sessions whose folder is missing, a loop that has
never run; gate runs, failed, killed and passed, on 'basic' and 'full'). `tests/op_sessions.py` adds operator sessions in each state (`--sessions`). With
`--status FILE` a fake server is a 10km 0.2 one, whose status.get answers with a file of
`tests/golden_status/`: `basic.json`, a real `10km status --json` of the 'basic' fixture, and
`rich.json`, made by hand to fill every part of the report; `make parity` checks both against a
10km that has status.get.

Layout:

    mtv/config.py    settings: the JSON file, defaults and checks
    mtv/loops.py     one watched loop: its `10km mcp` client, restarted with backoff
    mtv/actions.py   the allowed actions as write-tool calls, and the action log
    mtv/client.py    MCP client for a loop's `10km mcp`
    mtv/server.py    HTTP server: page, JSON API per loop (routes as tool calls), auth
    mtv/cli.py       command line
    mtv/static/      the page and its bundled libraries
    scripts/         isolated (tests cut off from a live loop); check-release (releases,
                     README "Releases")

## Releases

mtv's version is `__version__` in `mtv/__init__.py`, `X.Y.Z` in [semantic
versioning](https://semver.org/). Its major and minor follow the 10km release whose MCP
interface it reads (mtv 0.4.x reads 10km 0.4's); the patch is mtv's own fixes and features.
Between releases it stays the last release's version, and `CHANGELOG.md` collects the changes
under `## [Unreleased]`. The page shows it in the sidebar and on the settings page;
`mtv --version` prints it.

To release `X.Y.Z`:

1. On a branch, set `__version__ = 'X.Y.Z'`, and in `CHANGELOG.md` rename `## [Unreleased]`
   to `## [X.Y.Z] - YYYY-MM-DD`, checking it lists what changed, and add an empty
   `## [Unreleased]` above it. Run `scripts/check-release vX.Y.Z`, then merge the branch into
   `main` once CI passes.
2. Tag that commit on `main` and push the tag:
   `git tag -a vX.Y.Z -m "mtv X.Y.Z" && git push origin vX.Y.Z`.
3. The image workflow (`.github/workflows/image.yml`) runs `scripts/check-release vX.Y.Z` and
   checks the tagged commit is on `main`: unless the tag is `vX.Y.Z`, `__version__` is
   `X.Y.Z`, `CHANGELOG.md` has `## [X.Y.Z]` and the commit is on `main`, it fails and
   publishes nothing. Then it runs the test workflow, builds the image, smoke-tests it
   (`mtv --version` must be `mtv X.Y.Z`; `tests/image_smoke.py`, mounted into the image, starts
   mtv's server on a fake 10km 0.2 loop and checks the page, its bundled files, the API and
   that the image holds no git directory or credentials) and pushes by digest, without tags,
   for linux/amd64 that tested build (from its cache) and linux/arm64, built from the same
   Dockerfile but not smoke-tested. It checks the pushed linux/amd64 image's layers (diff_ids)
   are the smoke-tested image's, failing (with nothing tagged) if not, and only then tags the
   digest `ghcr.io/<owner>/mtv:X.Y.Z`, `:sha-<commit>` and `:latest`. `:latest` is the
   release whose run tagged last (normally the tag pushed last), not the highest version:
   pushing a tag for a patch to an older release moves it there, and so does re-running an
   older tag's run; a manual run on a tag doesn't. Image names are lower-cased for the
   registry.

Builds of `main` (each push, a manual run) publish `:main` and `:sha-<commit>`, never
`:latest`; a manual run on another branch publishes nothing. Runs of one ref are one at a
time, so an older run of main can't push `:main` after a newer one; each tag has its own, so
no tag's run is dropped. The test workflow doesn't run on its own for pushes to main: pull
requests to main run it, and the image workflow's test job runs it for main and for tags.
Releases aren't rebuilt (unless by a manual run on the tag, which pushes `:X.Y.Z` again): a
release's image keeps the packages it was built with until the next release. Every checkout in the workflows is made with `persist-credentials: false`, so no
token is left in `.git/config`; the image copies only `mtv/` in any case. A tag that fails the
checks publishes nothing: delete it (`git push origin :vX.Y.Z`, `git tag -d vX.Y.Z`), fix
`main`, and tag again. `tests/test_release.py` (in `make test`) tests `check-release`, the
workflow's steps that can run locally, and the image smoke test on a copy of mtv laid out as
in the image. To check an image: `docker run --rm ghcr.io/<owner>/mtv:X.Y.Z --version`.

## Roadmap

- `10km doctor` and 0.1's `10km stop` from the page, once 10km has tools for them.
- Manual operator sessions (without an agent) under `allow_sessions`.

## License

mtv is MIT licensed: see LICENSE. It bundles, in `mtv/static/vendor/`, each with its licence:

- Apache ECharts (`echarts.min.js`), Apache-2.0: see `ECHARTS-LICENSE` and `ECHARTS-NOTICE`.
- xterm.js 6.0.0 and its fit add-on (`@xterm/addon-fit` 0.11.0), both MIT, for the terminal:
  see `XTERM-LICENSE`, `ADDON-FIT-LICENSE` and `XTERM-NOTICE` (versions and sha256).
