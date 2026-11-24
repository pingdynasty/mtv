"""Golden files (DEL3): regenerating them from mtv 0.1's data.py gives the committed files, byte for byte.

Skipped once mtv/data.py is gone (PH4): the files are then fixed, and only the parity gate uses them.
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, 'golden')
sys.path.insert(0, GOLDEN)

import generate                                                     # noqa: E402

HAVE_DATA = os.path.exists(os.path.join(os.path.dirname(HERE), 'mtv', 'data.py'))


def tree(d):
    out = {}
    for base, _, files in os.walk(d):
        for f in files:
            if f.endswith('.json'):
                p = os.path.join(base, f)
                with open(p, 'rb') as fh:
                    out[os.path.relpath(p, d)] = fh.read()
    return out


class TestGolden(unittest.TestCase):
    @unittest.skipUnless(HAVE_DATA, 'mtv/data.py removed: golden files are fixed')
    def test_regenerate_matches_committed(self):
        tmp = tempfile.mkdtemp(prefix='mtv-golden-test-')
        try:
            written = generate.generate(tmp)
            new, old = tree(tmp), tree(GOLDEN)
            self.assertEqual(sorted(new), sorted(old), 'golden file set differs: rerun tests/golden/generate.py')
            self.assertEqual(sorted(new), [w.replace('/', os.sep) for w in written])
            for k in new:
                self.assertEqual(new[k], old[k], f'{k} differs from the committed golden file')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_every_fixture_and_tool_covered(self):
        old = tree(GOLDEN)
        for kind in generate.FIXTURES:
            for stem in ('loop.live', 'loop.schema', 'cycles.list', 'issues.list', 'audits.list',
                         'sessions.timeline', 'repos.status', 'cycles.get-999', 'tasks.get-missing',
                         'issues.get-missing', 'audits.get-999', 'sessions.get-missing', 'sessions.log-missing'):
                self.assertIn(os.path.join(kind, stem + '.json'), old)
            for by in generate.BUCKETS:
                self.assertIn(os.path.join(kind, f'metrics.buckets-{by}.json'), old)
            for d in generate.DOCS:
                self.assertIn(os.path.join(kind, f'docs.get-{d}.json'), old)

    def test_full_fixture_has_repos_and_docs(self):
        # Without central/ repos and docs every golden repos.status is [] and docs.get is "",
        # and parity would prove nothing for those tools.
        import json
        old = tree(GOLDEN)
        repos = json.loads(old[os.path.join('full', 'repos.status.json')])
        self.assertEqual([r['name'] for r in repos], ['loop', 'proj'])
        proj = repos[1]
        self.assertEqual((proj['branch'], proj['ahead'], proj['behind'], proj['dirty']), ('feature/parser', 2, 1, 2))
        for d in generate.DOCS:
            self.assertTrue(json.loads(old[os.path.join('full', f'docs.get-{d}.json')]), d)

    def test_normalise(self):
        root = '/tmp/x/basic'
        v = generate.normalise('sessions.timeline', {
            'to': 5.0, 'start': 5.0, 'from': 0,
            'rows': [{'active': True, 'e': 5.0, 'alive': False}, {'active': False, 'e': 3.0, 'alive': None}],
            'wd': root + '/s'}, root)
        self.assertEqual(v, {'to': '<now>', 'start': '<now>', 'from': 0,
                             'rows': [{'active': True, 'e': '<now>', 'alive': '<bool>'},
                                      {'active': False, 'e': 3.0, 'alive': None}],
                             'wd': '<ROOT>/s'})
        self.assertEqual(generate.normalise('sessions.timeline', {'to': 5.0, 'start': 1.0, 'rows': []}, root)['start'],
                         1.0)
        self.assertEqual(generate.normalise('loop.live', {'alive': True, 'to': 5.0}, root),
                         {'alive': '<bool>', 'to': 5.0})


if __name__ == '__main__':
    unittest.main()
