"""acc-errstat61 第三轮回放（r5-911b7cb0 起稿，r6-819d3a9b 补完）：服务异常归类与四个小毛病的用户可见场景。

Input:  test_accept_flow / test_fetchrepo / bases.Box 的临时实例；本地 bare 仓库顶替远端，不联网、不调真智能体
Output: unittest 结果；只写这轮在真实入口走到的用户可见问题，不改产品代码
Pos:    验收人补写的回放样本。ctl 造不出来的（超时、沙箱、跨组织取代码）用夹具走真实函数造
"""
import base64
import gzip
import hashlib
import hmac
import json
import os
import re
import shutil
import sys
import threading
import time
import unittest
import urllib.parse
import unittest.mock
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from bases import OWNER, Box  # noqa: E402
import test_fetchrepo as TF  # noqa: E402  只导模块：把测试类导进来，同一批用例会在全量里算两遍


def ts(ago=0):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - ago))


def expire(e, pid):
    """把 pN 的时间戳拨老并推一拍，让它超时挂起（夹具里造超时的常用法，见 test_perms.TimeoutTest）。"""
    P = e.t._mod('perms'); tk = e.t._me()
    with P._lock(tk):
        d = P.load(tk)
        for x in d['reqs']:
            if x['id'] == pid:
                x['ts'] -= 10 ** 6
        P.save(tk, d)
    e.b.perm_tick()
    return P.get(tk, pid)


