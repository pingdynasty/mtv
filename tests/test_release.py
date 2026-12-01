"""Releases and the image workflow (README, "Releases"): scripts/check-release,
scripts/newest-release and scripts/still-newest on temporary git repos, the steps of
.github/workflows/image.yml that run them, the image's smoke test (tests/image_smoke.py)
on a copy of mtv laid out as in the image, and the workflow's text where it can only be
read (tags, caches, credentials). Standard library and git only; no network, no docker."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)

from mtv import __version__  # noqa: E402

SCRIPTS = os.path.join(REPO, 'scripts')
CHECK = os.path.join(SCRIPTS, 'check-release')
WORKFLOWS = os.path.join(REPO, '.github', 'workflows')
WORKFLOW = os.path.join(WORKFLOWS, 'image.yml')


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def git_env(home):
    """git cut off from the host's and the user's config, with a fixed identity."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update({'HOME': home, 'XDG_CONFIG_HOME': home, 'GIT_CONFIG_NOSYSTEM': '1',
                'GIT_CONFIG_GLOBAL': os.devnull, 'LC_ALL': 'C', 'GIT_AUTHOR_NAME': 'Alice',
                'GIT_AUTHOR_EMAIL': 'alice@example.invalid', 'GIT_COMMITTER_NAME': 'Alice',
                'GIT_COMMITTER_EMAIL': 'alice@example.invalid'})
    return env


def workflow():
    return read(WORKFLOW)


def job(text, name):
    """A job's text in a workflow: from `  <name>:` to the next job or the end."""
    start = text.index(f'\n  {name}:\n')
    nxt = re.search(r'\n  [\w-]+:\n', text[start + 1:])
    return text[start:start + 1 + nxt.start()] if nxt else text[start:]


def step(text, name):
    """A step's `run: |` script, found by its name or id, dedented."""
    rest = text[text.index(name):]
    body = rest[rest.index('run: |') + len('run: |'):]
    lines = []
    for line in body.splitlines()[1:]:
        if line.strip().startswith('- ') or (line.strip() and not line.startswith(' ' * 10)):
            break
        lines.append(line[10:])
    return '\n'.join(lines)


class TestCheckRelease(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='mtv-release-')
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        os.makedirs(os.path.join(self.root, 'mtv'))

    def write(self, version_line, changelog):
        with open(os.path.join(self.root, 'mtv', '__init__.py'), 'w') as f:
            f.write(f'"""mtv."""\n\n{version_line}\n')
        with open(os.path.join(self.root, 'CHANGELOG.md'), 'w') as f:
            f.write(changelog)

    def check(self, tag):
        return subprocess.run([sys.executable, CHECK, tag, self.root], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)

    def test_tag_version_and_changelog_agree(self):
        for v, quote in (('0.2.0', "'"), ('10.0.12', '"')):
            self.write(f'__version__ = {quote}{v}{quote}', f'# Changelog\n\n## [{v}] - 2026-12-01\n\n- x\n')
            p = self.check(f'v{v}')
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn(f'v{v}', p.stdout)

    def test_refusals(self):
        cases = (
            ('v0.3.0', "__version__ = '0.2.0'", '## [0.3.0] - 2026-12-01\n', '__version__'),
            ('v0.2.0', "__version__ = '0.2.0'", '## [Unreleased] (0.2.0)\n', 'CHANGELOG.md'),
            ('v0.2.0', "__version__ = '0.2.0'", '## [0.2.01]\n', 'CHANGELOG.md'),
            ('0.2.0', "__version__ = '0.2.0'", '## [0.2.0]\n', 'vX.Y.Z'),
            ('v0.2.0-rc1', "__version__ = '0.2.0'", '## [0.2.0]\n', 'vX.Y.Z'),
            ('v0.02.0', "__version__ = '0.02.0'", '## [0.02.0]\n', 'leading zeros'),
            ('v0.2.0', "__version__ = '0.2.0\"", '## [0.2.0]\n', '__version__'),
            ('v0.2.0', 'VERSION = 1', '## [0.2.0]\n', '__version__'),
        )
        for tag, line, changelog, word in cases:
            with self.subTest(tag=tag, line=line, changelog=changelog):
                self.write(line, changelog)
                p = self.check(tag)
                self.assertEqual(p.returncode, 1, p.stdout)
                self.assertIn(word, p.stderr)

    def test_usage(self):
        p = subprocess.run([sys.executable, CHECK], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode, 2)

    def test_this_checkout_has_a_changelog_section_for_its_version(self):
        self.assertRegex(__version__, r'^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$')
        self.assertRegex(read(os.path.join(REPO, 'CHANGELOG.md')),
                         rf'(?m)^## \[(Unreleased\] \({re.escape(__version__)}\)|{re.escape(__version__)}\])')


