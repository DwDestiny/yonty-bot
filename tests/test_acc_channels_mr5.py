"""渠道层 MR5（服务自己发起的话不写死渠道；只飞书有的功能写成渠道扩展）验收：只按 contract.frozen.md §4“验收用的公开入口”和 MR5 第 1–7 条写，不看实现。

Input:  test_accept_flow.Inst 的临时实例；只开企微的实例把 lark-cli、企微网关 stdin / wecom-cli、systemd-run 都换成假的；
        “与迁移前相同”的行为在主干（MR4 合并后，2bac7be）上先录下
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；先于实现写，写的时候在主干上 1 条红 8 条绿；不联网，不连 IM，不起真 lark-cli，不跑真 Claude
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
from test_acc_channels_mr2 import Outbound, both_channels, wecom_only  # noqa: E402

OWNER, MATE = A.OWNER, A.MATE
WOWNER = 'boss'
APP = Path(__file__).resolve().parents[1] / 'app'


def neither_channel(cfg):
    cfg['channels']['feishu']['enabled'] = False
    cfg['channels']['wecom']['enabled'] = False


def wecom_only_standalone(cfg):
    """只有企微的实例：连飞书主人 ID 也不配，接近真实单渠道安装。"""
    wecom_only(cfg)
    cfg.pop('owner_open_id', None)
    cfg.pop('bot_open_id', None)


def wecom_only_all_feishu_extras_on(cfg):
    """只开企微，但把只飞书有的几样配置全打开：启动时不许因为配置在就把飞书线程拉起来。"""
    wecom_only_standalone(cfg)
    cfg['ambient']['enabled'] = True
    cfg['feishu_tasks'] = {'enabled': True}
    cfg['channels']['feishu']['cards'] = True


class OwnerDefaultTest(TB.ProductThreadsCase):
    """MR5 第 1 条：主人的默认渠道。【E1】"""

    def test_owner_default_matrix(self):
        cases = [
            ('只开飞书', None, 'feishu'),
            ('只开企微', wecom_only, 'wecom'),
            ('都开', both_channels, 'feishu'),
            ('都没开', neither_channel, 'wecom'),
        ]
        for label, patch, want in cases:
            with self.subTest(label=label):
                e = A.Inst(self, cfg_patch=patch if patch is not neither_channel else wecom_only, lead=False)
                if patch is neither_channel:
                    e.b.FEISHU_ON = False; e.b.WECOM = False   # scaffold 不许两个渠道都关；把运行态调成“都没开”来核对登记表的兜底
                self.assertEqual(e.b.channels.owner_default(), want)


class OwnerInitiatedTest(TB.ProductThreadsCase):
    """MR5 第 2、3 条：服务主动告诉主人的话走主人默认渠道；来源缺省仍是飞书。【E1、E5、E6、E11】"""

    def box(self):
        return Outbound(self, cfg_patch=wecom_only)

    def gateway_json(self, h):
        return [json.loads(x) for x in h.gateway.lines]

    def test_owner_notice_cost_warning_and_perm_timeout_reach_the_wecom_owner(self):
        h = self.box()

        # 要主人亲自办的任务通知：经 E11 的 task_tick 直接私聊主人。
        t = h.task(channel='wecom', owner=False, status='running')
        h.t.event(t['id'], 'notice', 'OWNER-NOTICE-MARK', owner=True)
        h.clear()
        h.b.task_tick()
        sent = self.gateway_json(h)
        self.assertTrue([x for x in sent if x.get('op') == 'send' and x.get('chatid') == WOWNER and 'OWNER-NOTICE-MARK' in x.get('content', '')],
                        '任务通知要发到企微主人的私聊：' + repr(sent))

        # 方案花费预警：task_tick 里的 plan_watch 到线后主动告诉主人。
        h.b.team.save_plan('proj', '整改', '版本: 1.0\n## 预算\n30\n任务:\n- 甲 | src/a |\n- 乙 | src/b |\n', h.t, h.b.TEAM)
        a = h.task(channel='wecom', status='done', plan='整改', title='甲', thing='甲')
        b = h.task(channel='wecom', status='running', plan='整改', title='乙', thing='乙')
        h.t.update(a['id'], cost=20)
        h.b.task_tick()   # 第一次只记现状
        h.clear()
        h.t.update(b['id'], cost=11)
        h.b.plan_watched[0] = 0   # plan_watch 自己每 5 分钟只跑一次；这场测试直接推进到下一拍
        h.b.task_tick()
        sent = self.gateway_json(h)
        self.assertTrue([x for x in sent if x.get('chatid') == WOWNER and '整改' in x.get('content', '') and '预警线' in x.get('content', '')],
                        '花费预警要发到企微主人的私聊：' + repr(sent))

        # 权限请求超时后的补批提示：文字发的请求，超时另发一条给主人。
        tk, P = h.t._me(), h.t._mod('perms')
        task = h.task(channel='wecom', status='pending', title='办证书')
        st, pid = P.ask(tk, '改配置', '同事想改配置', ['要不要批'], {'type': 'task', 'ref': str(task['id'])},
                        subject='主控', can_always=False, channel='wecom', ttl_s=1)
        self.assertEqual(st, 'pending')
        with P._lock(tk):
            d = P.load(tk)
            for x in d['reqs']:
                if x['id'] == pid: x['ts'] = time.time() - 3
            P.save(tk, d)
        h.clear()
        h.b.perm_tick()
        sent = self.gateway_json(h)
        self.assertTrue([x for x in sent if x.get('chatid') == WOWNER and '超时没人定，自动拒绝并挂起' in x.get('content', '') and f'/allow {pid}' in x.get('content', '')],
                        '权限超时补批提示要发到企微主人的私聊：' + repr(sent))

    def test_schedule_failure_alarm_reaches_the_wecom_owner(self):
        h = self.box()
        h.e.seed_lead()
        sd = h.e.inst / 'state' / 'schedules'
        sd.mkdir(parents=True, exist_ok=True)
        sc = {'id': 1, 'ref': 'proj#S1', 'project': 'proj', 'name': '看日志', 'title': '看日志', 'repo': str(h.e.repo),
              'brief': '看日志', 'when': '每 30 分钟', 'spec': {'kind': 'every', 'sec': 1800}, 'next': time.time() + 1800,
              'status': 'active', 'to': '主控', 'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {}},
              'created': time.time(), 'fails': 2, 'infra': 0, 'skips': 0, 'missing': 0, 'runs': 2}
        (sd / '1.json').write_text(json.dumps(sc, ensure_ascii=False), encoding='utf-8')
        t = h.task(channel='wecom', status='failed', schedule='proj#S1', title='定时运行')
        h.t.event(t['id'], 'failed', '结论：BLOCKED（SCHEDULE-FAIL-MARK）')
        h.clear()
        h.b.task_tick()
        sent = self.gateway_json(h)
        self.assertTrue([x for x in sent if x.get('chatid') == WOWNER and '定时任务 proj#S1' in x.get('content', '') and '连着失败 3 次' in x.get('content', '')],
                        '定时任务连续失败的告警要发到企微主人的私聊：' + repr(sent))

    def test_origin_and_schedule_defaults_remain_feishu_even_when_only_wecom_is_on(self):
        h = self.box()

        # 老任务里的 origin/requester 没有 channel：E6 仍按飞书来源发，不看飞书开没开。
        t = h.task(channel='wecom', message_id='om_legacy', chat='oc_legacy', key='p2p:oc_legacy')
        origin = dict(t['origin']); origin.pop('channel', None)
        requester = dict(t['requester']); requester.pop('channel', None)
        h.t.update(t['id'], origin=origin, requester=requester)
        t = h.t.load(t['id'])
        h.clear()
        h.b.task_say(t, 'LEGACY-DEFAULT-MARK', 'legacy1')
        self.assertTrue([c for c in h.lark_calls if '+messages-reply' in c[0] and c[1] == 'LEGACY-DEFAULT-MARK'],
                        'origin 缺省仍是飞书：按原消息引用回复：' + repr(h.lark_calls))
        self.assertEqual(h.gateway.lines, [], 'origin 缺省不能因为我们只开企微就改走企微')

        # 定时任务的创建者没有来源渠道：建出来的运行，requester 缺省仍是 feishu。
        h.e.seed_lead()
        sd = h.e.inst / 'state' / 'schedules'
        sd.mkdir(parents=True, exist_ok=True)
        sc = {'id': 2, 'ref': 'proj#S2', 'project': 'proj', 'name': '看日志', 'title': '看日志', 'repo': str(h.e.repo),
              'brief': '看日志', 'when': '每 30 分钟', 'spec': {'kind': 'every', 'sec': 1800}, 'next': time.time() - 1,
              'status': 'active', 'to': '主控', 'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {}},
              'created': time.time(), 'fails': 0, 'infra': 0, 'skips': 0, 'missing': 0, 'runs': 0}
        (sd / '2.json').write_text(json.dumps(sc, ensure_ascii=False), encoding='utf-8')
        (sd / '2').mkdir(exist_ok=True); (sd / '2' / 'scope.json').write_text(json.dumps({'schedule': 'proj#S2', 'read': [str(h.e.repo)], 'tools': ['Read']}), encoding='utf-8')   # 建定时任务时服务必写的范围文件
        alerts = h.b.sch.tick(h.t._me(), now=time.time())
        self.assertEqual(alerts, [], '这场定时运行应当开得起来：' + repr(alerts))
        runs = [x for x in h.t.all_tasks() if x.get('schedule') == 'proj#S2']
        self.assertEqual(len(runs), 1, '到点要建一次运行')
        self.assertEqual(runs[0]['requester'].get('channel'), 'feishu', '定时任务来源缺省仍是 feishu')


class SynthesizedMessageTest(TB.ProductThreadsCase):
    """MR5 第 4 条：合成消息的渠道是触发它的那个渠道。【E2、E9、E12】"""

    def test_button_command_synthesis_keeps_the_click_channel(self):
        e = A.Inst(self, cfg_patch=lambda cfg: cfg['channels'].__setitem__('fake', {'enabled': True, 'cards': True, 'owner_id': OWNER}), lead=False)
        b, fake = e.b, e.b.channels.get('fake')
        q = {'id': 'q-cmd', 'kind': 'cmd', 'title': '命令', 'body': [], 'tone': 'info',
             'options': [{'label': '帮助', 'value': {'cmd': '/help'}, 'kind': 'default'}], 'hint': ''}
        ans = fake.ask(q, {'user_id': OWNER})
        self.assertEqual(ans['how'], 'card')
        seen, orig = [], b.dispatch
        b.dispatch = lambda ev: (seen.append(dict(ev)), orig(ev))[1]
        self.addCleanup(setattr, b, 'dispatch', orig)
        click = fake.click(ans['mid'], 1, by=OWNER)
        e.drain()
        self.assertEqual(len(seen), 1, '点命令按钮要合成一条消息进 dispatch')
        self.assertEqual(seen[0]['channel'], 'fake')
        self.assertEqual(seen[0]['message_id'], 'card-' + click['event_id'])

    def test_upgrade_request_origin_keeps_the_channel_that_triggered_it(self):
        h = Outbound(self, cfg_patch=wecom_only)
        h.b.dispatch(h.ev(channel='wecom', text='/upgrade', mid='wx_upgrade'))
        h.drain()
        up = h.b.load(h.b.UPGRADE_FILE, {})
        self.assertEqual(up.get('status'), 'queued', '主人私聊里的 /upgrade 应当排上：' + repr(up))
        self.assertEqual((up.get('origin') or {}).get('channel'), 'wecom', '升级请求的来源渠道是触发它的企微')


class WecomOnlyStartupTest(TB.ProductThreadsCase):
    """MR5 第 5 条：只启用企微时，只飞书有的线程不起。【公开服务入口的启动日志和假传输录音】"""

    def test_wecom_only_instance_starts_only_the_wecom_channel(self):
        e = A.Inst(self, cfg_patch=wecom_only_all_feishu_extras_on, lead=False)
        started = e.inst / 'state' / 'started.json'
        if started.exists(): started.unlink()
        out = e.inst / 'state' / 'acc-mr5-start.out'
        err = e.inst / 'state' / 'acc-mr5-start.err'
        with out.open('w') as fo, err.open('w') as fe:
            p = subprocess.Popen([sys.executable, str(e.inst / 'bridge.py')], cwd=str(e.inst), env=e.clean_env(),
                                 stdin=subprocess.DEVNULL, stdout=fo, stderr=fe)
        try:
            deadline = time.time() + 25
            while time.time() < deadline and not started.exists() and p.poll() is None:
                time.sleep(0.1)
            self.assertTrue(started.exists(), '服务没在 25 秒内启动：' + err.read_text(encoding='utf-8', errors='replace')[-1000:])
        finally:
            if p.poll() is None:
                p.terminate()
                try: p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill(); p.wait(timeout=5)
        logp = e.inst / 'logs' / 'bridge.log'
        log = logp.read_text(encoding='utf-8', errors='replace') if logp.exists() else ''
        first = next((x for x in log.splitlines() if 'bridge started:' in x), '')
        self.assertIn('(wecom)', first, '启动日志里只应有企微一个渠道：' + repr(first))
        self.assertNotIn('feishu', first.rsplit('(', 1)[-1], '启动模式里不能有飞书')
        lark_log = e.logs['lark_cli']
        calls = lark_log.read_text(encoding='utf-8').splitlines() if lark_log.exists() else []
        self.assertEqual(calls, [], '飞书事件、卡片、菜单、任务同步线程都不该起；起了就会碰 lark-cli：' + repr(calls[:3]))


class WatchdogTest(TB.ProductThreadsCase):
    """MR5 第 6 条：定时任务看门狗提醒主人走渠道，不再默认飞书。【scheduler.py watchdog 的外部边界】"""

    def install_wecom_cli(self, e):
        """能回答 sessions list 的假 wecom-cli：独立看门狗要能查到和主人的单聊并发出 markdown。"""
        script = r'''#!/usr/bin/env python3
import json, os, sys
log = os.environ.get('FAKE_LOG_wecom_cli')   # 夹具按程序名导出 FAKE_LOG_<名字，- 换 _>
if log:
    open(log, 'a').write(json.dumps({'argv': sys.argv[1:], 'stdin': sys.stdin.read() if not sys.stdin.isatty() else ''}, ensure_ascii=False) + '\n')
a = sys.argv[1:]
if a == ['message', 'aibot', 'sessions', 'list']:
    print(json.dumps({'sessions': [{'chat_id': 'boss', 'chat_name': '小王', 'chat_type': 'single', 'last_msg_time': '2026-12-08 12:00:00'}], 'sessions_count': 1}))
elif a[:3] == ['message', 'aibot', 'send']:
    print('{}')
elif a[:2] == ['identity', 'whoami']:
    print(json.dumps({'userid': 'boss'}))
else:
    print('{}')
'''
        f = e.wecom_exe   # npm 安装形态：PATH 里的 wecom-cli 是软链，换掉它指过去的那个程序
        f.write_text(script, encoding='utf-8'); f.chmod(0o755)

    def wecom_cli_calls(self, e):
        f = e.logs['wecom_cli']
        if not f.exists(): return []
        return [json.loads(x)['argv'] for x in f.read_text(encoding='utf-8').splitlines() if x.strip()]

    def test_wecom_only_watchdog_alerts_the_owner_without_lark_cli(self):
        e = A.Inst(self, cfg_patch=wecom_only_standalone, lead=False)
        self.install_wecom_cli(e)
        for p in (e.logs['wecom_cli'], e.logs['lark_cli']):
            if p.exists(): p.unlink()
        r = subprocess.run([sys.executable, str(e.inst / 'scheduler.py'), 'watchdog'], capture_output=True, text=True,
                           env=e.clean_env(), cwd=str(e.inst), stdin=subprocess.DEVNULL, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.wecom_cli_calls(e)
        sends = []
        for a in calls:
            if a[:3] == ['message', 'aibot', 'send'] and '--json' in a:
                try: sends.append(json.loads(a[a.index('--json') + 1]))
                except ValueError: pass
        self.assertTrue([x for x in sends if x.get('chat_id') == WOWNER and '没心跳' in ((x.get('markdown') or {}).get('content') or '')],
                        '没心跳的告警要发给企微主人；wecom-cli 调用：' + repr(calls))
        lark = e.logs['lark_cli']
        self.assertFalse(lark.exists() and lark.read_text(encoding='utf-8').strip(), '只开企微时一次也不能起 lark-cli')
        st = json.loads((e.inst / 'state' / 'watchdog.json').read_text(encoding='utf-8'))
        self.assertTrue(st['alerted'], '告警状态要记下，恢复时才说恢复')


class DependencyTest(TB.ProductThreadsCase):
    """MR5 第 7 条：依赖检查里 if: feishu 的步骤，飞书没开就不算缺。【tests/test_deps.py:35 同一行为】"""

    def test_lark_cli_is_missing_only_when_feishu_is_enabled(self):
        spec = importlib.util.spec_from_file_location('upg_acc_ch5_' + uuid.uuid4().hex[:8], APP / 'upgrade.py')
        u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)
        man = json.loads((APP / 'deps.json').read_text(encoding='utf-8'))
        none = lambda c: None
        off = {'channels': {'feishu': {'enabled': False}}}
        on = {'channels': {'feishu': {'enabled': True}}}
        self.assertNotIn('lark-cli', [r['cmd'] for r in u.missing_deps(man, off, none, 'linux')], '飞书没开，lark-cli 不算缺')
        self.assertIn('lark-cli', [r['cmd'] for r in u.missing_deps(man, on, none, 'linux')], '飞书开着，lark-cli 仍算缺')


if __name__ == '__main__':
    unittest.main()