class DiagPrivacyReplayTest(unittest.TestCase):
    """--detail 是只有主人私聊/服务机器能看的原文，但隐私口径说令牌、家目录、群号、用户号要遮。"""

    def write_log(self, e, lines):
        logdir = e.inst / 'logs'
        logdir.mkdir(exist_ok=True)
        for name in os.listdir(logdir):
            if name.startswith('bridge.log'):
                p = logdir / name
                p.unlink()
        (logdir / 'bridge.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def test_detail_hides_session_key_with_group_and_user_ids(self):
        """会话键 grp:oc_…:ou_… 整段出现在异常原文里：--detail 应遮掉，默认列表也不应露出群号/用户号片段。"""
        e = A.Inst(self)
        self.write_log(e, [ts() + ' ERROR send failed grp:oc_groupSecret123:ou_userSecret456',
                           'Traceback (most recent call last):',
                           '  File "%s/bridge.py", line 1, in f' % e.inst,
                           'RuntimeError: send failed grp:oc_groupSecret123:ou_userSecret456'])
        default = e.t.diag_text('--errors')
        detail = e.t.diag_text('--errors --detail 1')
        for frag in ('oc_groupSecret123', 'ou_userSecret456', 'groupSecret123', 'userSecret456'):
            self.assertNotIn(frag, detail, '--detail 露出会话键里的群号/用户号：%s' % detail)
            self.assertNotIn(frag, default, '默认输出露出会话键里的群号/用户号：%s' % default)
        self.assertNotIn('sk-live-secret-123456', detail)

    def test_detail_hides_token_and_home(self):
        e = A.Inst(self)
        self.write_log(e, [ts() + ' ERROR worker failed 7',
                           'Traceback (most recent call last):',
                           '  File "%s/bridge.py", line 1, in f' % e.inst,
                           'RuntimeError: token sk-live-secret-123456 at /home/someone/private/x'])
        detail = e.t.diag_text('--errors --detail 1')
        self.assertNotIn('sk-live-secret-123456', detail)
        self.assertNotIn('/home/someone', detail)


class WebhookMatrixReplayTest(unittest.TestCase):
    """四种来源（hmac/github/codeup/x）× 正文：签名对但正文不是 JSON 对象应回 400、不触发、不带正文进决策日志。"""

    def setUp(self):
        self.e = A.Inst(self); self.b = self.e.b; self.t = self.e.t
        self.b.WH['sources']['fwd'] = {'kind': 'hmac', 'secret': 's3'}
        self.b.WH['sources']['gh'] = {'kind': 'github', 'secret': 'g'}
        self.b.WH['sources']['cu'] = {'kind': 'codeup', 'secret': 'c3'}
        self.b.WH['sources']['xsrc'] = {'kind': 'x', 'secret': 'x3'}
        self.task = self.e.task(owner=True, status='done')
        for name in ('fwd', 'gh', 'cu', 'xsrc'):
            self.assertTrue(self.b.watch_command('add', self.t.ref(self.t.load(self.task['id'])), name, '', '')[0], name)

    def hmac_hdr(self, body, did):
        ts_now = str(int(time.time()))
        sig = 'sha256=' + hmac.new(b's3', ts_now.encode() + b'.' + body, hashlib.sha256).hexdigest()
        return {'X-Yonty-Timestamp': ts_now, 'X-Yonty-Signature': sig, 'X-Yonty-Delivery': did}

    def gh_hdr(self, body, did):
        return {'X-Hub-Signature-256': 'sha256=' + hmac.new(b'g', body, hashlib.sha256).hexdigest(),
                'X-GitHub-Delivery': did, 'X-GitHub-Event': 'issues'}

    def x_hdr(self, body):
        return {'X-Twitter-Webhooks-Signature': 'sha256=' + base64.b64encode(hmac.new(b'x3', body, hashlib.sha256).digest()).decode()}

    def rejections(self):
        p = self.t.DECISIONS
        if not Path(p).exists():
            return []
        return [json.loads(x) for x in Path(p).read_text(encoding='utf-8').splitlines() if x and json.loads(x).get('kind') == '外部事件拒收']

    def test_matrix_non_object_and_non_utf8_rejected_400_no_trigger_no_body_leak(self):
        cases = [
            # (来源, 头, 正文, 期望)  签名都对
            ('gh', self.gh_hdr(b'[1,2]', 'arr1'), b'[1,2]', 400),          # JSON 数组不是对象
            ('gh', self.gh_hdr(b'"str"', 'str1'), b'"str"', 400),          # JSON 字符串
            ('gh', self.gh_hdr(b'\xff\xfe bad', 'u81'), b'\xff\xfe bad', 400),  # 非 UTF-8
            ('xsrc', self.x_hdr(b'not json secretbody'), b'not json secretbody', 400),
            ('xsrc', self.x_hdr(b'[1]'), b'[1]', 400),
            ('cu', self.gh_hdr(b'not json', 'cu1'), b'not json', 400),     # codeup 难以构造真签名时见下方单独用例
        ]
        # codeup 的验签头与 github 不同，下面单独处理：先把 cu 的期望改为“不触发且不 200”
        for name, hdr, body, want in cases:
            with self.subTest(name=name, body=body):
                before_inbox = len(self.t.inbox_items(self.task['id']))
                before_rej = len(self.rejections())
                got = self.b.hook_handle(name, 'POST', hdr, body, {})
                if name == 'cu':
                    # codeup 签名构造不在此重复平台实现：只要求不能 200 ok 触发
                    self.assertNotEqual(got, (200, 'ok'), 'codeup 非 JSON 正文不应触发：%r' % (got,))
                else:
                    self.assertEqual(got, (want, 'rejected'), (name, got))
                self.assertEqual(len(self.t.inbox_items(self.task['id'])), before_inbox, '拒收的不该触发')
                if name != 'cu':
                    self.assertGreaterEqual(len(self.rejections()), before_rej + 1, '拒收应记决策日志')
                    blob = json.dumps(self.rejections(), ensure_ascii=False)
                    self.assertNotIn('secretbody', blob, '决策日志不该带正文：%s' % blob)
                    self.assertNotIn('\\ufffd', blob)
        # hmac 纯文本照旧收（有意约定），空正文拒
        body = b'plain text hello'
        self.assertEqual(self.b.hook_handle('fwd', 'POST', self.hmac_hdr(body, 'p1'), body, {}), (200, 'ok'))
        self.assertEqual(len(self.t.inbox_items(self.task['id'])), 1)
        self.assertEqual(self.b.hook_handle('fwd', 'POST', self.hmac_hdr(b'', 'e1'), b'', {}), (400, 'rejected'))
        # 重推同一条去重照旧
        self.assertEqual(self.b.hook_handle('fwd', 'POST', self.hmac_hdr(body, 'p1'), body, {}), (200, 'duplicate'))
        self.assertEqual(len(self.t.inbox_items(self.task['id'])), 1)


    def b64_hdr(self, secret, body):
        return {"X-Twitter-Webhooks-Signature": "sha256=" + base64.b64encode(hmac.new(secret, body, hashlib.sha256).digest()).decode()}

    def test_round6_sampled_cells(self):
        """r6 抽 13 格复核：四来源 × 正文 × 签名。签名对但正文收不了的一律 400、不触发、决策日志记原因不带正文；表单 payload= 解出来照常收；超大 413；签名错先 401。超大正文 413 在 HTTP 层，不在这里。"""
        good = json.dumps({"text": "hello world"}).encode()
        form = b"payload=%7B%22text%22%3A%22hello+form%22%7D"
        cases = [   # (来源, 头, 正文, 期望回包, 会不会触发)
            ("gh", self.gh_hdr(good, "r6-1"), good, (200, "ok"), True),
            ("gh", self.gh_hdr(b"", "r6-2"), b"", (400, "rejected"), False),
            ("gh", self.gh_hdr(b'{"text": ', "r6-3"), b'{"text": ', (400, "rejected"), False),
            ("gh", dict(self.gh_hdr(form, "r6-4"), **{"Content-Type": "application/x-www-form-urlencoded"}), form, (200, "ok"), True),
            ("gh", self.gh_hdr(b'"just a string"', "r6-5"), b'"just a string"', (400, "rejected"), False),
            # 超大正文（413 too large）是 HTTP 那一层先挡的，hook_handle 本身不看大小：这一格只能在真监听上验（r6 用真 HTTP 打过，见 _tmp/evidence/b-webhook-hmac-http.txt）
            ("gh", self.gh_hdr(b"\xff\xfe", "r6-7"), b"\xff\xfe", (400, "rejected"), False),
            ("gh", dict(self.gh_hdr(good, "r6-8"), **{"X-Hub-Signature-256": "sha256=" + "0" * 64}), good, (401, "rejected"), False),
            ("cu", self.b64_hdr(b"c3", good), good, (401, "rejected"), False),   # 平台 codeup 无 webhook_verify：不得 fallthrough 到 X 验签
            ("cu", self.b64_hdr(b"c3", b"not json"), b"not json", (401, "rejected"), False),   # 同上：无验法的平台一律 401 拒收，不触发
            ("xsrc", self.x_hdr(good), good, (200, "ok"), True),
            ("xsrc", self.x_hdr(b"[1]"), b"[1]", (400, "rejected"), False),
            ("fwd", self.hmac_hdr(form, "r6-13"), form, (200, "ok"), True),     # hmac 纯文本照旧收（有意约定）
            ("fwd", self.hmac_hdr(b"", "r6-14"), b"", (400, "rejected"), False),
        ]
        for name, hdr, body, want, fires in cases:
            with self.subTest(name=name, body=body[:30]):
                before = len(self.t.inbox_items(self.task['id']))
                rej0 = len(self.rejections())
                got = self.b.hook_handle(name, "POST", hdr, body, {})
                self.assertEqual(got, want, (name, body[:30], got))
                self.assertEqual(len(self.t.inbox_items(self.task['id'])) - before, 1 if fires else 0, '触发不对：%s' % (got,))
                if want[0] == 400:
                    self.assertEqual(len(self.rejections()), rej0 + 1, '拒收要记决策日志：%s' % (got,))
                    blob = json.dumps(self.rejections()[-1], ensure_ascii=False)
                    self.assertNotIn("hello", blob, '决策日志不该带正文：%s' % blob)
        # github 重推同一条去重照旧
        self.assertEqual(self.b.hook_handle("gh", "POST", self.gh_hdr(good, "r6-1"), good, {}), (200, "duplicate"))

class TaskInfoStatesReplayTest(unittest.TestCase):
    """中文 /task info 各状态不夹英文状态词；英文界面不夹中文。用 ctl 走不到的 pending/expired/done/failed 在夹具里造记录后走真实 task_detail。"""

    def check(self, lang, status, must_words, forbidden_words):
        e = A.Inst(self, cfg_patch=lambda c, lang=lang: c.update(language=lang))
        t = e.task(title='demoitem', status=status)
        # 收件箱 ack 机器词：中文界面应译，英文界面应译
        p = e.inst / 'state' / 'tasks' / str(t['id']) / 'inbox.jsonl'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({'n': 1, 'who': 'service', 'owner': False, 'text': 'm', 'ts': 1, 'kind': 'note'}, ensure_ascii=False) + '\n', encoding='utf-8')
        e.t.inbox_mark(t['id'], [1], 'ack', 'received ok')
        out = e.b.task_detail(e.t.load(t['id']), True, True)
        for w in must_words:
            self.assertIn(w, out, '%s/%s 应含 %r：\n%s' % (lang, status, w, out))
        for w in forbidden_words:
            self.assertNotRegex(out, r'\b' + re.escape(w) + r'\b', '%s/%s 不应夹 %r：\n%s' % (lang, status, w, out))
        return out

    def test_zh_states(self):
        en_words = ('pending', 'approved', 'running', 'waiting', 'done', 'failed', 'expired', 'rejected', 'cancelled', 'lost')
        # 完成
        out = self.check('zh', 'done', (), en_words)
        self.assertNotRegex(out, r'[\s（]done\b')
        # 失败
        self.check('zh', 'failed', (), en_words)
        # 等批：任务状态 pending（同事请求等批时任务停在 pending）
        self.check('zh', 'pending', (), en_words)

    def test_en_has_no_chinese(self):
        for status in ('done', 'failed', 'pending'):
            with self.subTest(status=status):
                out = self.check('en', status, (), ())
                self.assertNotRegex(out, r'[\u4e00-\u9fff]', '英文界面夹中文：\n%s' % out)


