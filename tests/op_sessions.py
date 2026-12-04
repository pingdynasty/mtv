"""Operator sessions in each state of the session page (spec §4), for
tests/fake_loop_server.py's --sessions file: used by tests/test_mtv.py and the browser
smoke test.

    write(path)        # the fixture, as the fake server reads it
    STATES             # session name -> the state mtv shows for it
"""
import base64
import json

ROOT = '/loops/alpha'


def _row(name, status='active', alive=True, created='2024-03-01T10:00:00Z', ended=None):
    return {'name': name, 'role': 'operator', 'cycle': None, 'status': status,
            'handle': 'process:4242:Fri Mar  1 10:00:00 2024' if alive is not None else None,
            'working_directory': f'{ROOT}/{name}', 'started_at': created,
            'ended_at': None if status == 'active' else ended or created,
            'cost_usd': None, 'credits': None,
            'alive': alive}     # the agent's process; sessions.get gives it for active sessions only


def _repo(name, repo, ahead=0, behind=0, files=(), diff=(), curated='main', old=False):
    """A repo of sessions.worktrees; `old`: as 10km 0.2.x sends it, the curated branch and its
    commit as main_branch and main_commit (curated_branch and curated_commit since)."""
    commits = [{'sha': f'{repo[0]}{i:039d}', 'subject': f'{repo}: change {i}', 'time': 1709287200 + i}
               for i in range(ahead, 0, -1)]
    rows = [{'path': p, 'insertions': a, 'deletions': d} for p, a, d in diff]
    return {'repo': repo, 'path': f'{ROOT}/{name}/{repo}', 'branch': name, 'head': f'{repo[0]}{"1" * 39}',
            'main_branch' if old else 'curated_branch': curated,
            'main_commit' if old else 'curated_commit': f'{repo[0]}{"0" * 39}', 'commits': commits, 'ahead': ahead,
            'commits_truncated': False, 'behind': behind, 'files': list(files), 'files_total': len(files),
            'files_truncated': False,
            'diffstat': {'files': len(rows), 'insertions': sum(r['insertions'] for r in rows),
                         'deletions': sum(r['deletions'] for r in rows), 'truncated': False, 'rows': rows}}


def _worktrees(name, *repos):
    return {'name': name, 'working_directory': f'{ROOT}/{name}', 'repos': list(repos)}


def _log(*texts):
    return {'exists': True, 'truncated': False, 'events': [{'k': 'text', 't': t} for t in texts]}


RUN, EXIT, DONE, ESC, MERGED, GONE, NOAGENT = (
    'operator-alice-run1', 'operator-alice-exit', 'operator-alice-done', 'operator-alice-esc1',
    'operator-alice-mrgd', 'operator-alice-gone', 'operator-alice-hand')

FAIL, CANC = 'operator-alice-fail', 'operator-alice-cncl'        # one-shot: exited 3; cancelled (R355)
TERM, TERMX = 'operator-alice-term', 'operator-alice-tdie'      # interactive: running, exited 1
TERMD = 'operator-alice-tfin'                                   # interactive: the agent marked it done, exited 0
TERMR = 'operator-alice-tdon'                                   # interactive: marked done, its agent still running
ESC_ISSUE = 9                                                    # an escalation naming ESC (ids: integers, R409)
BACKLOG_ISSUE = 10                                               # a backlog item naming ESC and RUN
QUESTION_ISSUE = 11                                              # an issue of another type, to the operator
TERM_LOG = b'fake agent\r\n$ \x1b[1mhello\x1b[0m'                # terminal.log of TERM

STATES = {RUN: 'running', EXIT: 'exited', DONE: 'done', ESC: 'done', MERGED: 'merged', GONE: 'closed',
          NOAGENT: 'active', TERM: 'running', TERMX: 'exited', TERMD: 'done', TERMR: 'done', FAIL: 'exited', CANC: 'cancelled'}
