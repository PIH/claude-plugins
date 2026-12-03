import json
import os
import shutil
import subprocess
import tempfile
import unittest

import redact

HERE = os.path.dirname(os.path.abspath(__file__))


class RedactTest(unittest.TestCase):
    def test_settings_keeps_keys_drops_values(self):
        out = redact.redact_settings({
            'mcpServers': {'jira': {'command': 'x', 'env': {'JIRA_TOKEN': 'abc'}, 'headers': {'Auth': 'b'}}},
            'env': {'FOO': 'bar'}, 'model': 'opus'})
        self.assertEqual(out['mcpServers']['jira'], {'command': 'x', 'env': {'JIRA_TOKEN': 'REDACTED'},
                                                    'headers': {'Auth': 'REDACTED'}})
        self.assertEqual(out['env'], {'FOO': 'REDACTED'})
        self.assertEqual(out['model'], 'opus')

    def test_mcp_only_includes_project_servers_and_nothing_else(self):
        out = redact.mcp_only({'oauthAccount': {'email': 'x'}, 'mcpServers': {'a': {'url': 'u'}},
                               'projects': {'/p': {'mcpServers': {'b': {'env': {'K': 'v'}}}}, '/q': {}}})
        self.assertEqual(out, {'mcpServers': {'a': {'url': 'u'}},
                               'projectMcpServers': {'/p': {'b': {'env': {'K': 'REDACTED'}}}}})


@unittest.skipUnless(shutil.which('git') and shutil.which('rsync'), 'needs git and rsync')
class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, 'home')
        c = os.path.join(self.home, '.claude')
        os.makedirs(os.path.join(c, 'skills', 's1'))
        os.makedirs(os.path.join(c, 'projects', '-home-x', 'memory'))
        open(os.path.join(c, 'skills', 's1', 'SKILL.md'), 'w').write('skill')
        open(os.path.join(c, 'projects', '-home-x', 'memory', 'MEMORY.md'), 'w').write('mem')
        open(os.path.join(c, 'projects', '-home-x', 'session.jsonl'), 'w').write('transcript')
        json.dump({'model': 'opus'}, open(os.path.join(c, 'settings.json'), 'w'))
        json.dump({'mcpServers': {'a': {'env': {'K': 'v'}}}}, open(os.path.join(self.home, '.claude.json'), 'w'))
        os.makedirs(os.path.join(self.home, '.config', 'tool'))
        open(os.path.join(self.home, '.config', 'tool', 'state'), 'w').write('s')
        self.repo = os.path.join(self.tmp, 'repo')
        os.makedirs(self.repo)
        for f in ('sync.sh', 'redact.py'):
            shutil.copy(os.path.join(HERE, f), self.repo)
        open(os.path.join(self.repo, 'backup-paths.txt'), 'w').write('# extras\n.config/tool\n.missing\n')
        self.git('init', '-q')
        self.git('config', 'user.email', 't@example.com')
        self.git('config', 'user.name', 't')

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def run_sync(self):
        env = dict(os.environ, HOME=self.home, NO_PUSH='1')
        env.pop('CLAUDE_CONFIG_DIR', None)
        return subprocess.run(['bash', os.path.join(self.repo, 'sync.sh')], env=env, capture_output=True, text=True)

    def test_backs_up_the_right_things(self):
        r = self.run_sync()
        self.assertEqual(r.returncode, 0, r.stderr)
        files = set(self.git('ls-files').split())
        self.assertIn('claude/skills/s1/SKILL.md', files)
        self.assertIn('claude/projects/-home-x/memory/MEMORY.md', files)
        self.assertIn('extra/.config/tool/state', files)
        self.assertNotIn('claude/projects/-home-x/session.jsonl', files)
        mcp = json.load(open(os.path.join(self.repo, 'claude', 'mcp-servers.json')))
        self.assertEqual(mcp['mcpServers']['a']['env'], {'K': 'REDACTED'})
        self.assertEqual(len(self.git('log', '--oneline').splitlines()), 1)
        # A second run with nothing changed makes no commit.
        self.assertEqual(self.run_sync().returncode, 0)
        self.assertEqual(len(self.git('log', '--oneline').splitlines()), 1)

    def test_refuses_to_commit_a_secret(self):
        open(os.path.join(self.home, '.claude', 'skills', 's1', 'notes.md'), 'w').write(
            'token sk-ant-' + 'a' * 30 + '\n')
        r = self.run_sync()
        self.assertEqual(r.returncode, 1)
        self.assertIn('ABORTED', r.stderr)
        self.assertEqual(self.git('status', '--porcelain', '--untracked-files=no'), '')
        self.assertEqual(subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=self.repo, capture_output=True).returncode, 128)


if __name__ == '__main__':
    unittest.main()