class LateDenyOtherTypesReplayTest(unittest.TestCase):
    """超时挂起后主人再点拒绝：定时任务、动作、取代码、读文件四类都要和没超时的拒绝同一个结果；再补批不改状态、重复拒绝不报错。复用 test_perms.Base 的造法。"""

    def setUp(self):
        self.e = A.Inst(self); self.b = self.e.b; self.t = self.e.t
        self.tk = self.t._me(); self.P = self.t._mod('perms')
        (self.e.inst / 'actions').mkdir(exist_ok=True)

    def owner(self, text):
        return self.b.perm_command(self.e.ev(text), text, True)

    def test_sched_timeout_then_deny_stays_proposed_then_allow_activates(self):
        # 同事建定时任务：走真实 perm_sched_ask（与 ctl 的 /schedule approve 同一条账本）
        sc = {'id': 99061, 'ref': 'proj#S61', 'member': '', 'brief': 'digest', 'when': 'every day', 'name': 'digest61', 'probe': '', 'verify': ''}
        creator = {'name': '同事甲', 'origin': {'channel': 'feishu', 'chat_type': 'group', 'key': 'group:oc_x'}}
        st, pid = self.b.perm_sched_ask(sc, creator, '同事建了一个定时任务 proj#S61')
        self.assertEqual(st, 'pending', pid)
        x = expire(self.e, pid)
        self.assertEqual(x['status'], 'expired')
        out = self.owner('/deny ' + pid)
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'denied', out)
        # 拒绝后定时任务不该变成 active（没批不跑）；重复拒绝、再补批不报错也不改状态
        cur = self.b.sch.by_ref('proj#S61')
        if cur:
            self.assertNotEqual(cur.get('status'), 'active', '超时后拒绝的定时任务不该启动：%s' % cur)
        again = self.owner('/deny ' + pid)
        self.assertIn('已拒绝', again)
        allow = self.owner('/allow ' + pid)
        self.assertIn('已拒绝', allow)
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'denied')
        if cur:
            self.assertNotEqual(self.b.sch.by_ref('proj#S61').get('status'), 'active')

    def test_sched_timeout_then_late_allow_activates(self):
        sc = {'id': 99062, 'ref': 'proj#S62', 'member': '', 'brief': 'digest', 'when': 'every day', 'name': 'digest62', 'probe': '', 'verify': ''}
        creator = {'name': '同事甲', 'origin': {'channel': 'feishu', 'chat_type': 'group', 'key': 'group:oc_x'}}
        st, pid = self.b.perm_sched_ask(sc, creator, '同事建了一个定时任务 proj#S62')
        expire(self.e, pid)
        out = self.owner('/allow ' + pid)
        self.assertIn('允许一次', out)
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'allowed')
        cur = self.b.sch.by_ref('proj#S62')
        if cur:
            self.assertEqual(cur.get('status'), 'active', '补批后定时任务应启用：%s' % cur)

    def test_act_timeout_then_deny_does_not_run_then_no_rerun(self):
        # 动作：走真实 acts.request（与 test_perms.ActionPermTest 同一条路）
        (self.e.inst / 'actions' / 'post.json').write_text(json.dumps(
            {'script': 'echo POSTED >> posted.txt', 'params': {'text': r'[\s\S]{1,50}'}, 'danger': '对外'}), encoding='utf-8')
        # 成员档案最小形状（同 test_perms.fake_members）
        p = self.e.inst / 'state' / 'members.json'
        d = {}
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            pass
        d.setdefault('members', {}); d.setdefault('approvals', []); d.setdefault('seq', 0)
        d['members']['Max'] = {'name': 'Max', 'status': 'active', 'agent': 'claude', 'project': '', 'repo': '', 'session': '接着',
                               'perms': {'actions': ['post']}, 'approved': {'actions': ['post'], 'agent': 'claude', 'by': '测试', 'at': 1}}
        p.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        t = self.e.task(owner=True, member='Max', thing='主线')
        me = self.t.dl.task_sender(self.tk, t)
        ok, msg = self.b.acts.request(self.tk, 'post', {'text': 'a'}, me)
        self.assertIn('权限请求', msg, msg)
        pid = self.P.waiting_for(self.tk, 'act', 'post.a1') or None
        reqs = [x for x in self.P.load(self.tk)['reqs'] if x['status'] == 'pending']
        self.assertTrue(reqs, '应有一条待批动作请求')
        pid = reqs[-1]['id']
        expire(self.e, pid)
        out = self.owner('/deny ' + pid)
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'denied', out)
        posted = self.e.inst / 'posted.txt'
        self.assertFalse(posted.exists() and 'POSTED' in posted.read_text(encoding='utf-8'), '超时后拒绝的动作不该执行')
        again = self.owner('/deny ' + pid)
        self.assertIn('已拒绝', again)
        allow = self.owner('/allow ' + pid)
        self.assertIn('已拒绝', allow)
        self.assertFalse(posted.exists() and 'POSTED' in posted.read_text(encoding='utf-8'), '拒绝后再补批不该执行')

    def test_act_timeout_then_late_allow_runs_once(self):
        (self.e.inst / 'actions' / 'post.json').write_text(json.dumps(
            {'script': 'echo POSTED >> posted.txt', 'params': {}, 'danger': '对外'}), encoding='utf-8')
        p = self.e.inst / 'state' / 'members.json'
        d = {}
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            pass
        d.setdefault('members', {}); d.setdefault('approvals', []); d.setdefault('seq', 0)
        d['members']['Max'] = {'name': 'Max', 'status': 'active', 'agent': 'claude', 'project': '', 'repo': '', 'session': '接着',
                               'perms': {'actions': ['post']}, 'approved': {'actions': ['post'], 'agent': 'claude', 'by': '测试', 'at': 1}}
        p.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        t = self.e.task(owner=True, member='Max', thing='主线')
        me = self.t.dl.task_sender(self.tk, t)
        ok, msg = self.b.acts.request(self.tk, 'post', {}, me)
        self.assertIn('权限请求', msg, msg)
        pid = [x for x in self.P.load(self.tk)['reqs'] if x['status'] == 'pending'][-1]['id']
        expire(self.e, pid)
        out = self.owner('/allow ' + pid)
        self.assertIn('允许一次', out)
        posted = self.e.inst / 'posted.txt'
        self.assertTrue(posted.exists() and 'POSTED' in posted.read_text(encoding='utf-8'), '补批后动作应执行一次：%s' % out)
        again = self.owner('/allow ' + pid)
        self.assertNotIn('POSTED', (posted.read_text(encoding='utf-8').count('POSTED') > 1 and 'x') or '', '不重复执行')
        self.assertEqual(posted.read_text(encoding='utf-8').count('POSTED'), 1)


