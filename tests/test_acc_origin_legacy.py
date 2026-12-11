"""验收回放（任务来源缺字段）：老任务记录的来源缺 chat_id（有 message_id、没有会话键）、挂在临时成员名下、刚做完待回报，
上级那一轮不在跑时，巡检那一拍不能抛 KeyError，这件任务的回报不能一直卡着。

Input:  临时实例（tests/test_accept_flow.py 的夹具，假模型、假 IM，不连真服务）
Output: 无（断言）
Pos:    tests/test_acc_origin_legacy.py，验收人写的回放测试；2026-12-11 验收 acc/acc-origin 时照实测步骤写的

做法照 .agents/skills/verify-yonty-bot 的操作：主人私聊派活 → 主负责人派下去 → 跑完交回；然后往 state/tasks 里放一份老记录
（以跑完的那件为模板，只改来源、编号），推一拍。"""
import json
import os
import shutil
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


def legacy_copy(e, tpl, n, origin):
    """以跑完的任务 tpl 为模板放一份老记录：同样的两件事件（开工、完成），开工已经回报过（posted 1），完成还没回报。"""
    base = e.inst / 'state' / 'tasks'
    d = base / str(n)
    d.mkdir(exist_ok=True)
    for f in ('scope.json', 'events.jsonl'):
        if (base / str(tpl['id']) / f).exists(): shutil.copy(base / str(tpl['id']) / f, d / f)
    t = dict(tpl, id=n, num=n, origin=origin, status='done', posted=1, title='老任务：来源缺 chat_id',
             created=time.time() - 3600, finished=time.time() - 300)
    t.pop('dispatched_by', None)   # 老记录没有“谁派的”这一栏
    (d / 'task.json').write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding='utf-8')
    return t