EXIT_CODES = {EXIT: 0, FAIL: 3, TERMX: 1, TERMD: 0}                # M110; the others' are null (closed ones too)
CANC_BRANCHES = [{'repo': 'loop', 'branch': CANC, 'sha': 'c' * 40, 'subject': 'PLAN.md: draft phase 3',
                  'time': 1709290000},
                 {'repo': 'project', 'branch': CANC, 'sha': 'd' * 40, 'subject': 'src/app.py: try a fix',
                  'time': 1709290100}]


def _terminal(log, code=None):
    return {'log': base64.b64encode(log).decode('ascii'), 'code': code, 'size': [120, 36]}


def state():
    s = {
        RUN: {'kind': 'one_shot', 'row': _row(RUN),
              'worktrees': _worktrees(RUN, _repo(RUN, 'loop', ahead=2, behind=1, files=[' M PLAN.md', '?? notes.txt'],
                                                 diff=[('GOALS.md', 3, 1)], curated='trunk'),
                                      _repo(RUN, 'project')),
              'log': _log('Reading the brief', 'Committing GOALS.md')},
        EXIT: {'kind': 'one_shot', 'row': _row(EXIT, alive=False), 'exit_code': 0,
               'worktrees': _worktrees(EXIT, _repo(EXIT, 'loop', ahead=1, diff=[('PLAN.md', 5, 0)],  # 10km 0.2.x
                                                   curated='release', old=True),
                                       _repo(EXIT, 'project', files=[' M src/app.py'], curated='release', old=True)),
               'log': _log('Done: committed PLAN.md')},
        DONE: {'kind': 'one_shot', 'row': _row(DONE, status='done'),
               'worktrees': _worktrees(DONE, _repo(DONE, 'loop', ahead=1, diff=[('PLAN.md', 2, 2)])),
               'log': _log('Marked the session done')},
        ESC: {'kind': 'one_shot', 'row': _row(ESC, status='done'),
              'worktrees': _worktrees(ESC, _repo(ESC, 'loop', ahead=1, behind=3, diff=[('config.env', 1, 1)])),
              'log': _log('Marked the session done')},
        MERGED: {'kind': 'one_shot', 'removed': True, 'row': _row(MERGED, status='done'),
                 'commits': [{'repo': 'loop', 'sha': 'a' * 40, 'subject': 'PLAN.md: phase 2', 'time': 1709290800}],
                 'usage': [{'session': MERGED, 'role': 'operator', 'cycle': None, 't': 1709290000,
                            'recorded_at': '2024-03-01T11:00:00Z', 'total_cost_usd': 0.5, 'credits': None,
                            'duration_ms': 60000, 'num_turns': 4, 'harness': 'claude'}],
                 'log': {'exists': False, 'events': []}},
        GONE: {'kind': 'one_shot', 'removed': True, 'row': _row(GONE, status='done'),     # closed, merged nothing
               'usage': [{'session': GONE, 'role': 'operator', 'cycle': None, 't': 1709290000,
                          'recorded_at': '2024-03-01T11:00:00Z', 'total_cost_usd': 0.1, 'credits': None,
                          'duration_ms': 1000, 'num_turns': 1, 'harness': 'claude'}],
               'log': {'exists': False, 'events': []}},
        FAIL: {'kind': 'one_shot', 'row': _row(FAIL, alive=False), 'exit_code': 3,
               'worktrees': _worktrees(FAIL, _repo(FAIL, 'loop', ahead=1, diff=[('GOALS.md', 1, 1)])),
               'log': _log('Error: the gate failed')},
        CANC: {'kind': 'one_shot', 'removed': True, 'row': _row(CANC, status='cancelled', ended='2024-03-01T11:30:00Z'),
               # a commit on main naming it (merged before, say): still cancelled, never merged
               'commits': [{'repo': 'loop', 'sha': 'e' * 40, 'subject': 'GOALS.md: G4', 'time': 1709280000}],
               'cancelled': {'cancelled_at': '2024-03-01T11:30:00Z', 'user': 'alice', 'branches': CANC_BRANCHES},
               'log': {'exists': False, 'events': []}},
        NOAGENT: {'kind': None, 'row': _row(NOAGENT, alive=None),
                  'worktrees': _worktrees(NOAGENT, _repo(NOAGENT, 'loop')),
                  'log': {'exists': False, 'events': []}},
        TERM: {'kind': 'interactive', 'row': _row(TERM),
               'worktrees': _worktrees(TERM, _repo(TERM, 'loop', ahead=1, diff=[('PLAN.md', 1, 0)])),
               'terminal': _terminal(TERM_LOG)},
        TERMX: {'kind': 'interactive', 'row': _row(TERMX),        # the host recorded the exit; alive lags
                'worktrees': _worktrees(TERMX, _repo(TERMX, 'loop')),
                'terminal': _terminal(b'fake agent\r\n$ exit\r\n', code=1)},
        TERMD: {'kind': 'interactive', 'row': _row(TERMD, status='done', alive=False),
                'worktrees': _worktrees(TERMD, _repo(TERMD, 'loop', ahead=1, diff=[('PLAN.md', 1, 0)])),
                'terminal': _terminal(b'fake agent\r\n$ 10km session done\r\n', code=0)},
        TERMR: {'kind': 'interactive', 'row': _row(TERMR, status='done'),     # alive: still at its prompt
                'worktrees': _worktrees(TERMR, _repo(TERMR, 'loop', ahead=1, diff=[('PLAN.md', 1, 0)])),
                'terminal': _terminal(b'fake agent\r\n$ msm session done\r\nDone: PLAN.md updated.\r\n$ ')},
    }
    issues = [{'id': ESC_ISSUE, 'type': 'escalation', 'title': f'Merge conflict in {ESC}',
               'description': f'Session {ESC} conflicts with main in config.env.', 'assigner_session': 'c-cur',
               'assigner_role': 'curator', 'assignee_role': 'operator', 'severity': 'high', 'status': 'open',
               'created_at': '2024-03-01T12:00:00Z', 'answered_at': None, 'resolved_at': None},
              {'id': BACKLOG_ISSUE, 'type': 'backlog', 'title': f'Follow up on {ESC}',
               'description': f'Tidy what {ESC} and {RUN} left in config.env.', 'assigner_session': None,
               'assigner_role': 'operator', 'assignee_role': 'planner', 'severity': 'low', 'status': 'open',
               'created_at': '2024-03-01T12:05:00Z', 'answered_at': None, 'resolved_at': None},
              {'id': QUESTION_ISSUE, 'type': 'question', 'title': 'Which licence for the docs?',
               'description': 'The code is MIT; the docs have none yet.', 'assigner_session': 'c-plan',
               'assigner_role': 'planner', 'assignee_role': 'operator', 'severity': 'low', 'status': 'open',
               'created_at': '2024-03-01T12:10:00Z', 'answered_at': None, 'resolved_at': None}]
    history = [                                # closed sessions of earlier cycles (sessions.search only)
        dict(_row('cycle1-worker1-aaaa', status='done', alive=None, created='2024-02-01T10:00:00Z',
                  ended='2024-02-01T10:20:00Z'), role='worker', cycle=1, closed=True, cost_usd=0.5),
        dict(_row('cycle1-worker2-bbbb', status='expired', alive=None, created='2024-02-01T10:05:00Z',
                  ended='2024-02-01T11:05:00Z'), role='worker', cycle=1, closed=True, credits=12),
        dict(_row('cycle1-planner-cccc', status='done', alive=None, created='2024-02-01T09:00:00Z',
                  ended='2024-02-01T09:10:00Z'), role='planner', cycle=1, closed=True, cost_usd=0.25)]
    for e in s.values():                       # R360: the kind is on the record too
        e['row']['kind'] = e['kind']
    history_usage = [{'session': 'cycle1-worker1-aaaa', 'role': 'worker', 'duration_ms': 600000, 'num_turns': 12,
                      'input_tokens': 900, 'output_tokens': 4500},
                     {'session': 'cycle1-worker1-aaaa', 'role': 'worker', 'duration_ms': 60000, 'num_turns': 2}]
    return {'sessions': s, 'issues': issues, 'history': history, 'history_usage': history_usage}


def write(path):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(state(), f, indent=1)
    return path