class Repo:
    """A temporary git repo with mtv's scripts/, for the release scripts and workflow steps."""

    def __init__(self, case):
        self.path = tempfile.mkdtemp(prefix='mtv-wf-')
        case.addCleanup(shutil.rmtree, self.path, ignore_errors=True)
        self.temp = tempfile.mkdtemp(prefix='mtv-wf-tmp-')   # RUNNER_TEMP, and git's HOME
        case.addCleanup(shutil.rmtree, self.temp, ignore_errors=True)
        self.env = git_env(self.temp)
        self.n = 0
        self.git('init', '-q')
        self.git('symbolic-ref', 'HEAD', 'refs/heads/main')
        shutil.copytree(SCRIPTS, os.path.join(self.path, 'scripts'),
                        ignore=shutil.ignore_patterns('__pycache__'))

    def git(self, *args):
        return subprocess.run(['git', '-C', self.path, *args], check=True, env=self.env,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()

    def release(self, version, changelog=None, tag=True):
        """A commit with __version__ and CHANGELOG.md, tagged v<version>."""
        os.makedirs(os.path.join(self.path, 'mtv'), exist_ok=True)
        with open(os.path.join(self.path, 'mtv', '__init__.py'), 'w') as f:
            f.write(f"__version__ = '{version}'\n")
        with open(os.path.join(self.path, 'CHANGELOG.md'), 'w') as f:
            f.write(f'## [{changelog or version}] - 2026-12-01\n')
        self.n += 1
        date = f'@{1795000000 + 60 * self.n} +0000'
        self.git('add', '.')
        subprocess.run(['git', '-C', self.path, 'commit', '-q', '-m', version], check=True,
                       env=dict(self.env, GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date),
                       capture_output=True, stdin=subprocess.DEVNULL)
        if tag:
            self.git('tag', f'v{version}')
        return self.git('rev-parse', 'HEAD')

    def origin(self, case):
        """A bare `origin` remote."""
        origin = tempfile.mkdtemp(prefix='mtv-wf-origin-')
        case.addCleanup(shutil.rmtree, origin, ignore_errors=True)
        self.git('init', '-q', '--bare', origin)
        self.git('remote', 'add', 'origin', origin)
        return origin

    def newest(self):
        return subprocess.run([sys.executable, os.path.join(SCRIPTS, 'newest-release'), self.path], env=self.env,
                              capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL).stdout

    def run(self, script, **env):
        """A workflow step's script, as GitHub runs it (bash -e), in the repo."""
        out = os.path.join(self.temp, 'github-output')
        open(out, 'w').close()
        p = subprocess.run(['bash', '-e', '-c', script], cwd=self.path, capture_output=True, text=True,
                           env=dict(self.env, GITHUB_OUTPUT=out, RUNNER_TEMP=self.temp, **env),
                           stdin=subprocess.DEVNULL)
        return p, read(out)


class TestReleaseScripts(unittest.TestCase):
    def test_newest_release_skips_stray_tags(self):
        """The highest vX.Y.Z (semver order) on origin/main that passes check-release where
        it has it: not a pre-release, a leading zero, a tag off main, or one whose
        __version__ or CHANGELOG.md disagree."""
        r = Repo(self)
        self.assertEqual(r.newest(), '')            # no main ref, no tags
        for v in ('0.1.0', '0.2.0', '0.9.3', '0.10.0'):
            r.release(v)
        for stray in ('v1.0.0-rc1', 'v01.0.0', 'loop-tag'):
            r.git('tag', stray)
        r.release('0.11.0', changelog='0.10.0')     # its CHANGELOG has no 0.11.0 section
        r.git('tag', 'v0.12.0', 'v0.10.0')          # __version__ 0.10.0
        r.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        r.git('switch', '-q', '-c', 'side')
        r.release('0.20.0')                         # not on main
        r.git('switch', '-q', 'main')
        self.assertEqual(r.newest(), 'v0.10.0\n')
        os.remove(os.path.join(r.path, 'scripts', 'check-release'))   # a tag without the check (v0.1.0)
        r.git('rm', '-q', '--cached', 'scripts/check-release')
        r.release('0.13.0', changelog='none')
        r.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        shutil.copy(CHECK, os.path.join(r.path, 'scripts'))
        self.assertEqual(r.newest(), 'v0.13.0\n')   # no check-release in it: not checked

    def test_latest_is_the_newest_release(self):
        """The latest job: still-newest names the remote's newest release, whichever tag's run
        this is, and that release's X.Y.Z image is tagged latest; skipped, with a note, while
        that image isn't pushed yet."""
        r = Repo(self)
        r.origin(self)
        for v in ('0.1.0', '0.2.0', '0.9.3', '0.10.0'):
            r.release(v)
        r.git('push', '-q', 'origin', 'main:refs/heads/main', '--tags')
        latest = job(workflow(), 'latest')
        script = re.search(r'id: newest\n        run: ([^\n]*)\n', latest).group(1)
        self.assertEqual(script, 'scripts/still-newest')
        for name in ('v0.10.0', 'v0.9.3', 'v0.2.0'):                    # whichever tag's run
            with self.subTest(name=name):
                p, out = r.run(script, GITHUB_REF_NAME=name)
                self.assertEqual((p.returncode, out), (0, 'newest=v0.10.0\n'), p.stderr)
        tag = step(latest, '- name: Tag it latest')
        env = dict(TestWorkflow.stub_docker(self), IMAGE='ghcr.io/alice/mtv', NEWEST='v0.10.0')
        for ref in ('v0.10.0', 'v0.9.3'):
            with self.subTest(ref=ref):
                p = TestWorkflow.bash(self, tag, dict(env, GITHUB_REF_NAME=ref))
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(read(env['CALLS']).split('\n'),
                                 ['-t', 'ghcr.io/alice/mtv:latest', 'ghcr.io/alice/mtv:0.10.0', ''])
                os.remove(env['CALLS'])
        missing = dict(env, INSPECT_FAILS='ERROR: ghcr.io/alice/mtv:0.10.0: not found')
        p = TestWorkflow.bash(self, tag, dict(missing, GITHUB_REF_NAME='v0.9.3'))   # another's, not pushed yet
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("::notice::latest: ghcr.io/alice/mtv:0.10.0 isn't pushed yet", p.stdout)
        p = TestWorkflow.bash(self, tag, dict(missing, GITHUB_REF_NAME='v0.10.0'))  # this run's own: a failure
        self.assertEqual(p.returncode, 1)
        self.assertIn("can't inspect ghcr.io/alice/mtv:0.10.0", p.stderr)
        p = TestWorkflow.bash(self, tag, dict(env, GITHUB_REF_NAME='v0.9.3', INSPECT_FAILS='denied'))  # another error
        self.assertEqual(p.returncode, 1)
        self.assertIn('denied', p.stderr)
        self.assertFalse(os.path.exists(env['CALLS']))

    def test_image_name_in_lower_case(self):
        image = job(workflow(), 'image')
        script = re.search(r'- name: Image name in lower case\n(?:        #[^\n]*\n)*        shell: bash\n'
                           r'        run: ([^\n]*)\n', image).group(1)
        r = Repo(self)
        p, _ = r.run(script, IMAGE='ghcr.io/Alice/mtv', GITHUB_ENV=os.path.join(r.temp, 'env'))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(read(os.path.join(r.temp, 'env')), 'IMAGE=ghcr.io/alice/mtv\n')

    def test_still_newest_leaves_the_checkout_alone(self):
        """still-newest fetches the remote's tags and main into a copy of the git directory: a
        release tagged meanwhile is seen, and the checkout keeps its refs and config; the
        token never reaches a config file; a failed fetch means no latest, and no failure."""
        r = Repo(self)
        r.origin(self)
        tag = r.release('0.2.0')
        r.git('push', '-q', 'origin', 'main:refs/heads/main', 'v0.2.0')
        still = os.path.join(r.path, 'scripts', 'still-newest')
        p, out = r.run(still)
        self.assertEqual((out, p.returncode), ('newest=v0.2.0\n', 0), p.stderr)
        r.git('switch', '-q', '-c', 'later')        # v0.3.0, released by someone else
        r.release('0.3.0')
        r.git('push', '-q', 'origin', 'later:refs/heads/main', 'v0.3.0')
        r.git('tag', '-d', 'v0.3.0')
        r.git('switch', '-q', 'main')
        r.git('branch', '-D', 'later')
        r.git('update-ref', 'refs/remotes/origin/main', tag)
        before = (r.git('for-each-ref'), r.git('config', '--list', '--local'))
        p, out = r.run(still, GITHUB_TOKEN='t0ken')
        self.assertEqual((out, p.returncode), ('newest=v0.3.0\n', 0), p.stderr)
        self.assertEqual((r.git('for-each-ref'), r.git('config', '--list', '--local')), before)
        self.assertNotIn('t0ken', read(os.path.join(r.path, '.git', 'config')))
        r.git('remote', 'set-url', 'origin', os.path.join(r.path, 'no-such-remote'))
        p, out = r.run(still)
        self.assertEqual((out, p.returncode), ('newest=\n', 0), p.stderr)
        self.assertIn("::warning::still-newest: fetching the remote's tags and main failed", p.stdout)


class TestWorkflow(unittest.TestCase):
    def test_releases_are_checked_before_tests_and_publishing(self):
        text = workflow()
        self.assertIn('tags: ["v*"]', text)
        release = job(text, 'release')
        self.assertIn("if: github.ref_type == 'tag'", release)
        self.assertIn('run: python3 scripts/check-release "$GITHUB_REF_NAME"', release)
        self.assertIn('fetch-depth: 0', release)
        self.assertIn('git merge-base --is-ancestor "$GITHUB_SHA" origin/main', release)
        self.assertIn('\n  test:\n    needs: release\n    uses: ./.github/workflows/test.yml\n', text)
        self.assertIn('\n  workflow_call:', read(os.path.join(WORKFLOWS, 'test.yml')))
        self.assertIn('\n  image:\n    needs: test\n', job(text, 'image'))
        # only main and release tags publish; runs of one ref are serialised, each tag its own
        self.assertIn("if: github.ref == 'refs/heads/main' || github.ref_type == 'tag'", job(text, 'image'))
        self.assertIn("concurrency:\n  group: image-${{ github.ref }}\n  cancel-in-progress: false\n", text)
        tests = read(os.path.join(WORKFLOWS, 'test.yml'))
        self.assertNotIn('\n  push:', tests)                       # main's tests: image.yml's test job
        self.assertIn('\n  pull_request:\n    branches: [main]\n', tests)

    def test_tags(self):
        """X.Y.Z and sha-* for a release, main and sha-* for main, added once the pushed image is
        checked; latest only in the last job, in one group for every run, for the newest release."""
        image = job(workflow(), 'image')
        self.assertIn('images: ${{ env.IMAGE }}', image)
        self.assertIn('IMAGE: ghcr.io/${{ github.repository_owner }}/mtv', workflow())
        self.assertIn('latest=false', image)
        self.assertIn('type=raw,value=main,enable={{is_default_branch}}', image)
        self.assertIn('type=semver,pattern={{version}}', image)
        self.assertIn('type=sha', image)
        self.assertNotIn('value=latest', image)
        latest = job(workflow(), 'latest')
        self.assertIn("needs: image\n    if: github.ref_type == 'tag'\n", latest)
        self.assertIn('concurrency:\n      group: image-latest\n      cancel-in-progress: false\n', latest)
        self.assertEqual(latest.count("if: steps.newest.outputs.newest != ''"), 3)
        for name in ('image', 'latest'):                              # registry names in lower case
            self.assertIn('''run: echo "IMAGE=$(printf '%s' "$IMAGE" | tr '[:upper:]' '[:lower:]')" >> "$GITHUB_ENV"''',
                          job(workflow(), name))

    def test_the_tested_build_is_pushed_by_digest_then_tagged(self):
        """The smoke test runs on a build whose cache the push reuses (no new pull, no
        no-cache); the push is by digest, with no tags; the layer check, then the tags."""
        image = job(workflow(), 'image')
        smoke, push = image.split('- name: Build and push by digest')
        self.assertIn('load: true', smoke)
        self.assertIn('cache-to: type=gha,mode=max', smoke)
        self.assertIn("no-cache: ${{ github.event_name == 'schedule' }}", smoke)
        self.assertNotIn('push=true', smoke)
        self.assertNotIn('push: true', smoke)
        self.assertIn('cache-from: type=gha', push)
        self.assertNotIn('no-cache', push)
        self.assertNotIn('pull: true', push)
        self.assertIn('outputs: type=image,name=${{ env.IMAGE }},push-by-digest=true,name-canonical=true,push=true', push)
        self.assertNotIn('tags: ${{', push)
        self.assertLess(push.index('The pushed amd64 image is the tested one'), push.index('Tag the pushed image'))
        self.assertLess(smoke.index('- name: Smoke test'), smoke.index('docker/login-action'))

    def test_the_smoke_test(self):
        script = step(job(workflow(), 'image'), '- name: Smoke test')
        # -B, and .dockerignore: no bytecode from the host's import in the pushed build's context
        self.assertIn("want=$(PYTHONPATH=. python3 -B -c 'import mtv; print(mtv.__version__)')", script)
        self.assertIn('**/__pycache__', read(os.path.join(REPO, '.dockerignore')).split())
        self.assertIn('got=$(docker run --rm mtv:smoke --version)', script)
        self.assertIn('[ "$got" = "mtv $want" ]', script)
        self.assertIn('-v "$PWD/tests:/opt/mtv-tests:ro" --entrypoint python3 mtv:smoke', script)
        self.assertIn('/opt/mtv-tests/image_smoke.py --version "$want" --home /opt/mtv', script)
        self.assertIn('COPY mtv /opt/mtv/mtv', read(os.path.join(REPO, 'Dockerfile')))   # what --home holds

    def stub_docker(self):
        """A stand-in `docker` on PATH: `image inspect` prints $TESTED, `buildx imagetools inspect`
        $PUSHED_LAYERS for linux/amd64, `buildx imagetools create` appends its argv to $CALLS."""
        tmp = tempfile.mkdtemp(prefix='mtv-wf-docker-')
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with open(os.path.join(tmp, 'docker'), 'w') as f:
            f.write('#!/bin/sh\ncase "$1 $2 $3" in\n'
                    '  "image inspect "*) echo "$TESTED";;\n'
                    '  "buildx imagetools inspect") [ -z "$INSPECT_FAILS" ] || { echo "$INSPECT_FAILS" >&2; exit 1; };'
                    ' case "$*" in *\'"linux/amd64"\'*) echo "$PUSHED_LAYERS";; *) echo inspected;; esac;;\n'
                    '  "buildx imagetools create") shift 3; printf "%s\\n" "$@" >> "$CALLS";;\n'
                    '  *) exit 2;;\nesac\n')
        os.chmod(os.path.join(tmp, 'docker'), 0o755)
        return dict(os.environ, PATH=tmp + os.pathsep + os.environ.get('PATH', ''), CALLS=os.path.join(tmp, 'calls'),
                    PUSHED='ghcr.io/alice/mtv@sha256:' + 'c' * 64)

    def bash(self, script, env):
        """A step's script as GitHub runs a step with `shell: bash`: bash -eo pipefail (its
        default, without `shell`, is bash -e)."""
        return subprocess.run(['bash', '-eo', 'pipefail', '-c', script], capture_output=True, text=True, env=env,
                              stdin=subprocess.DEVNULL)

    def test_the_pushed_image_is_checked_against_the_tested_one(self):
        """The pushed linux/amd64 image's diff_ids must be mtv:smoke's."""
        after = job(workflow(), 'image').split('- name: Build and push by digest')[1]
        self.assertIn('PUSHED: ${{ env.IMAGE }}@${{ steps.push.outputs.digest }}', after)
        script = step(after, '- name: The pushed amd64 image is the tested one')
        for name in ('The pushed amd64 image is the tested one', 'Tag the pushed image'):
            rest = after[after.index(name):]
            self.assertIn('\n        shell: bash', rest[:rest.index('run: |')])
        env = self.stub_docker()
        a, b = '"sha256:' + 'a' * 64 + '"', '"sha256:' + 'b' * 64 + '"'
        run = lambda tested, pushed: self.bash(script, dict(env, TESTED=tested, PUSHED_LAYERS=pushed))
        self.assertEqual(run(f'[{a},{b}]', f'[{a},{b}]').returncode, 0)
        p = run(f'[{a},{b}]', f'[{a}]')
        self.assertEqual(p.returncode, 1)
        self.assertIn('other layers than the smoke-tested mtv:smoke', p.stderr)
        p = run('', 'null')                                            # nothing to compare: a failure, said
        self.assertEqual(p.returncode, 1)
        self.assertIn('other layers than the smoke-tested mtv:smoke', p.stderr)

    def test_the_tags_are_added_to_the_pushed_digest(self):
        script = step(job(workflow(), 'image'), '- name: Tag the pushed image')
        env = self.stub_docker()
        tags = 'ghcr.io/alice/mtv:0.2.0\nghcr.io/alice/mtv:sha-1234567\n'
        p = self.bash(script, dict(env, TAGS=tags))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(read(env['CALLS']).split('\n'), ['-t', 'ghcr.io/alice/mtv:0.2.0', '-t',
                                                           'ghcr.io/alice/mtv:sha-1234567', env['PUSHED'], ''])
        p = self.bash(script, dict(env, TAGS=''))
        self.assertEqual(p.returncode, 1)
        self.assertIn('no tags', p.stderr)

    def test_no_token_in_the_checkouts(self):
        """Every checkout in every workflow is without persisted credentials (actions/checkout
        would write the job's token into .git/config); still-newest's one authenticated fetch
        gets the token through git's GIT_CONFIG_* environment, not argv or a config file."""
        for name in sorted(os.listdir(WORKFLOWS)):
            with self.subTest(workflow=name):
                text = read(os.path.join(WORKFLOWS, name))
                self.assertEqual(text.count('uses: actions/checkout@'), text.count('persist-credentials: false'))
        script = read(os.path.join(SCRIPTS, 'still-newest'))
        self.assertIn('GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.https://github.com/.extraheader', script)
        code = [line for line in script.splitlines() if not line.lstrip().startswith('#')]
        self.assertFalse([line for line in code if 'git config' in line or ' -c ' in line])


class TestImageSmoke(unittest.TestCase):
    """tests/image_smoke.py, on a copy of mtv laid out as the Dockerfile lays it out."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='mtv-image-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, 'opt', 'mtv')
        shutil.copytree(os.path.join(REPO, 'mtv'), os.path.join(self.home, 'mtv'),
                        ignore=shutil.ignore_patterns('__pycache__'))

    def smoke(self, version=__version__):
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'MTV_TOKEN')}
        env.update(PYTHONPATH=self.home, PYTHONDONTWRITEBYTECODE='1')
        return subprocess.run([sys.executable, os.path.join(HERE, 'image_smoke.py'), '--version', version,
                               '--home', self.home], capture_output=True, text=True, env=env,
                              stdin=subprocess.DEVNULL, timeout=120)

    def test_passes(self):
        p = self.smoke()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn('image smoke: ok', p.stdout)
        self.assertIn("/api/loops: mtv and the loop's 10km", p.stdout)

    def test_wrong_version(self):
        p = self.smoke('9.9.9')
        self.assertEqual(p.returncode, 1)
        self.assertIn('FAIL mtv 9.9.9', p.stdout)

    def test_credentials_and_git(self):
        os.makedirs(os.path.join(self.home, '.git'))
        with open(os.path.join(self.home, 'mtv', 'leak.txt'), 'w') as f:
            f.write('AUTHORIZATION: basic ghs_' + 'A' * 36 + '\n')
        p = self.smoke()
        self.assertEqual(p.returncode, 1)
        self.assertIn('.git', p.stderr)
        self.assertIn('leak.txt', p.stderr)


if __name__ == '__main__':
    unittest.main()