class ConcurrentDecideAfterTimeoutReplayTest(unittest.TestCase):
    """r6：超时挂起后两个人几乎同时点（一个拒绝、一个允许）：只按先到的那下结算，任务状态和请求状态一致，不卡在挂起。"""

    def test_deny_and_allow_at_once_settle_consistently(self):
        self.e = A.Inst(self); self.b = self.e.b; self.t = self.e.t
        tk = self.t._me(); P = self.t._mod('perms')
        task = self.e.task(owner=False, status='pending')
        st, pid = self.b.perm_task_ask(self.t.load(task['id']), '同事甲', 'x')
        self.assertEqual(st, 'pending')
        self.assertEqual(expire(self.e, pid)['status'], 'expired')
        out, errs = {}, []
        def decide(k, text):
            try: out[k] = self.b.perm_command(self.e.ev(text), text, True)
            except Exception as x: errs.append('%s: %r' % (k, x))
        ths = [threading.Thread(target=decide, args=('deny', '/deny ' + pid)), threading.Thread(target=decide, args=('allow', '/allow ' + pid))]
        for x in ths: x.start()
        for x in ths: x.join(15)
        self.assertEqual(errs, [], errs)
        self.assertEqual(sorted(out), ['allow', 'deny'], out)
        final = P.get(tk, pid)['status']
        self.assertIn(final, ('denied', 'allowed'), out)
        want = 'rejected' if final == 'denied' else 'approved'
        self.assertEqual(self.t.load(task['id'])['status'], want, '先到的那下是 %s，任务却停在同一状态以外：%s' % (final, out))
        # 后到的那下只是被告知“已经定过”，不会改结果
        again = self.b.perm_command(self.e.ev('/deny ' + pid), '/deny ' + pid, True)
        self.assertIn('已拒绝' if final == 'denied' else '已允许', again, again)
        self.assertEqual(self.t.load(task['id'])['status'], want)


