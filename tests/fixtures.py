"""Synthetic loops for tests. No real project data.

make_loop(root, kind) builds a loop root with .10km/loop.db (WAL mode),
usage.jsonl and dispatch.json. Kinds cover what real loops showed:
  'basic'    a few cycles, an open escalation, Claude usage, and gate runs (GATE_RUNS, as 'full': failed
             ones with and without their logs, a killed one, one that passed)
  'mixed'    imported history cycles, Kiro credits, a broken harness field,
             an active session whose folder doesn't exist here
  'fresh'    created but never run: one loop row, no cycles
  'full'     'basic', plus central/: the loop repo with GOALS/PLAN/LEARNINGS and a project
             repo with commits, a branch tracking another, and uncommitted changes

The loops are brought to 10km's schema by to_v3, to_v4 and to_v5 (schema=3 stops at 10km 0.3's,
schema=4 at 0.4's).

Git repos are deterministic (fixed names, emails, dates and messages; no host or global git
config while building), so their commit hashes, and the golden files, are the same everywhere.
"""
import json
import os
import sqlite3
import subprocess

SCHEMA = """
CREATE TABLE loop (id INTEGER PRIMARY KEY CHECK (id = 1), current_cycle INTEGER NOT NULL, last_audit INTEGER NOT NULL,
  empty_cycles INTEGER NOT NULL, phase TEXT NOT NULL CHECK (phase IN ('plan','execute','curate')), stopped INTEGER NOT NULL,
  reason TEXT, updated_at TEXT NOT NULL);
CREATE TABLE sessions (name TEXT PRIMARY KEY, role TEXT NOT NULL, cycle INTEGER, status TEXT NOT NULL, handle TEXT,
  working_directory TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE cycles (id INTEGER PRIMARY KEY, status TEXT NOT NULL, planner_session TEXT, planned_at TEXT NOT NULL,
  headline TEXT, report TEXT, curator_session TEXT, curated_at TEXT);
CREATE TABLE tasks (id TEXT PRIMARY KEY, seq INTEGER NOT NULL, cycle INTEGER NOT NULL, shortname TEXT NOT NULL,
  instructions TEXT NOT NULL, branch TEXT NOT NULL, session TEXT, report TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL,
  started_at TEXT, done_at TEXT, curated_at TEXT);
CREATE TABLE issues (id TEXT PRIMARY KEY, type TEXT NOT NULL, title TEXT NOT NULL, description TEXT, assigner_session TEXT,
  assigner_role TEXT NOT NULL, assignee_role TEXT, severity TEXT NOT NULL DEFAULT 'low', urgent_if TEXT, status TEXT NOT NULL,
  branch TEXT, created_at TEXT NOT NULL, answered_at TEXT, resolved_at TEXT, resolution TEXT);
CREATE TABLE audits (id INTEGER PRIMARY KEY, period TEXT NOT NULL, summary TEXT NOT NULL, created_at TEXT NOT NULL);
PRAGMA user_version = 2;
"""


def _write_usage(dot, rows):
    with open(os.path.join(dot, 'usage.jsonl'), 'w') as f:
        for r in rows:
            f.write(json.dumps(r) + '\n')
        f.write('{"truncated line without newline"')   # partial last line must be ignored


GIT_NAME, GIT_EMAIL = 'Fixture Author', 'fixture@example.invalid'

DOCS = {
    'GOALS': '# Goals\n\n- **G1** (parser): rewrite the parser.\n- **G2** (docs): document it \u2014 fully.\n',
    'PLAN': '# Plan\n\n## PH1: parser\n\n- DEL1 (new parser): cycles 1-2.\n\n## PH2: docs\n\n- DEL2 (manual).\n',
    'LEARNINGS': '# Learnings\n\n1. Run the gate before reporting.\n',
}


def _git(repo, *args, when=None):
    """Run git in repo, cut off from the host's config, with fixed identity and dates."""
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': repo, 'XDG_CONFIG_HOME': repo,
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'LC_ALL': 'C', 'TZ': 'UTC',
           'GIT_AUTHOR_NAME': GIT_NAME, 'GIT_AUTHOR_EMAIL': GIT_EMAIL,
           'GIT_COMMITTER_NAME': GIT_NAME, 'GIT_COMMITTER_EMAIL': GIT_EMAIL}
    if when:
        env['GIT_AUTHOR_DATE'] = env['GIT_COMMITTER_DATE'] = when
    subprocess.run(['git', '-C', repo, *args], env=env, check=True, capture_output=True)