class TestAccOriginLegacy(unittest.TestCase):

    def test_report_goes_out_when_origin_lacks_chat_id(self):
        e = A.Inst(self)
        e.respond = lambda prompt, env, cmd: '[转交] proj 做'   # 主控：转交给项目主负责人
        e.lead_script.append('[派活]\n仓库: %s\n标题: 写一页文档\n角色: 开发\n验证: true\n任务书:\n写一页文档，验证用 true 跑过就算成。\n[/派活]' % e.repo)
        e.b.dispatch(e.ev('帮我写一页文档'))
        e.drain()
        if e.lead_script:
            e.wake_lead()
            e.drain()
        for _ in range(3):
            e.b.delivery_tick()
            e.drain()
        plan = next(t for t in e.t.all_tasks() if (t.get('member') or '').startswith('临时') and t['status'] == 'running')
        e.t.run(plan['id'])
        e.drain()
        old = legacy_copy(e, e.t.load(plan['id']), 50, {'channel': 'feishu', 'chat_type': 'p2p', 'message_id': 'om_old'})

        try:
            e.b.task_tick()
        except KeyError as ex:
            self.fail(f'巡检那一拍抛了 KeyError({ex})：来源缺 chat_id 的老任务让整拍中断，回报一直卡着')
        e.drain()
        self.assertEqual(e.t.load(old['id']).get('posted'), 2, '老任务的完成回报没交出去（posted 还停在 1）')

    def test_unregistered_channel_report_goes_out_without_keyerror(self):
        """来源渠道写成没登记的词的老记录（chat_id、message_id 都在）：回报也要交出去，日志里不留 KeyError；
        同一拍里来源彻底坏掉（写成列表）的另一件照跑。2026-12-11 实测：巡检把 (任务, 事件) 记进“回报中”以后才算会话键，
        渠道对象查不到抛 KeyError，之后每一拍都当它还在回报里跳过，这件的回报永远卡着。"""
        e = A.Inst(self)
        e.respond = lambda prompt, env, cmd: '[转交] proj 做'
        e.lead_script.append('[派活]\n仓库: %s\n标题: 写一页文档\n角色: 开发\n验证: true\n任务书:\n写一页文档，验证用 true 跑过就算成。\n[/派活]' % e.repo)
        e.b.dispatch(e.ev('帮我写一页文档'))
        e.drain()
        if e.lead_script:
            e.wake_lead()
            e.drain()
        for _ in range(3):
            e.b.delivery_tick()
            e.drain()
        plan = next(t for t in e.t.all_tasks() if (t.get('member') or '').startswith('临时') and t['status'] == 'running')
        e.t.run(plan['id'])
        e.drain()
        gone = legacy_copy(e, e.t.load(plan['id']), 51, {'channel': 'nope', 'chat_type': 'p2p', 'chat_id': 'oc_p', 'message_id': 'om_old51'})
        gone['title'] = '老任务：来源渠道没登记'
        (e.inst / 'state' / 'tasks' / '51' / 'task.json').write_text(json.dumps(gone, ensure_ascii=False, indent=1), encoding='utf-8')
        broken = legacy_copy(e, e.t.load(plan['id']), 52, ['bad'])

        with self.assertNoLogs(level='ERROR'):
            for _ in range(3):
                e.b.task_tick()
                e.drain()
        self.assertTrue(any('proj#51 完成' in str(s) for s in e.sent), '来源渠道没登记的老任务，完成回报一处都没发（主人私聊也没收到）')
        self.assertTrue(any('proj#52 完成' in str(s) for s in e.sent), '同一拍里来源写成列表的另一件任务没发出去（被连累了）')
        self.assertEqual(e.t.load(gone['id']).get('posted'), 2, '来源渠道没登记的老任务回报卡着（posted 还停在 1）')

    def test_group_record_without_chat_type_is_not_read_as_owner_private(self):
        """主人在群里派的老任务：来源有群的 chat_id、没有会话键，chat_type 这一栏整个没有（线上缺字段的那种）。读的时候不能按私聊补——
        私聊意味着主人私聊才有的写法和东西。这条卡住看得见的一半：群里的完成通知要带 @派活人，不能按私聊的写法发。
        2026-12-11 用 verify ctl 起临时实例还看到另一半（这个夹具里没再现，见 _tmp/evidence/r3-extra2-*）：完成通知末尾
        “要在终端接手：cd 工作树 && claude --resume 会话号”那行跟着发进了群。空串、认不出的词都按群补，整栏没有也该一样。"""
        e = A.Inst(self)
        said = []
        e.respond = lambda prompt, env, cmd: '[转交] proj 做' if not said.append(1) else '收到'   # 第一轮转交；回报那轮主控回一句普通话
        e.lead_script.append('[派活]\n仓库: %s\n标题: 写一页文档\n角色: 开发\n验证: true\n任务书:\n写一页文档，验证用 true 跑过就算成。\n[/派活]' % e.repo)
        e.b.dispatch(e.ev('帮我写一页文档'))
        e.drain()
        if e.lead_script:
            e.wake_lead()
            e.drain()
        for _ in range(3):
            e.b.delivery_tick()
            e.drain()
        plan = next(t for t in e.t.all_tasks() if (t.get('member') or '').startswith('临时') and t['status'] == 'running')
        e.t.run(plan['id'])
        e.drain()
        old = legacy_copy(e, e.t.load(plan['id']), 53, {'channel': 'feishu', 'chat_id': 'oc_g', 'message_id': 'om_old53'})
        old['title'] = '老任务：主人在群里派的活，来源缺 chat_type'
        old['requester'] = {'channel': 'feishu', 'id': A.OWNER, 'name': '小王', 'owner': True}
        (e.inst / 'state' / 'tasks' / '53' / 'task.json').write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding='utf-8')

        with self.assertNoLogs(level='ERROR'):
            e.b.task_tick()
        e.drain()
        self.assertEqual(e.t.load(old['id']).get('posted'), 2, '老任务的完成回报没交出去（posted 还停在 1）')
        self.assertFalse(any('要在终端接手' in str(s) for s in e.sent),
                         '主人在群里派的活被当成主人私聊的：完成通知把“要在终端接手”（工作树路径、智能体会话号）那行发进了群')
        self.assertTrue(any('proj#53 完成' in str(s) and '<at ' in str(s) for s in e.sent), '群里的完成通知没带 @派活人，按私聊的写法发了')


if __name__ == '__main__':
    unittest.main()