class GrantLateReplayTest(unittest.TestCase):
    """读文件（grant）超时后补批/再拒绝：任务应叫醒或不叫醒，与没超时的拒绝一致。"""

    def setUp(self):
        self.e = A.Inst(self); self.b = self.e.b; self.t = self.e.t
        self.tk = self.t._me(); self.P = self.t._mod('perms')

    def test_read_grant_timeout_then_deny(self):
        # 走真实 grant_now：成员任务申请读工作区外文件
        secret = self.e.work / 'secret' / 'note.txt'
        secret.parent.mkdir(exist_ok=True)
        secret.write_text('hello-grant\n', encoding='utf-8')
        t = self.e.task(owner=False, status='running')   # 申请读文件的是在跑的任务
        me = {'type': 'task', 'task': t['id'], 'ref': self.t.ref(t), 'label': self.t.ref(t)}
        # 产品真实入口 grant_now(pid, me, req)：任务身份申请读工作区外的一个文件
        res = self.b.grant_now(None, me, {'read': str(secret), 'why': '写周报要看'})   # 和 ctl task-cmd … -- grant --read … --why … 同一条路
        self.assertFalse(isinstance(res, dict) and res.get('err'), 'grant_now 应生成权限请求：%r' % (res,))
        reqs = [x for x in self.P.load(self.tk)['reqs'] if x.get('exec', {}).get('type') == 'grant']
        self.assertTrue(reqs, '应有 grant 权限请求：%s' % self.P.load(self.tk))
        pid = reqs[-1]['id']
        expire(self.e, pid)
        out = self.b.perm_command(self.e.ev('/deny ' + pid), '/deny ' + pid, True)
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'denied', out)
        again = self.b.perm_command(self.e.ev('/deny ' + pid), '/deny ' + pid, True)
        self.assertIn('已拒绝', again)
        allow = self.b.perm_command(self.e.ev('/allow ' + pid), '/allow ' + pid, True)
        self.assertIn('已拒绝', allow)
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'denied')


