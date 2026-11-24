"""The README keeps up with the code: every setting config.py accepts is in its Settings
table, and its relative links resolve."""
import inspect
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)

from mtv import config  # noqa: E402


def readme():
    with open(os.path.join(REPO, 'README.md'), encoding='utf-8') as f:
        return f.read()


def section(text, title):
    m = re.search(r'^## ' + re.escape(title) + r'\n(.*?)(?=^## |\Z)', text, re.M | re.S)
    return m.group(1) if m else ''


def table_keys(text):
    """The first cell of each table row, backquoted: `allow_actions`, `loops[].root`, ..."""
    return set(re.findall(r'^\| `([^`]+)` \|', text, re.M))


def loop_keys():
    """The keys config.load reads from a loop's entry (`e.get('name')`, `e['root']`)."""
    src = inspect.getsource(config.load)
    return set(re.findall(r"\be(?:\.get\(|\[)'(\w+)'", src))


def anchor(heading):
    """GitHub's anchor for a heading."""
    return re.sub(r'[^\w\- ]', '', heading.strip().lower()).replace(' ', '-')


class SettingsTable(unittest.TestCase):
    def test_every_top_level_setting(self):
        keys = table_keys(section(readme(), 'Settings'))
        missing = sorted(set(config.DEFAULTS) - keys)
        self.assertEqual(missing, [], f"README's Settings table lacks {missing}")

    def test_every_loop_setting(self):
        found = loop_keys()
        self.assertTrue({'root', 'name', 'exec'} <= found, found)   # the scan still finds them
        keys = table_keys(section(readme(), 'Settings'))
        missing = sorted(k for k in found if f'loops[].{k}' not in keys)
        self.assertEqual(missing, [], f"README's Settings table lacks {missing}")

    def test_no_setting_that_config_rejects(self):
        keys = table_keys(section(readme(), 'Settings'))
        top = {k for k in keys if '[' not in k}
        self.assertEqual(sorted(top - set(config.DEFAULTS)), [])
        per_loop = {k.split('.', 1)[1] for k in keys if k.startswith('loops[].')}
        self.assertEqual(sorted(per_loop - loop_keys()), [])


class Links(unittest.TestCase):
    def test_relative_links_resolve(self):
        text = readme()
        anchors = {anchor(h) for h in re.findall(r'^#+ (.+)$', text, re.M)}
        for target in re.findall(r'\]\(([^)\s]+)\)', text):
            if re.match(r'[a-z]+:', target):
                continue
            path, _, frag = target.partition('#')
            with self.subTest(target=target):
                if path:
                    self.assertTrue(os.path.exists(os.path.join(REPO, path)), target)
                else:
                    self.assertIn(frag, anchors)


if __name__ == '__main__':
    unittest.main()