def _commit(repo, files, message, when):
    for name, text in files.items():
        with open(os.path.join(repo, name), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
    _git(repo, 'add', '--', *files)
    _git(repo, 'commit', '-q', '--no-verify', '-m', message, when=when)


def _init_repo(repo):
    os.makedirs(repo, exist_ok=True)
    _git(repo, 'init', '-q')
    _git(repo, 'symbolic-ref', 'HEAD', 'refs/heads/main')
    # Local settings that what mtv reads depends on, so a reader's global config can't change it.
    _git(repo, 'config', 'core.abbrev', '7')
    _git(repo, 'config', 'status.showUntrackedFiles', 'normal')


def _make_central(root):
    """central/loop (clean, no upstream), central/proj (dirty, ahead 2 / behind 1), and
    central/notes (a plain folder, not a repo: skipped)."""
    central = os.path.join(root, 'central')
    loop = os.path.join(central, 'loop')
    _init_repo(loop)
    _commit(loop, {'GOALS.md': DOCS['GOALS']}, 'Goals for the loop', '2026-11-18T08:00:00+00:00')
    _commit(loop, {'PLAN.md': DOCS['PLAN'], 'LEARNINGS.md': DOCS['LEARNINGS']}, 'Plan and learnings',
            '2026-11-18T08:30:00+00:00')
    proj = os.path.join(central, 'proj')
    _init_repo(proj)
    _commit(proj, {'README.md': '# proj\n'}, 'Initial commit', '2026-11-18T09:00:00+00:00')
    _git(proj, 'branch', 'feature/parser')
    _commit(proj, {'CHANGES.md': '- main fix\n'}, 'Fix on main', '2026-11-19T09:00:00+00:00')
    _git(proj, 'checkout', '-q', 'feature/parser')
    _git(proj, 'branch', '-q', '--set-upstream-to=main')
    _commit(proj, {'parser.py': 'def parse(s):\n    return s\n'}, 'Add the parser', '2026-11-19T10:00:00+00:00')
    _commit(proj, {'parser.py': 'def parse(s):\n    return s.split()\n'}, 'Parser: split on spaces',
            '2026-11-20T10:00:00+00:00')
    with open(os.path.join(proj, 'README.md'), 'a', encoding='utf-8') as f:
        f.write('Work in progress.\n')           # modified, uncommitted
    with open(os.path.join(proj, 'scratch.txt'), 'w', encoding='utf-8') as f:
        f.write('untracked\n')                    # untracked
    os.makedirs(os.path.join(central, 'notes'), exist_ok=True)
    with open(os.path.join(central, 'notes', 'todo.md'), 'w', encoding='utf-8') as f:
        f.write('not a repo\n')


def to_v3(con):
    """The loop database as 10km creates it now (schema 3, 10km R96): the sessions table with
    started_at and ended_at (null while active) for mtv 0.1's created_at and updated_at, and
    kind, closed, cost_usd, credits and agent_log. The loops are otherwise as 0.1's golden files
    were made from."""
    con.executescript("""
CREATE TABLE sessions_v3 (name TEXT PRIMARY KEY, role TEXT NOT NULL, cycle INTEGER, status TEXT NOT NULL,
  handle TEXT, working_directory TEXT, kind TEXT, started_at TEXT NOT NULL, ended_at TEXT,
  closed INTEGER NOT NULL DEFAULT 0, cost_usd REAL, credits REAL, agent_log TEXT);
INSERT INTO sessions_v3 (name, role, cycle, status, handle, working_directory, started_at, ended_at)
  SELECT name, role, cycle, status, handle, working_directory, created_at,
         CASE WHEN status = 'active' THEN NULL ELSE updated_at END FROM sessions;
DROP TABLE sessions;
ALTER TABLE sessions_v3 RENAME TO sessions;
PRAGMA user_version = 3;
""")
    con.commit()


# R409: an issue's id is its number (schema 4). to_v4 numbers the fixtures' issues by
# created_at, as `10km init` migrates a loop; mtv 0.1's golden files have these ids.
MTV01_ISSUE_IDS = {1: 'b2-0000', 2: 'e1-0000', 3: 'b1-0000', 4: 'e2-0000'}


def to_v4(con):
    """The loop database as 10km creates it after 0.3 (schema 4, as 10km's tests/mtvfixtures.py):
    issues numbered 1, 2, ... by created_at (ties by rowid) where they had text ids, and the
    loop's last_issue, without empty_cycles."""
    con.executescript("""
CREATE TABLE issues_v4 (id INTEGER PRIMARY KEY, type TEXT NOT NULL, title TEXT NOT NULL, description TEXT,
  assigner_session TEXT, assigner_role TEXT NOT NULL, assignee_role TEXT, severity TEXT NOT NULL DEFAULT 'low',
  urgent_if TEXT, status TEXT NOT NULL, branch TEXT, created_at TEXT NOT NULL, answered_at TEXT,
  resolved_at TEXT, resolution TEXT);
INSERT INTO issues_v4 SELECT (SELECT count(*) FROM issues o WHERE o.created_at < i.created_at
                              OR (o.created_at = i.created_at AND o.rowid <= i.rowid)),
  type, title, description, assigner_session, assigner_role, assignee_role, severity, urgent_if, status,
  branch, created_at, answered_at, resolved_at, resolution FROM issues i;
DROP TABLE issues;
ALTER TABLE issues_v4 RENAME TO issues;
CREATE TABLE loop_v4 (id INTEGER PRIMARY KEY CHECK (id = 1), current_cycle INTEGER NOT NULL,
  last_audit INTEGER NOT NULL, last_issue INTEGER NOT NULL DEFAULT 0,
  phase TEXT NOT NULL, stopped INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL);
INSERT INTO loop_v4 SELECT id, current_cycle, last_audit, (SELECT count(*) FROM issues), phase,
  stopped, reason, updated_at FROM loop;
DROP TABLE loop;
ALTER TABLE loop_v4 RENAME TO loop;
PRAGMA user_version = 4;
""")
    con.commit()


# The schedules to_v5 adds besides the `auditor` row every loop has (10km's msm init), per fixture:
# (name, times, timezone, prompt, timeout, enabled, due_at), created when the loop was last updated.
SCHEDULES = {
    'basic': [('backup', '["30 2 * * *", "@cycles 5"]', 'Europe/Oslo', 'prompts/backup.md', 600, 0, None)],
}
SCHEDULES['full'] = SCHEDULES['basic']


def to_v5(con, kind=None):
    """The loop database as 10km creates it after 0.4 (schema 5, R414; as 10km's
    tests/mtvfixtures.py to_v5): the loop without last_audit, the schedules table with msm init's
    `auditor` row (and the fixture's SCHEDULES), and no audits table."""
    con.executescript("""
CREATE TABLE loop_v5 (id INTEGER PRIMARY KEY CHECK (id = 1), current_cycle INTEGER NOT NULL,
  last_issue INTEGER NOT NULL DEFAULT 0, phase TEXT NOT NULL, stopped INTEGER NOT NULL, reason TEXT,
  updated_at TEXT NOT NULL);
INSERT INTO loop_v5 SELECT id, current_cycle, last_issue, phase, stopped, reason, updated_at FROM loop;
DROP TABLE loop;
ALTER TABLE loop_v5 RENAME TO loop;
CREATE TABLE schedules (name TEXT PRIMARY KEY, times TEXT NOT NULL, timezone TEXT, prompt TEXT NOT NULL,
  timeout INTEGER, enabled INTEGER NOT NULL DEFAULT 1, due_at TEXT, last_session TEXT,
  created_at TEXT NOT NULL);
INSERT INTO schedules (name, times, prompt, due_at, created_at) SELECT 'auditor', '["0 7 * * *"]',
  'prompts/auditor.md', '2026-11-24T07:00:00Z', updated_at FROM loop;
DROP TABLE audits;
PRAGMA user_version = 5;
""")
    for row in SCHEDULES.get(kind, ()):
        con.execute('INSERT INTO schedules (name, times, timezone, prompt, timeout, enabled, due_at, created_at) '
                    'SELECT ?, ?, ?, ?, ?, ?, ?, updated_at FROM loop', row)
    con.commit()


# Gate runs as 10km's gate.py records them in <state dir>/evidence/gates.jsonl (R362), oldest first:
# (session, repo, command, rc, started_at, ended_at, secs, log name, log bytes or None for a missing log).
# cycle3-worker1-cccc is in loop.db (cycle 3); cycle2-worker2-cccc is known from usage only (no cycle).
GATE_RUNS = (
    ('cycle2-worker2-cccc', 'proj', 'make test', 1, '2026-11-19T09:40:00Z', '2026-11-19T09:41:30Z', 90.0,
     'cycle2-worker2-cccc-proj-1.log', b'collected 16 items\n1 failed, 15 passed in 0.52s\n'),
    ('cycle3-worker1-cccc', 'proj', 'make lint', 0, '2026-11-20T09:20:00Z', '2026-11-20T09:20:05Z', 5.0,
     'cycle3-worker1-cccc-proj-1.log', b'ok\n'),
    ('cycle3-worker1-cccc', 'proj', 'make test', 2, '2026-11-20T09:30:00Z', '2026-11-20T09:31:12Z', 72.0,
     'cycle3-worker1-cccc-proj-2.log',
     b"\x1b[31mFAILED\x1b[0m tests/test_parser.py::test_split - <b>AssertionError</b>: 'a b' != ['a', 'b']\r\n"
     b'2 failed, 14 passed in 0.31s\n'),
    ('cycle3-worker1-cccc', 'loop', 'make docs', 137, '2026-11-20T09:40:00Z', None, None,
     'cycle3-worker1-cccc-loop-1.log', None),
)


def _write_gates(dot):
    evidence = os.path.join(dot, 'evidence')
    os.makedirs(evidence, exist_ok=True)
    with open(os.path.join(evidence, 'gates.jsonl'), 'w') as f:
        for session, repo, command, rc, start, end, secs, log, text in GATE_RUNS:
            if text is not None:
                with open(os.path.join(evidence, log), 'wb') as g:
                    g.write(text)
            f.write(json.dumps({'session': session, 'repo': repo, 'command': command, 'rc': rc, 'killed': rc >= 128,
                                'started_at': start, 'ended_at': end, 'secs': secs, 'log': log}) + '\n')


def make_loop(root, kind='basic', schema=5):
    """schema 3 or 4: the loop as 10km 0.3.x or 0.4 has it, before to_v4 or to_v5."""
    dot = os.path.join(root, '.10km')
    os.makedirs(dot, exist_ok=True)
    con = sqlite3.connect(os.path.join(dot, 'loop.db'))
    con.execute('PRAGMA journal_mode=WAL')
    con.executescript(SCHEMA)
    x = con.execute
    usage = []
    if kind == 'fresh':
        x("insert into loop values (1, 0, 0, 0, 'plan', 1, null, '2026-11-01T10:00:00Z')")
    elif kind in ('basic', 'full'):
        x("insert into loop values (1, 3, 1, 0, 'execute', 0, null, '2026-11-20T12:00:00Z')")
        for c, day in ((1, 18), (2, 19), (3, 20)):
            st = 'open' if c == 3 else 'closed'
            x("insert into cycles values (?, ?, ?, ?, ?, ?, ?, ?)",
              (c, st, f'cycle{c}-planner-aaaa', f'2026-11-{day}T09:00:00Z', f'PH{c}: cycle {c} work',
               None if st == 'open' else f'# Cycle {c} curated\n\n- **t{c}a** accepted', None if st == 'open' else f'cycle{c}-curator-bbbb',
               None if st == 'open' else f'2026-11-{day}T11:00:00Z'))
            for s in (1, 2):
                status = 'active' if c == 3 and s == 1 else ('rejected' if (c, s) == (2, 2) else 'accepted')
                x("insert into tasks values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                  (f'{c}-{s}-0000-0000', s, c, f't{c}{"ab"[s - 1]}', f'Do **thing** {c}.{s}\n\n- step one\n- step two', f'cycle{c}-worker{s}',
                   f'cycle{c}-worker{s}-cccc', None if status == 'active' else 'Done; gate passed.', status,
                   f'2026-11-{day}T09:05:00Z', f'2026-11-{day}T09:10:00Z', None if status == 'active' else f'2026-11-{day}T10:00:00Z',
                   None if status == 'active' or c == 3 else f'2026-11-{day}T11:00:00Z'))
                usage.append({'cycle': c, 'role': 'worker', 'session': f'cycle{c}-worker{s}-cccc', 'harness': 'claude',
                              'recorded_at': f'2026-11-{day}T10:00:00Z', 'duration_ms': 3_000_000, 'num_turns': 40,
                              'total_cost_usd': 2.5 * s})
            usage.append({'cycle': c, 'role': 'planner', 'session': f'cycle{c}-planner-aaaa', 'harness': 'claude',
                          'recorded_at': f'2026-11-{day}T09:04:00Z', 'duration_ms': 200_000, 'total_cost_usd': 0.5})
        x("insert into sessions values ('cycle3-worker1-cccc', 'worker', 3, 'active', 'process:999999:x', ?, "
          "'2026-11-20T09:10:00Z', '2026-11-20T09:10:00Z')", (os.path.join(root, 'cycle3-worker1-cccc'),))
        os.makedirs(os.path.join(root, 'cycle3-worker1-cccc'), exist_ok=True)
        with open(os.path.join(root, 'cycle3-worker1-cccc', 'agent.log'), 'w') as f:
            f.write('[warning] plain text line\n')
            f.write(json.dumps({'type': 'assistant', 'message': {'content': [
                {'type': 'text', 'text': 'Reading the task.'},
                {'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'make check'}}]}}) + '\n')
            f.write(json.dumps({'type': 'result', 'result': 'Done.', 'total_cost_usd': 1.25, 'num_turns': 9}) + '\n')
        x("insert into issues values ('e1-0000', 'escalation', 'ESC1: Pick a license', 'Which license?', 'cycle2-curator-bbbb', "
          "'curator', 'operator', 'blocking', null, 'open', null, '2026-11-19T12:00:00Z', null, null, null)")
        x("insert into issues values ('e2-0000', 'escalation', 'Do the parser rewrite next', 'Planner, please.', null, "
          "'operator', 'planner', 'high', null, 'open', null, '2026-11-19T14:00:00Z', null, null, null)")
        x("insert into issues values ('b1-0000', 'backlog', 'Tidy the settings page', 'Labels are misaligned.', null, "
          "'operator', 'planner', 'low', null, 'open', null, '2026-11-19T13:00:00Z', null, null, null)")
        x("insert into issues values ('b2-0000', 'backlog', 'Old item', null, null, 'worker', 'planner', 'high', null, "
          "'resolved', null, '2026-11-18T13:00:00Z', null, '2026-11-19T08:00:00Z', 'Done in cycle 2.')")
        with open(os.path.join(dot, 'dispatch.json'), 'w') as f:
            json.dump({'started_at': '2026-11-20T12:00:00Z', 'finished_at': '2026-11-20T12:00:01Z', 'result': 'ok'}, f)
    elif kind == 'mixed':
        x("insert into loop values (1, 12, 0, 0, 'execute', 0, null, '2026-11-21T12:00:00Z')")
        for c in range(1, 11):        # imported history: no sessions, no usage, no timings
            x("insert into cycles values (?, 'closed', null, ?, ?, null, null, ?)",
              (c, f'2026-10-{10 + c}T10:00:00Z', f'Imported from project history: w{c}', f'2026-10-{10 + c}T10:00:00Z'))
            x("insert into tasks values (?, 1, ?, ?, 'imported', 'main', null, 'ok', 'accepted', ?, null, null, null)",
              (f'imp-{c}', c, f'w{c}', f'2026-10-{10 + c}T10:00:00Z'))
        for c in (11, 12):
            x("insert into cycles values (?, ?, ?, ?, ?, null, null, null)",
              (c, 'open' if c == 12 else 'closed', f'cycle{c}-planner-k', f'2026-11-2{c - 10}T08:00:00Z', f'DEL{c}: real work'))
            x("insert into tasks values (?, 1, ?, 'real', 'x', 'b', ?, null, ?, ?, ?, ?, null)",
              (f'r-{c}', c, f'cycle{c}-worker1-k', 'active' if c == 12 else 'done', f'2026-11-2{c - 10}T08:05:00Z',
               f'2026-11-2{c - 10}T08:06:00Z', None if c == 12 else f'2026-11-2{c - 10}T09:00:00Z'))
        usage += [
            {'cycle': 11, 'role': 'worker', 'session': 'cycle11-worker1-k', 'harness': 'kiro-cli', 'credits': 35.5,
             'duration_ms': 1_800_000, 'recorded_at': '2026-11-21T09:00:00Z'},
            {'cycle': 11, 'role': 'curator', 'session': 'cycle11-curator-k', 'harness': 'SOME_VAR=12345',
             'total_cost_usd': 0.58, 'duration_ms': 43_000, 'recorded_at': '2026-11-21T09:30:00Z'},
            {'cycle': 11, 'role': 'planner', 'session': 'cycle11-planner-k', 'harness': 'claude', 'total_cost_usd': 1.0,
             'recorded_at': '2026-11-21T08:04:00Z'},                         # no duration
            {'cycle': None, 'role': 'auditor', 'session': 'auditor1-x', 'harness': 'claude', 'total_cost_usd': 0.3,
             'recorded_at': '2026-11-21T07:00:00Z'},                          # no cycle
            {'cycle': 12, 'role': 'worker', 'session': 'cycle12-worker1-k', 'harness': 'kiro-cli',
             'recorded_at': '2026-11-22T08:30:00Z'},                          # neither dollars nor credits
        ]
        x("insert into sessions values ('cycle12-worker1-k', 'worker', 12, 'active', 'process:1:x', "
          "'/nonexistent/elsewhere/cycle12-worker1-k', '2026-11-22T08:06:00Z', '2026-11-22T08:06:00Z')")
    con.commit()
    to_v3(con)
    if schema >= 4:
        to_v4(con)
    if schema >= 5:
        to_v5(con, kind)
    con.close()
    _write_usage(dot, usage)
    if kind in ('basic', 'full'):
        _write_gates(dot)
    if kind == 'full':
        _make_central(root)
    return root
