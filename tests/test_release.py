"""Releases and the image workflow (README, "Releases"): scripts/check-release, the steps
of .github/workflows/image.yml that can run here, the image's smoke test (tests/image_smoke.py)
on a copy of mtv laid out as in the image, and the workflow's text where it can only be
read (tags, caches, credentials). Standard library only; no network, no docker."""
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
        """X.Y.Z, sha-* and latest for a pushed release tag, main and sha-* for main, all added
        once the pushed image is checked; no weekly rebuild, no other job."""
        text = workflow()
        self.assertNotIn('schedule:', text)
        self.assertNotIn('\n  latest:\n', text)
        self.assertNotIn('git fetch', text)     # a tag checkout's tag is lightweight: fetch --tags refuses it
        image = job(text, 'image')
        self.assertIn('images: ${{ env.IMAGE }}', image)
        self.assertIn('IMAGE: ghcr.io/${{ github.repository_owner }}/mtv', text)
        self.assertIn('latest=false', image)                          # no latest of metadata-action's own
        self.assertIn('type=raw,value=main,enable={{is_default_branch}}', image)
        self.assertIn('type=semver,pattern={{version}}', image)
        self.assertIn('type=sha', image)
        self.assertIn("type=raw,value=latest,enable=${{ github.event_name == 'push' && github.ref_type == 'tag' }}",
                      image)
        self.assertIn('''run: echo "IMAGE=$(printf '%s' "$IMAGE" | tr '[:upper:]' '[:lower:]')" >> "$GITHUB_ENV"''',
                      image)                                          # registry names in lower case

    def test_image_name_in_lower_case(self):
        image = job(workflow(), 'image')
        script = re.search(r'- name: Image name in lower case\n(?:        #[^\n]*\n)*        shell: bash\n'
                           r'        run: ([^\n]*)\n', image).group(1)
        tmp = tempfile.mkdtemp(prefix='mtv-wf-')
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        out = os.path.join(tmp, 'env')
        p = self.bash(script, dict(os.environ, IMAGE='ghcr.io/Alice/mtv', GITHUB_ENV=out))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(read(out), 'IMAGE=ghcr.io/alice/mtv\n')

    def test_the_tested_build_is_pushed_by_digest_then_tagged(self):
        """The smoke test runs on a build whose cache the push reuses (no new pull, no
        no-cache); the push is by digest, with no tags; the layer check, then the tags."""
        image = job(workflow(), 'image')
        smoke, push = image.split('- name: Build and push by digest')
        self.assertIn('load: true', smoke)
        self.assertIn('cache-to: type=gha,mode=max', smoke)
        self.assertNotIn('no-cache', smoke)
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
        would write the job's token into .git/config)."""
        for name in sorted(os.listdir(WORKFLOWS)):
            with self.subTest(workflow=name):
                text = read(os.path.join(WORKFLOWS, name))
                self.assertEqual(text.count('uses: actions/checkout@'), text.count('persist-credentials: false'))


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