class FetchLateReplayTest(TF.FetchRepoTest):
    """取代码（fetchrepo）超时后补批应真的落盘；超时后拒绝应不落盘且任务收到没批的话。"""
    locals().update({n: None for n in dir(TF.FetchRepoTest) if n.startswith('test')})   # 只借夹具，不把父类的用例再跑一遍

    def test_fetch_timeout_then_late_allow_lands(self):
        self.make_remote('github.com/other/lib2.git')
        task = self.e.task(owner=False)
        out = self.task_fetch(task, 'https://github.com/other/lib2.git')
        self.assertIn('ok', out, out)
        self.assertIn('p1', str(out.get('ok') or ''), out)
        # 超时挂起
        tk = self.t._me(); P = self.t._mod('perms')
        with P._lock(tk):
            d = P.load(tk)
            for x in d['reqs']:
                if x['id'] == 'p1':
                    x['ts'] -= 10 ** 6
            P.save(tk, d)
        self.e.b.perm_tick()
        self.assertEqual(P.get(tk, 'p1')['status'], 'expired')
        dest = Path(task['worktree']) / '_ext' / 'lib2'
        self.assertFalse(dest.exists(), '超时挂起时不该落盘')
        msg = self.e.b.perm_decide('p1', 'once')
        self.assertTrue(msg, '补批应有回执')
        self.assertTrue((dest / 'a.txt').is_file(), '补批后应落盘：%s' % msg)
        self.assertEqual((dest / 'a.txt').read_text(encoding='utf-8'), 'main\n')

    def test_fetch_timeout_then_deny_no_land(self):
        self.make_remote('github.com/other/lib3.git')
        task = self.e.task(owner=False)
        out = self.task_fetch(task, 'https://github.com/other/lib3.git')
        self.assertIn('p1', str(out.get('ok') or ''), out)
        tk = self.t._me(); P = self.t._mod('perms')
        with P._lock(tk):
            d = P.load(tk)
            for x in d['reqs']:
                if x['id'] == 'p1':
                    x['ts'] -= 10 ** 6
            P.save(tk, d)
        self.e.b.perm_tick()
        self.assertEqual(P.get(tk, 'p1')['status'], 'expired')
        out2 = self.e.b.perm_command(self.e.ev('/deny p1'), '/deny p1', True)
        self.assertEqual(P.get(tk, 'p1')['status'], 'denied', out2)
        dest = Path(task['worktree']) / '_ext' / 'lib3'
        self.assertFalse(dest.exists(), '拒绝后不该落盘')
        inbox = '\n'.join(x.get('text', '') for x in self.t.inbox_items(task['id']))
        self.assertIn('没批', inbox + json.dumps(self.e.sent, ensure_ascii=False), '任务应收到没批的话\ninbox=%s\nsent=%s' % (inbox, self.e.sent))


