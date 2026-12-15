"""验收回放（quotepath61b r1，2026-12-15）：上一轮两条返工的端到端复验，只走用户入口。

Input:  test_member_team.Base / test_team.Base 的一次性临时实例（假 Claude、假 IM、真钩子、真任务状态机）；
        临时目录前缀带空格和中文，实例目录、仓库目录都带空格和中文。
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。覆盖：
        1. 中英文实例里成员读项目外路径被拦，拒绝话里的申请命令照抄进 shell 真能跑、申请里的路径和原路径一字不差、主人收到申请、批准后真读得到；
           普通路径下中文实例的占位不加引号、英文的 '<reason>' 带引号。
        2. 定时任务的 范围-读 带空格/中文/撇号：建、存、改一次、到点跑，路径都不变；老写法（空格分开多个普通路径、逗号分开）照旧。
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_member_team as MT  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
import test_team as TT  # noqa: E402

_ORIG_TEMPDIR = tempfile.tempdir
_CN_TMP = ''


def setUpModule():
    """让临时实例和仓库落在带空格、中文的目录下（HOME 也在这个临时目录里，不碰真家目录）。"""
    global _CN_TMP
    _CN_TMP = tempfile.mkdtemp(prefix='yb验 ', dir='/tmp')
    tempfile.tempdir = _CN_TMP


def tearDownModule():
    tempfile.tempdir = _ORIG_TEMPDIR
    shutil.rmtree(_CN_TMP, ignore_errors=True)


class _ApplyMixin:
    """成员读项目外路径被拦 → 照抄拒绝话里的申请命令 → 主人收到并批准 → 文件真读得到。"""
    LANG = 'zh'

    def setUp(self):
        super().setUp()
        self.e.meminfo(64, 60)
        self.M = self.t.members
        self.me = self.t._me()
        ok, msg = self.M.command(self.me, 'member', {'do': 'set', 'name': MT.LEAD, 'tools': 'Read Grep'},
                                 {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None})
        self.assertTrue(ok, msg)
        self.assertIn(' ', str(self.e.inst)); self.assertIn('验', str(self.e.inst))
        self.assertIn(' ', str(self.e.repo)); self.assertIn('验', str(self.e.repo))
        self.t.update(self.cur, status='done', _force=True)
        self.run_as(MT.LEAD)
        bw = self.e.bin / 'bwrap'   # 测试机的假箱不隔离，只按产品参数里最后的 --remount-ro 找到真命令照跑
        bw.write_text('#!/usr/bin/env python3\nimport json, os, sys\na = sys.argv[1:]\ni = max((n for n, x in enumerate(a) if x == "--remount-ro"), default=-1)\ncmd = a[i + 2:] if i >= 0 else (a[a.index("--") + 1:] if "--" in a else [])\nos.makedirs(os.environ.get("FAKE_STATE", "/tmp"), exist_ok=True)\nopen(os.path.join(os.environ.get("FAKE_STATE", "/tmp"), "bwrap-cmd.jsonl"), "a").write(json.dumps(cmd) + "\\n")\nif not cmd: sys.exit(96)\nos.execvp(cmd[0], cmd)\n', encoding='utf-8')
        bw.chmod(0o755)

    def write_claude(self, body):
        f = self.e.bin / 'claude'
        f.write_text('#!/usr/bin/env python3\nimport json, os, re, subprocess, sys\n' + body, encoding='utf-8')
        f.chmod(0o755)

    def replies(self):
        return '\n'.join(str(c) for a, _, c in self.e.sent if a == 'reply')

    def test_apply_command_copied_from_denial_runs_and_owner_approval_allows_read(self):
        outside = self.e.home / '我的 资料' / "it's 笔记.md"
        outside.parent.mkdir(parents=True, exist_ok=True)
        outside.write_text('CONTENT-批准后可读\n', encoding='utf-8')
        pattern = r"自己申请：(.+?)。申请后" if self.LANG == 'zh' else r"apply yourself: (.+?)\. After applying"
        out = self.e.fake_state / 'apply.json'
        self.write_claude(
            'sys.stdin.read()\n'
            'root = os.path.dirname(os.environ["FCB_CONFIG"])\n'
            'data = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": ' + repr(str(outside)) + '}, "cwd": os.getcwd()}\n'
            'r = subprocess.run([sys.executable, os.path.join(root, "hooks", "scope_guard.py")], input=json.dumps(data), capture_output=True, text=True)\n'
            'm = re.search(' + repr(pattern) + ', r.stderr)\n'
            'cmd = m.group(1) if m else ""\n'
            'info = {"deny_rc": r.returncode, "stderr": r.stderr, "cmd": cmd}\n'
            'if cmd:\n'
            '    p = subprocess.run(cmd, shell=True, cwd=os.getcwd(), capture_output=True, text=True, timeout=40)\n'
            '    info.update({"apply_rc": p.returncode, "apply_out": p.stdout + p.stderr})\n'
            'os.makedirs(os.environ["FAKE_STATE"], exist_ok=True)\n'
            'open(' + repr(str(out)) + ', "w", encoding="utf-8").write(json.dumps(info, ensure_ascii=False))\n'
            'subprocess.run([sys.executable, os.path.join(root, "tasks.py"), "handback", "--verdict", "done"], input="已申请，等主人批", text=True, capture_output=True)\n'
            'print(json.dumps({"type": "result", "result": "等批", "is_error": False, "total_cost_usd": 0.1}), flush=True)\n')
        self.t.run(self.cur)
        self.assertTrue(out.exists(), self.t.events(self.cur))
        info = json.loads(out.read_text(encoding='utf-8'))
        self.assertEqual(info['deny_rc'], 2, info['stderr'])
        cmd = info['cmd']
        self.assertTrue(cmd, info['stderr'])
        if self.LANG == 'zh':
            self.assertTrue(cmd.endswith(' --why 理由'), cmd)
            self.assertNotIn("--why '理由'", cmd)
        else:
            self.assertTrue(cmd.endswith(" --why '<reason>'"), cmd)
        self.assertEqual(info['apply_rc'], 0, info.get('apply_out'))
        t = self.t.load(self.cur)
        self.assertEqual(t['status'], 'waiting', self.t.events(self.cur))
        self.assertTrue(t.get('hold'))
        # 主人收到的申请里，路径和原路径一字不差（权限卡片 + /perms 都能看到）
        self.e.tick(); self.e.b.perm_tick(); self.e.b.delivery_tick(); self.e.drain()
        owner_text = self.e.out()
        shown = str(outside)[len(str(self.e.home)) + 1:]
        self.assertIn(shown, owner_text, owner_text)
        self.e.sent.clear()
        self.say('/perms')
        listing = self.replies()
        m = re.search(r'p\d+', listing)
        self.assertIsNotNone(m, listing)
        pid = m.group(0)
        # 普通路径的占位：照抄命令里 --read 的名单就是原路径
        # 主人私聊批准
        self.e.sent.clear()
        self.say('/allow ' + pid)
        self.assertIn('批' if self.LANG == 'zh' else 'Approved', self.replies())
        member = self.M.get(self.me, MT.LEAD)
        self.assertIn(str(outside), (member.get('perms') or {}).get('read') or [])
        t = self.t.load(self.cur)
        scope = json.loads(Path(t['scope']).read_text(encoding='utf-8'))
        self.assertIn(str(outside), scope.get('read') or [])
        # 批准以后同一件任务另起一轮：钩子放行，文件内容真读得到
        after = self.e.fake_state / 'read-after.json'
        self.write_claude(
            'sys.stdin.read()\n'
            'root = os.path.dirname(os.environ["FCB_CONFIG"])\n'
            'data = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": ' + repr(str(outside)) + '}, "cwd": os.getcwd()}\n'
            'r = subprocess.run([sys.executable, os.path.join(root, "hooks", "scope_guard.py")], input=json.dumps(data), capture_output=True, text=True)\n'
            'body = open(' + repr(str(outside)) + ', encoding="utf-8").read() if r.returncode == 0 else ""\n'
            'open(' + repr(str(after)) + ', "w", encoding="utf-8").write(json.dumps({"rc": r.returncode, "body": body, "stderr": r.stderr}, ensure_ascii=False))\n'
            'subprocess.run([sys.executable, os.path.join(root, "tasks.py"), "handback", "--verdict", "done"], input="读到了", text=True, capture_output=True)\n'
            'print(json.dumps({"type": "result", "result": "读到了", "is_error": False, "total_cost_usd": 0.1}), flush=True)\n')
        self.e.tick()
        self.assertIn(self.cur, self.e.launched, '批准后下一轮要排出去')
        self.t.run(self.cur)
        got = json.loads(after.read_text(encoding='utf-8'))
        self.assertEqual(got['rc'], 0, got['stderr'])
        self.assertEqual(got['body'], 'CONTENT-批准后可读\n')


class ZhApplyReplay(_ApplyMixin, MT.Base):
    LANG = 'zh'


class EnApplyReplay(_ApplyMixin, MT.Base):
    LANG = 'en'
    CFG_PATCH = staticmethod(lambda c: c.update(language='en'))


class ScheduleReadReplay(OC.Harness):
    """定时任务的 范围-读：带空格/中文/撇号的路径建、存、再改一次、到点跑都不变；老写法照旧。"""

    def scope_of(self, sid):
        p = Path(self.e.inst) / 'state' / 'schedules' / str(sid) / 'scope.json'
        return json.loads(p.read_text(encoding='utf-8'))

    def schedule(self, args, brief='读日志，有异常就报'):
        self.turns([('好，我来建。', [(args, brief)])])
        self.say('建个定时任务')

    def test_scoped_read_path_survives_create_replace_and_due_run_and_old_forms_work(self):
        pa = self.e.work / '我的 范围' / "it's 日志.txt"
        pb = self.e.work / '我的 范围 二' / "it's 日志 二.txt"
        for p in (pa, pb):
            p.parent.mkdir(parents=True, exist_ok=True); p.write_text('x\n', encoding='utf-8')
        base = ['schedule', '--repo', str(self.e.repo), '--when', '每 30 分钟', '--name', '看日志']
        self.schedule(base + ['--read', shlex.quote(str(pa))])
        self.assertEqual(self.scope_of(1)['read'], [os.path.realpath(str(pa))])
        # 再改一次：整份换成另一个也带空格/中文/撇号的路径（--replace 编号不变）
        self.schedule(base + ['--read', shlex.quote(str(pb)), '--replace', 'proj#S1'])
        self.assertEqual(self.scope_of(1)['read'], [os.path.realpath(str(pb))])
        # 到点跑：把下次时间拨到过去，推一拍，运行任务的范围里还是那条路径
        sp = Path(self.e.inst) / 'state' / 'schedules' / '1.json'
        d = json.loads(sp.read_text(encoding='utf-8')); d['next'] = time.time() - 5
        sp.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        before = {x['id'] for x in self.t.all_tasks()}
        self.e.b.schedules_tick(); self.e.drain()
        new = [x for x in self.t.all_tasks() if x['id'] not in before]
        self.assertEqual(len(new), 1, self.e.out())
        run = self.t.load(new[0]['id'])
        self.assertEqual(json.loads(Path(run['scope']).read_text(encoding='utf-8'))['read'], [os.path.realpath(str(pb))])
        # 老写法：空格分开的多个普通路径、逗号分开的，照旧拆成各自一条（普通路径：不含空格和中文）
        plain = Path(tempfile.mkdtemp(prefix='qb-old-', dir='/tmp'))
        self.addCleanup(shutil.rmtree, str(plain), True)
        p1 = plain / 'old-space-a'; p2 = plain / 'old-space-b'
        self.schedule(base + ['--name', '旧空格', '--read', str(p1) + ' ' + str(p2)])
        self.assertEqual(self.scope_of(2)['read'], [os.path.realpath(str(p1)), os.path.realpath(str(p2))])
        self.schedule(base + ['--name', '旧逗号', '--read', str(p1) + ',' + str(p2)])
        self.assertEqual(self.scope_of(3)['read'], [os.path.realpath(str(p1)), os.path.realpath(str(p2))])


if __name__ == '__main__':
    import unittest
    unittest.main()
