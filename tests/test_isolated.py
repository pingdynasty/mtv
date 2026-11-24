"""Tests for scripts/isolated: runs a command cut off from any live 10km loop.

    python3 -m unittest tests.test_isolated
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, '..', 'scripts', 'isolated')

UNSET = ('LOOP_ROOT', 'MSM_DB', 'USAGE_LOG', 'MSM_LOG', 'LOOP_SESSION')
PASSED = ('PYTHON39_BIN', 'MCP_SDK_PYTHON', 'MCP_WHEELS')

# Prints the environment, working directory and TMPDIR state as JSON.
DUMP = ('import json, os; t = os.environ.get("TMPDIR"); '
        'print(json.dumps({"env": dict(os.environ), "cwd": os.getcwd(), '
        '"tmp_is_dir": bool(t) and os.path.isdir(t), '
        '"tmp_entries": os.listdir(t) if t and os.path.isdir(t) else None}))')


def executable(path, body='#!/bin/sh\nexit 0\n'):
    with open(path, 'w') as f:
        f.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class TestIsolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='mtv-isolated-')
        self.outer_tmp = os.path.join(self.tmp, 'outer-tmp')
        os.mkdir(self.outer_tmp)
        # A fake loop: values that must not leak, a central bin and a dir with msm/10km.
        self.central_bin = os.path.join(self.tmp, 'loops', 'alpha', 'central', 'x', 'bin')
        self.msm_dir = os.path.join(self.tmp, 'msm-bin')
        self.tenkm_dir = os.path.join(self.tmp, 'tenkm-bin')
        self.plain_dir = os.path.join(self.tmp, 'plain-bin')
        for d in (self.central_bin, self.msm_dir, self.tenkm_dir, self.plain_dir):
            os.makedirs(d)
        executable(os.path.join(self.central_bin, 'tool'))
        executable(os.path.join(self.msm_dir, 'msm'))
        executable(os.path.join(self.tenkm_dir, '10km'))
        executable(os.path.join(self.plain_dir, 'tool'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, path_dirs=(), **extra):
        env = {k: v for k, v in os.environ.items() if k not in UNSET + PASSED}
        env['PATH'] = os.pathsep.join(list(path_dirs) + [os.environ.get('PATH', '/usr/bin:/bin')])
        env['TMPDIR'] = self.outer_tmp
        env.update({k: '/loops/alpha/' + k.lower() for k in UNSET})
        env.update(extra)
        return env

    def run_script(self, args, env, cwd=None):
        return subprocess.run([SCRIPT] + list(args), env=env, cwd=cwd or self.tmp,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=60)

    def dump(self, env, cwd=None):
        r = self.run_script([sys.executable, '-c', DUMP], env, cwd)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_executable_posix_sh(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        with open(SCRIPT) as f:
            self.assertEqual(f.readline().strip(), '#!/bin/sh')

    def test_variables_unset_and_passed_through(self):
        out = self.dump(self.env(PYTHON39_BIN='/opt/py39/bin', MCP_SDK_PYTHON='/opt/sdk/python',
                                 MCP_WHEELS='/opt/wheels', MTV_KEEP='kept'))['env']
        for k in UNSET:
            self.assertNotIn(k, out)
        self.assertEqual(out['PYTHON39_BIN'], '/opt/py39/bin')
        self.assertEqual(out['MCP_SDK_PYTHON'], '/opt/sdk/python')
        self.assertEqual(out['MCP_WHEELS'], '/opt/wheels')
        self.assertEqual(out['MTV_KEEP'], 'kept')

    def test_tmpdir_fresh_and_removed(self):
        first = self.dump(self.env())
        second = self.dump(self.env())
        for out in (first, second):
            tmp = out['env']['TMPDIR']
            self.assertTrue(out['tmp_is_dir'])
            self.assertEqual(out['tmp_entries'], [])
            self.assertNotEqual(os.path.realpath(tmp), os.path.realpath(self.outer_tmp))
            self.assertFalse(os.path.exists(tmp), 'TMPDIR not removed afterwards')
        self.assertNotEqual(first['env']['TMPDIR'], second['env']['TMPDIR'])
        self.assertEqual(os.listdir(self.outer_tmp), [])

    def test_tmpdir_removed_on_failure(self):
        r = self.run_script(['sh', '-c', 'touch "$TMPDIR/f"; echo "$TMPDIR"; exit 3'], self.env())
        self.assertEqual(r.returncode, 3)
        self.assertFalse(os.path.exists(r.stdout.strip()))

    def test_path_stripped(self):
        dirs = [self.central_bin, self.central_bin + '/', self.msm_dir, self.plain_dir,
                self.tenkm_dir]
        path = self.dump(self.env(dirs))['env']['PATH'].split(os.pathsep)
        for d in (self.central_bin, self.central_bin + '/', self.msm_dir, self.tenkm_dir):
            self.assertNotIn(d, path)
        self.assertEqual(path[0], self.plain_dir)
        # The rest of PATH is kept, in order.
        rest = [d for d in os.environ.get('PATH', '/usr/bin:/bin').split(os.pathsep)
                if d not in path]
        for d in rest:
            self.assertTrue(os.path.exists(os.path.join(d or '.', 'msm'))
                            or os.path.exists(os.path.join(d or '.', '10km'))
                            or '/central/' in d, d)

    def test_msm_and_10km_not_found(self):
        r = self.run_script(['sh', '-c', 'command -v msm; command -v 10km; command -v tool'],
                            self.env([self.central_bin, self.msm_dir, self.tenkm_dir]))
        self.assertEqual(r.stdout.strip(), '', r.stdout)

    def test_exit_code_propagated(self):
        for code in (0, 1, 3, 42):
            r = self.run_script(['sh', '-c', 'exit %d' % code], self.env())
            self.assertEqual(r.returncode, code)
        r = self.run_script(['mtv-no-such-command'], self.env())
        self.assertEqual(r.returncode, 127)

    def test_args_and_cwd_unchanged(self):
        sub = os.path.join(self.tmp, 'work dir')
        os.mkdir(sub)
        r = self.run_script(['sh', '-c', 'pwd; printf "%s|" "$@"', 'sh', 'a b', '', '*'],
                            self.env(), cwd=sub)
        self.assertEqual(r.returncode, 0, r.stderr)
        cwd, args = r.stdout.split('\n', 1)
        self.assertEqual(os.path.realpath(cwd), os.path.realpath(sub))
        self.assertEqual(args, 'a b||*|')

    def test_no_command(self):
        r = self.run_script([], self.env())
        self.assertEqual(r.returncode, 2)
        self.assertIn('usage', r.stderr)

    def test_refuses_when_loop_root_or_msm_db_still_visible(self):
        # A shim on PATH that re-injects the variables (as a wrapper around `env`
        # might): the script's check sees them through the same PATH the command
        # gets, and refuses without running the command.
        shim = os.path.join(self.tmp, 'shim-bin')
        os.mkdir(shim)
        marker = os.path.join(self.tmp, 'ran')
        executable(os.path.join(shim, 'env'),
                   '#!/bin/sh\necho LOOP_ROOT=/loops/alpha\necho MSM_DB=/loops/alpha/msm.db\n')
        r = self.run_script(['sh', '-c', 'touch "%s"' % marker], self.env([shim]))
        self.assertEqual(r.returncode, 2)
        self.assertIn('refusing', r.stderr)
        self.assertIn('LOOP_ROOT', r.stderr)
        self.assertIn('MSM_DB', r.stderr)
        self.assertFalse(os.path.exists(marker), 'command ran despite the refusal')
        self.assertEqual(os.listdir(self.outer_tmp), [])

    def test_refuses_on_msm_db_alone(self):
        shim = os.path.join(self.tmp, 'shim-bin')
        os.mkdir(shim)
        executable(os.path.join(shim, 'env'), '#!/bin/sh\necho MSM_DB=/loops/alpha/msm.db\n')
        r = self.run_script(['true'], self.env([shim]))
        self.assertEqual(r.returncode, 2)
        self.assertIn('MSM_DB', r.stderr)
        self.assertNotIn('LOOP_ROOT', r.stderr)


if __name__ == '__main__':
    unittest.main()