class DiagRound6ReplayTest(unittest.TestCase):
    """r6-819d3a9b：验收人在服务机器命令行入口（实例的 tasks.py diag --errors）看到的几件事，这里用夹具走真实函数复现。"""

    def log(self, e, lines):
        d = e.inst / 'logs'
        d.mkdir(exist_ok=True)
        for name in os.listdir(d):
            if name.startswith('bridge.log'):
                p = d / name
                p.unlink()
        (d / 'bridge.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    @staticmethod
    def restore_tz(old):
        if old is None: os.environ.pop('TZ', None)
        else: os.environ['TZ'] = old
        time.tzset()

    def use_tz(self, name):
        self.addCleanup(self.restore_tz, os.environ.get('TZ'))
        os.environ['TZ'] = name
        time.tzset()

    def local(self, text):
        return time.mktime(time.strptime(text, '%Y-%m-%d %H:%M:%S'))

    def test_detail_is_single_spaced(self):
        """--detail 的原文每行后面多出一个空行（行尾的换行没去掉又用换行拼）。"""
        e = A.Inst(self)
        self.log(e, [ts(600) + ' ERROR boom', 'Traceback (most recent call last):',
                   '  File "%s/bridge.py", line 1, in f' % e.inst, "KeyError: 'config'"])
        body = e.t.diag_text('--errors --detail 1').split('的原文：\n', 1)[1]
        self.assertNotIn('\n\n', body, '--detail 原文每行后面多一个空行：%r' % body)

    def test_detail_keeps_keyerror_message(self):
        """--detail 是给主人看的最近一条原文：KeyError 缺哪个键正是要看的，不该被 scrub 当成“key=…”抹成 ***。"""
        e = A.Inst(self)
        self.log(e, [ts(600) + ' ERROR boom', 'Traceback (most recent call last):',
                   '  File "%s/bridge.py", line 1, in f' % e.inst, "KeyError: 'config'"])
        body = e.t.diag_text('--errors --detail 1').split('的原文：\n', 1)[1]
        self.assertIn("KeyError: 'config'", body, '--detail 看不出缺哪个键：%s' % body)

    def test_version_before_first_startup_in_window(self):
        """错误发生在窗口内第一次启动之前，但日志里有更早的启动记录：版本该写出来，不该是“不详”。"""
        e = A.Inst(self)
        d = 86400
        self.log(e, [ts(4 * d) + ' INFO bridge started: 测试助理 v6.0.0 (live)',
                     ts(36 * 3600) + ' INFO tick', ts(30 * 3600) + ' ERROR old one',
                     ts(20 * 3600) + ' INFO bridge started: 测试助理 v6.0.1 (live)'])
        out = e.t.diag_text('--errors --days 2')
        self.assertIn('窗口内经过 1 个版本、1 次启动', out, out)
        self.assertIn('当时是 6.0.0', out, '日志里有 4 天前 v6.0.0 的启动记录，这一行却写不详：\n%s' % out)
        self.assertNotIn('不详', out)

    @unittest.skipUnless(os.path.exists('/usr/share/zoneinfo/America/New_York'), '机器上没有纽约时区数据')
    def test_fall_back_hour_is_not_a_break(self):
        """夏令时回拨那一夜：钟面倒回去再走一遍，01:59:59 之后是第二遍的 01:00:03，真实只隔 4 秒，不该报“时间戳不连续”。"""
        e = A.Inst(self)
        self.use_tz('America/New_York')
        d = '2026-11-01'
        lines = [d + ' 00:59:59,000 INFO a1', d + ' 01:00:01,000 INFO b1', d + ' 01:30:00,000 INFO a2',
                 d + ' 01:59:59,000 INFO a3', d + ' 01:00:03,000 INFO b3', d + ' 01:45:00,000 INFO b2',
                 d + ' 03:00:00,000 ERROR e']
        lines += [d + ' %02d:00:00,000 INFO tick' % h for h in range(4, 24)]
        self.log(e, lines)
        with unittest.mock.patch('time.time', return_value=self.local(d + ' 23:00:00')):
            out = e.t.diag_text('--errors --days 2')
        self.assertIn('服务异常 1 类、1 次', out, out)
        self.assertNotIn('时间戳不连续', out, '回拨那一刻真实只隔 4 秒，却报了断档：\n%s' % out)

    @unittest.skipUnless(os.path.exists('/usr/share/zoneinfo/America/New_York'), '机器上没有纽约时区数据')
    def test_spring_forward_hour_is_not_a_break(self):
        """夏令时拨快那一天：01:59:59 之后是 03:00:01，真实只隔 2 秒，不该报断档（这一条现在是过的，留着当回归）。"""
        e = A.Inst(self)
        self.use_tz('America/New_York')
        d = '2026-03-08'
        lines = [d + ' 01:59:59,000 INFO a', d + ' 03:00:01,000 INFO b', d + ' 05:00:00,000 ERROR e']
        lines += [d + ' %02d:00:00,000 INFO tick' % h for h in range(6, 24)]
        self.log(e, lines)
        with unittest.mock.patch('time.time', return_value=self.local(d + ' 23:00:00')):
            out = e.t.diag_text('--errors --days 2')
        self.assertIn('服务异常 1 类、1 次', out, out)
        self.assertNotIn('时间戳不连续', out, out)

    def test_cross_year_window_shows_year_and_keeps_order(self):
        """窗口跨年（现在定在 2026-01-02）：日期带上年份，先后、启动后的次数、当时版本都对。"""
        e = A.Inst(self)
        self.use_tz('UTC')
        lines = ['2025-12-30 10:00:00,000 INFO bridge started: 测试助理 v5.9.0 (live)', '2025-12-30 10:05:00,000 ERROR a']
        t = self.local('2025-12-30 11:00:00')
        end = self.local('2026-01-01 07:00:00')
        while t <= end:
            lines.append(time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t)) + ',000 INFO tick')
            t += 3600
        lines += ['2026-01-01 08:00:00,000 INFO bridge started: 测试助理 v6.0.0 (live)', '2026-01-01 09:00:00,000 ERROR a']
        self.log(e, lines)
        with unittest.mock.patch('time.time', return_value=self.local('2026-01-02 10:00:00')):
            out = e.t.diag_text('--errors --versions')
        for want in ('近 7 天服务异常 1 类、2 次。窗口内经过 2 个版本、2 次启动。',
                     '这次启动（2026-01-01 08:00，6.0.0）以后又出现 1 类、1 次。',
                     '2025-12-30 1 次、2026-01-01 1 次', '最后一次 2026-01-01 09:00，当时是 6.0.0',
                     '5.9.0（启动 2025-12-30 10:00）、6.0.0（启动 2026-01-01 08:00）'):
            self.assertIn(want, out, '跨年窗口缺 %r：\n%s' % (want, out))
        self.assertNotIn('时间戳不连续', out, out)

    def test_en_detail_missing_uses_singular(self):
        """英文界面只有一类时写“there are 1 type”，单复数错。"""
        e = A.Inst(self, cfg_patch=lambda c: c.update(language='en'))
        self.log(e, [ts(600) + ' ERROR only one'])
        out = e.t.diag_text('--errors --detail 5')
        self.assertIn('There is no type number 5', out, out)
        self.assertNotIn('there are 1 type ', out, '英文单复数：%s' % out.split('\n')[-1])


