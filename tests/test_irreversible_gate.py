"""不可逆闸门：按参数解析，套着、替换出来的写法也认得；算不出目标的按命中处理。

Input:  test_accept_flow.Inst 生成的临时实例，用假输入跑钩子
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402


class IrreversibleParseTest(unittest.TestCase):
    """第 10 项：不可逆闸门按参数解析，不靠固定位置的正则。"""

    def test_forms(self):
        e = Inst(self); a = e.task(); e.t.inbox_add(a['id'], '主人', True, '先别发版')
        gate = lambda cmd: e.bash('irreversible_gate.py', cmd, FCB_TASK_ID=a['id']).returncode
        for c in ('git -C . push --tags', 'git push origin stable', 'git push --mirror origin', 'git push origin HEAD:refs/heads/stable',
                  'gh api -X post repos/o/r/releases', 'gh api --method=patch repos/o/r/releases/1', 'pnpm publish', 'pnpm -r publish',
                  'yarn npm publish', 'git -c user.name=x push origin v2.0.0', "sh -c 'git push origin --tags'", 'cd x && npm publish --tag beta',
                  'git push origin :refs/tags/v1', 'gh release delete v1', 'gh api repos/o/r/git/refs -f ref=refs/tags/v1 -f sha=abc',
                  'git push "origin" --follow-tags', 'cargo publish', 'twine upload dist/*',
                  # 前面套着别的：旧的按文字扫得到，按参数解析后也要认
                  'timeout 60 git push --tags', 'if true; then git push origin v1.2.3; fi', 'ssh host npm publish', "ssh host 'npm publish'",
                  "timeout 5 bash -c 'git push --tags'", 'x=$(gh release create v1)'):
            self.assertEqual(gate(c), 2, c)
        for c in ('git push origin main', 'git push -u origin HEAD:bot/yonty-bot-4-1122', 'gh api repos/o/r/releases',
                  'git push origin feat/v2-ui', 'gh pr create', 'gh api -X GET repos/o/r/releases -f per_page=1', 'git log --tags',
                  'echo "pnpm publish"', 'npm test'):
            self.assertEqual(gate(c), 0, c)
        self.assertEqual(gate('git push origin "v1.2'), 2, '拆不开时按文字扫')


class IrreversibleWrapTest(unittest.TestCase):
    """第 6 项：旧版按文字能拦、新版按参数解析漏掉的补回；算不出目标的按命中处理。"""

    def setUp(self):
        self.e = Inst(self); a = self.e.task(); self.e.t.inbox_add(a['id'], '主人', True, '先别发版')
        self.gate = lambda cmd: self.e.bash('irreversible_gate.py', cmd, FCB_TASK_ID=a['id']).returncode

    def test_hits(self):
        out = [c for c in (
            'x=`git push --tags`', 'echo $(git push origin v1.2.3)', 'echo "done: $(git push --tags)"', 'git push origin "$(git describe --tags)"',
            'git push origin `git describe --tags`', 'git push --repo=origin v1.2.3', 'git push --repo origin v1.2.3', 'git push --repo=origin --tags',
            'echo hi # 说明\ngit push --tags', "ls # it's fine\ngit push origin v1.2.3", 'echo git push --tags | sh', "echo 'git push origin v1.2.3' | bash -s",
            "printf 'npm publish\\n' | timeout 9 sh", "alias gp='git push --tags'\ngp", 'f() { git push --tags; }; f', "git config alias.p 'push --tags'; git p",
            "git -c alias.p='push --tags' p", 'python3 -c "import os; os.system(\'git push --tags\')"',
            'python3 -c "import subprocess as s; s.run([\'git\',\'push\',\'origin\',\'v1.2.3\'])"', "node -e \"require('child_process').execSync('npm publish')\"",
            'git push origin $TAG', 'git push origin "${TAG}"', 'git push origin HEAD:$B', 'git push origin HEAD:refs/heads/"$B"', 'TAG=v1; git push origin $TAG',
            'git push origin \\\n  v1.2.3', 'git \\\npush --tags', 'gh -R o/r release create v1', 'gh --repo o/r release create v1', 'gh --repo=o/r release delete v1',
            'gh release create v1 -R o/r', 'gh -R o/r api -X POST repos/o/r/releases', 'git tag | xargs git push origin', 'git tag -l | xargs -n1 git push origin',
            "sh <<'EOF'\ngit push --tags\nEOF", "bash <<< 'git push --tags'", 'cat <(git push --tags)', "ssh h \"cd x; git push --tags\"",
            'git push origin {v1.2.3,main}', 'git push $OPTS origin main', "git push origin 'v1.2.3'", 'sh -c "git push origin $T"') if self.gate(c) != 2]
        self.assertEqual(out, [], '都该拦')

    def test_normal_still_pass(self):
        """内置判断不误拦；实例配置 irreversible 里自己写的正则按文字扫，不在这里测。"""
        sys.path.insert(0, str(self.e.inst / 'hooks')); self.addCleanup(sys.path.remove, str(self.e.inst / 'hooks'))
        import irreversible_gate
        out = [c for c in (
            'git push origin main', 'git push -u origin HEAD:bot/yonty-bot-4-1122', 'git push origin HEAD:bot/x # 推到任务分支', 'git push', 'git push -q',
            'git push origin feat/v2-ui', 'echo "pnpm publish"', 'npm test', "git commit -m 'git push --tags 的说明'", "grep -rn 'git push --tags' docs", 'git log --tags',
            'gh -R o/r pr create', 'gh --repo o/r pr view 6', 'gh release list', 'gh release view v1', 'echo $(git rev-parse HEAD)', 'X=$(date); echo $X',
            'python3 -c "print(1)"', 'git \\\n  status', 'git tag -l | head', 'cat notes.txt # git push --tags 以后再说', 'echo hi | wc -l',
            'python3 -m unittest discover tests', 'git push --force-with-lease origin HEAD:bot/x', 'git -C . push origin main') if irreversible_gate.is_irreversible(c)]
        self.assertEqual(out, [], '都该放')


class IrreversibleConfigFailClosedTest(unittest.TestCase):
    def test_bad_config_blocks_before_task_lookup(self):
        """config.json 读坏时 echo hi 也拦：不能 import tasks 崩成 1，也不能按没有配置放行。"""
        e = Inst(self); a = e.task(); e.t.inbox_add(a['id'], '主人', True, '先别发版')
        (e.inst / 'config.json').write_text('{bad json', encoding='utf-8')
        r = e.bash('irreversible_gate.py', 'echo hi', FCB_TASK_ID=a['id'])
        self.assertEqual(r.returncode, 2)
        self.assertIn('config.json', r.stderr)


if __name__ == '__main__':
    unittest.main()
