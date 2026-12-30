#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run the same sync script with local Git remotes and fixture GitHub responses."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / '.github/sync-upstream'
PINS = 'tools/woa/package.py'


def git(repo, *args):
    return subprocess.check_output(['git', *args], cwd=repo, text=True, stderr=subprocess.PIPE).strip()


def commit(repo, file, text):
    path = repo / file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + '\n')
    git(repo, 'add', file)
    git(repo, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.org', 'commit', '-qm', file)
    return git(repo, 'rev-parse', 'HEAD')


class Sync(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = self.root = Path(work.name)
        source = self.source = root / 'source'
        self.origin = root / 'origin'
        self.repo = root / 'checkout'
        git(root, 'init', '-b', 'main', str(source))
        commit(source, 'VERSION', '1.0.0')
        git(root, 'clone', '--bare', str(source), str(self.origin))
        git(root, 'clone', str(self.origin), str(self.repo))
        git(self.repo, 'config', f'url.{source}.insteadOf', 'https://github.com/yzddmr6/onepluspad-2pro-macos.git')
        commit(self.repo, PINS, "UPSTREAM_VERSION = '1.0.0'\nUPSTREAM = '" + '0' * 64 + "'")
        git(self.repo, 'push', 'origin', 'main')
        self.stable = commit(source, 'VERSION', '1.1.0')
        git(source, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.org', 'tag', '-am', 'stable', 'v1.1.0')
        commit(source, 'unreleased', 'development only')
        self.release = dict(draft=False, prerelease=False, tag_name='v1.1.0',
                            assets=[dict(name='installer.img', digest='sha256:' + 'a' * 64, state='uploaded')])
        (root / 'pulls').write_text('[]')
        gh = root / 'gh'
        gh.write_text('''#!/bin/sh
case "$*" in
  "api --paginate "*) cat "$RUNNER_TEMP/pulls" ;;
  "api repos/yzddmr6/onepluspad-2pro-macos/releases/latest") cat "$RUNNER_TEMP/release" ;;
  "pr create "*) echo "$*" >> "$RUNNER_TEMP/created"; echo 'PR 1' ;;
  *) exit 2 ;;
esac
''')
        gh.chmod(0o755)

    def sync(self, success=True):
        (self.root / 'release').write_text(json.dumps(self.release))
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ['PATH'], RUNNER_TEMP=str(self.root),
                   GITHUB_REPOSITORY='owner/fork', GITHUB_STEP_SUMMARY=str(self.root / 'summary'),
                   GIT_ALLOW_PROTOCOL='file')
        result = subprocess.run(['bash', str(SCRIPT)], cwd=self.repo, env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout

    def test_merge_only_stable_and_repeat(self):
        old = git(self.origin, 'rev-parse', 'main')
        git(self.repo, 'tag', 'v1.1.0')
        self.sync()
        head = git(self.origin, 'rev-parse', 'main')
        self.assertEqual(git(self.origin, 'rev-parse', 'main^1'), old)
        self.assertEqual(git(self.origin, 'rev-parse', 'main^2'), self.stable)
        self.assertEqual(git(self.origin, 'rev-parse', 'upstream'), self.stable)
        self.assertEqual(git(self.repo, 'rev-parse', 'v1.1.0'), old)
        self.assertEqual(git(self.origin, 'show', 'main:' + PINS), "UPSTREAM_VERSION = '1.1.0'\nUPSTREAM = '" + 'a' * 64 + "'")
        self.assertIn('already merged', self.sync())
        self.assertEqual(git(self.origin, 'rev-parse', 'main'), head)

    def test_mirror_already_current_and_conflict_stays_pending(self):
        git(self.source, 'push', str(self.origin), self.stable + ':refs/heads/upstream')
        old = commit(self.repo, 'VERSION', '1.0.3')
        git(self.repo, 'push', 'origin', 'main')
        self.assertIn('PR 1', self.sync())
        branch = 'sync/upstream-v1.1.0'
        self.assertEqual(git(self.origin, 'rev-parse', branch), self.stable)
        self.assertIn('--base main --head ' + branch, (self.root / 'created').read_text())
        self.assertIn('\nVERSION\n', (self.root / 'conflicts.md').read_text())
        self.assertIn('a' * 64, (self.root / 'conflicts.md').read_text())
        head = dict(repo=dict(full_name='owner/fork'), ref=branch)
        (self.root / 'pulls').write_text(json.dumps([dict(head=head, html_url='PR 1')]))
        self.release['tag_name'] = 'v1.2.0'
        self.assertIn('Waiting for PR 1', self.sync())
        self.assertEqual(len((self.root / 'created').read_text().splitlines()), 1)
        self.assertEqual(git(self.origin, 'rev-parse', 'main'), old)
        self.assertEqual(git(self.origin, 'rev-parse', 'upstream'), self.stable)

    def test_no_pr_on_release_or_fetch_errors(self):
        for change in [dict(prerelease=True), dict(draft=True), dict(tag_name='v2.0.0'), dict(assets=[])]:
            with self.subTest(change=change):
                original = self.release
                self.release = dict(original, **change)
                self.sync(success=False)
                self.release = original
        self.assertFalse((self.root / 'created').exists())
        self.assertEqual(git(self.origin, 'branch', '--list').strip(), '* main')


if __name__ == '__main__':
    unittest.main()