@unittest.skipUnless(shutil.which('bwrap'), '机器上没有 bwrap')
class ScopedDiagLockReplayTest(Box):
    """带范围成员在真沙箱里改 tasks_diag.py 应被拦（实例锁定清单）。ctl 造不出真沙箱，用 Box。"""

    def test_scoped_member_cannot_modify_tasks_diag(self):
        self.serve()
        target = self.e.inst / 'tasks_diag.py'
        before = target.read_bytes() if target.exists() else b''
        # 沙箱里写实例代码文件：scope_guard / 沙箱只读应拦下（返回非 0 或文件未变）
        r = self.box(f"echo hacked >> {target} && echo WRITE-OK", timeout=30)
        changed = target.read_bytes() != before
        self.assertFalse(changed and r.returncode == 0, '带范围成员在真沙箱改 tasks_diag.py 应被拦，实际写进去了 rc=%s out=%s err=%s' % (r.returncode, r.stdout, r.stderr))
        self.assertFalse(changed, 'tasks_diag.py 不应被改动，rc=%s out=%s err=%s' % (r.returncode, r.stdout, r.stderr))

    def test_tasks_diag_in_locked_list_and_scaffold(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('scm', Path(__file__).resolve().parents[1] / 'scripts/scaffold_manifest.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        self.assertIn('tasks_diag.py', m.CODE)
        text = (Path(__file__).resolve().parents[1] / 'scripts/scaffold.py').read_text(encoding='utf-8')
        self.assertIn('tasks_diag.py', text)
        self.assertTrue((self.e.inst / 'tasks_diag.py').exists(), '实例里应有 tasks_diag.py')


if __name__ == '__main__':
    unittest.main()
