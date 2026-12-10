"""任务树 MR4（原件包：本地全文不轮转、云端内联带规矩、预算）验收：只按 contract.frozen.md §4.1“公开入口记号”、§4.6 MR4 第 1–16 句、§7 和文末主幕僚裁定写，不看实现。

Input:  test_accept_flow.Inst 的临时实例，开了假 IM（channels.fake.enabled=true）：主人的话只从 E12 进，主人收到了什么看假 IM 的 outbox；
        主控的台词（T2）经套接字交进这一轮的收件格、命令在这一轮里真的跑（照 test_ops_cmds.Harness）；成员在自己的任务里交的命令（T1、T3）
        是带 FCB_TASK_ID 的 tasks.py 子进程；任务开工走真的 tasks.py run <内部号>，第一条提示看假 agy 的调用记录（T8）；
        原件包读 state/tasks/<内部号>/need.txt，要字段就读同目录的 task.json
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；先于实现写；不联网，不连 IM，不起任何智能体

覆盖和不覆盖（都在各条的文件头句子后面点着）：
- 写了：句 1–8、10、12、13、14（本地和云端）、15；MR3 挪来的那半（/task move 以后，目标根下的节点开工时第一条提示里有这句）。
- 句 6 把 tasks.tree.session_residue_chars 配成 1000、原话写长，三件同线的活就把预算走完；默认的 6000 字要四件以上才到，不在验收里跑。
- 句 9（带范围的定时运行进沙箱）只写“任务自己的目录里有原件包、不带参数的 tasks.py need 打印全文”这半，并进句 5；沙箱本身这里不搭。
- 云端（T9）走实例自己的 run_cloud：取远端换成不联网的桩，起例程那一步交给夹具的假 claude（它报不出例程号，任务按失败收，只看落下来的 cloud-body.json）。
- 没写：句 11（Devin cloud，T10）、句 16（云端包带项目规矩，要另配 1500 字的常驻提示词、守则两节和工作流）和句 5 的云端那半。
  句 7 的方案正文那半由既有 CI 用例压着，这里只写工作流那半。
"""
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_acc_noclaude_chat as NC  # noqa: E402
from bases import OWNER  # noqa: E402
from test_team import block  # noqa: E402

CHAT = 'oc_p'
LEAD = '负责人'
S1 = '把登录改成手机号'
S2 = '重写价格表'
TITLE = '补 PRD 第 1、2 节'
TITLE2 = '整理英文官网'
ADD = '验证码改用阿里云'
ADD_LONG = '接口先只做发送验证码，登录页的错误提示全部改成中文，旧的账号密码入口都去掉'   # 比 60 字长：第 3 层只带开头 60 字
BRIEF_OLD = '任务书开头：把登录页的按钮挪到右上角，别动别的页。'
LONG_WORDS = '把登录改成手机号，' + '验证码走阿里云、错误提示用中文、旧的账号密码入口都去掉，' * 23   # 600 字上下：一件的提示头就过预算的一半
RECOVERY = '复工了，接着干'
SECRET = 'SECRET-MATERIAL-7f3a 这段授权内容不能扩散'
NEED_CLS = '需求'
RECOVERY_CLS = '恢复'
HEAD = '[来龙去脉]'
HEAD_CHARS = 2000          # tasks.tree.head_chars
RESIDUE_CHARS = 1000       # tasks.tree.session_residue_chars，这条验收里调小
PACK_LINE = re.compile(r'共 (\d+) 条：全文 (\d+) 条、截断 (\d+) 条、只列索引 (\d+) 条')
COMMAND_LINE = re.compile(r'命令：tasks\.py docs \S+')
CLOUD_CHARS = 4000         # tasks.tree.cloud_chars
CLOUD_RULES_CHARS = 2400   # tasks.tree.cloud_rules_chars
GH_REMOTE = 'https://github.com/acme/widgets.git'   # 只当远端地址用：取远端换成了不联网的桩
MATERIAL_CLS = '材料'
REPORT = '结论：上一份报告\n\n报告摘录开头 ' + '长' * 700 + ' 报告末尾不应全带'


def bash(cmd): return {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': cmd}}]}}


def last_json(r):
    """一条 tasks.py 命令的回执（标准输出最后一行）；不是 JSON 就把原话带回来。"""
    try: return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError): return {'ok': None, 'raw': (r.stdout + r.stderr).strip()[-300:]}


def prompt_text(row):
    """假 agy 的一条调用记录里的提示（两种调用形态各记在一个字段里）。"""
    s = row.get('prompt') or row.get('stdin') or ''
    try: return json.loads(s)['message']['content']
    except (ValueError, KeyError, TypeError): return s


def cloud_text(body):
    """cloud-body.json 里那份提示：例程事件里的第一条用户消息；结构变了就取整份文件里最长的一段文字。"""
    try: return body['job_config']['ccr']['events'][0]['data']['message']['content']
    except (KeyError, IndexError, TypeError):
        out = []
        def walk(x):
            if isinstance(x, str): out.append(x)
            elif isinstance(x, dict): [walk(v) for v in x.values()]
            elif isinstance(x, list): [walk(v) for v in x]
        walk(body)
        return max(out, key=len) if out else ''


class Base(NC.Base):
    """没装 Claude 那份验收的底座（临时实例、假 agy）加假 IM。造场景用夹具和实例自己的任务模块；断言只经 E3、E12、T1、T3、T5、T8 和任务记录。"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['channels']['fake'] = {'enabled': True, 'cards': True, 'owner_id': OWNER}

    def setUp(self):
        super().setUp()
        self.fake = self.b.channels.get("fake")
        self.outs = []

    def receive(self, text, mid=None, **kw):
        """从假 IM 发一句（E12）。默认是主人在私聊发；测同事时显式传 sender。"""
        kw.setdefault('sender', OWNER); kw.setdefault('chat', CHAT); kw.setdefault('chat_type', 'p2p')
        if mid: kw['message_id'] = mid
        msg = self.fake.receive(text, **kw); self.e.drain()
        return msg

    def ask(self, text, **kw):
        """发一句（E12），返回这以后假 IM 里 bot 发出的话（“在想”不算）。"""
        n = len(self.fake.outbox())
        self.receive(text, **kw)
        return '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n:] if r.get('op') not in ('thinking_on', 'thinking_off'))

    def script(self, turns):
        """主控每一轮的台词：[(回复, [(参数, 标准输入)…])]，命令在这一轮里真的跑（E3）。turns 是清单，后面还能往上添；返回它。"""
        srv = self.b.ident_start()
        self.addCleanup(lambda: (srv.shutdown(socket.SHUT_RDWR) if sys.platform.startswith('linux') else None, srv.close()))
        self.addCleanup(self.b.ungrant, os.getpid()); self.b.BOX_WAIT = 0.5
        def stream(cmd, prompt, env, on_extra=None, feed=None, cwd=None):
            self.e.streams.append({'cmd': list(cmd), 'prompt': prompt})
            text = self.e.do_marks(self.e.respond(prompt, env, cmd), env)
            return {'result': text, 'session_id': 's-acc', 'usage': {}, 'total_cost_usd': 0}, text, 0, ''
        def respond(prompt, env, cmd):
            text, calls = (turns.pop(0) if turns else ('[不回]', []))[:2]
            tok = env.get('FCB_BOX')
            if calls:
                self.b.grant(os.getpid(), {'key': 'x', 'box': tok})
                self.b.box_expect(tok, bash(' && '.join('python3 tasks.py ' + ' '.join(shlex.quote(x) for x in a) for a, _ in calls)))
                for a, s in calls:
                    self.outs.append(subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *a], input=s, capture_output=True, text=True,
                                                    env=self.e.clean_env(), timeout=60))
                self.b.ungrant(os.getpid())
            return text
        self.e.respond = respond
        self.b.stream_claude = stream
        return turns

    def records(self):
        """实例里每条任务记录（state/tasks/<内部号>/task.json），按内部号。"""
        return {int(p.parent.name): json.loads(p.read_text(encoding='utf-8'))
                for p in sorted((self.e.inst / 'state' / 'tasks').glob('*/task.json'))}

    def inbox(self, tid):
        p = self.e.inst / 'state' / 'tasks' / str(tid) / 'inbox.jsonl'
        return [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def roots(self): return [t for t in self.records().values() if t.get('kind') == '需求']
    def kids(self, rid): return [t for t in self.records().values() if (t.get('tree') or {}).get('parent') == rid]

    def one_root(self):
        rs = self.roots()
        self.assertEqual(len(rs), 1, f'要正好建成一件需求根（kind=需求）：{rs!r}')
        return rs[0]

    def ref(self, task):
        return self.t.ref(self.records()[task['id']])

    def as_task(self, tid, *args, input=''):
        """成员在自己的任务里交一条命令（T1、T3）。返回 CompletedProcess。"""
        self.b.grant(os.getpid(), {'task': tid})
        try:
            return subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *args], input=input, capture_output=True, text=True,
                                  env=self.e.clean_env(FCB_TASK_ID=tid), cwd=str(self.e.inst), timeout=60)
        finally: self.b.ungrant(os.getpid())

    def handoff_root(self, mid='om_need1', text=S1, title=TITLE, extra=(), memo=''):
        """主控交 handoff --to 负责人（T2），主人那句从假 IM 进。返回 (根, 根下的第一件工作节点)。"""
        self.script([('好', [(['handoff', '--to', LEAD, *extra, '--title', title], memo)])])
        self.receive(text, mid=mid)
        root = self.one_root(); kids = self.kids(root['id'])
        self.assertEqual(len(kids), 1, f'根下要正好有一件工作节点：{kids!r}')
        return root, kids[0]

    def handoff_pair(self):
        """两件已经存在的并行需求：都经 handoff --need new 建，返回 [(根, 第一件工作节点)]。"""
        turns = self.script([])
        turns.append(('好', [(['handoff', '--to', LEAD, '--need', 'new', '--title', TITLE], '')]))
        self.receive(S1, mid='om_pair1')
        turns.append(('好', [(['handoff', '--to', LEAD, '--need', 'new', '--title', TITLE2], '')]))
        self.receive(S2, mid='om_pair2')
        rs = sorted(self.roots(), key=lambda x: x['id'])
        self.assertEqual(len(rs), 2, f'要正好有两件根：{rs!r}')
        return [(r, self.kids(r['id'])[0]) for r in rs]

    def child(self, parent, title='子任务', status='approved', member=LEAD, **kw):
        """挂在 parent 下的一个任务节点（造树用）。"""
        return self.e.task(title=title, status=status, member=member, thing=kw.pop('thing', f'成员-{member}'), tree={'parent': parent['id']}, **kw)

    def finish(self, task, report='结论：验证码方案已定\n\n正文第一段'):
        """把一个节点造成已结束，并留下一份完成报告。返回结束后的记录。"""
        when = time.time()
        self.t.update(task['id'], status='done', finished=when, updated=when, _force=True, _touch=False)
        self.t.event(task['id'], 'done', report, body=report)
        return self.records()[task['id']]

    def start(self, task):
        self.t.update(task['id'], status='running', turn=(task.get('turn') or 0) or 1, launched=time.time(), _force=True)
        return self.records()[task['id']]

    def origins(self, root):
        return ((self.records()[root['id']].get('need') or {}).get('origin') or [])

    def origin_row(self, root, text):
        return [x for x in self.origins(root) if x.get('text') == text]

    def append_origin(self, root, text, idem):
        """造场景：根上已经归属了一条主人原话（超预算的场景按约定 5.2 直写记录）。"""
        src = {'channel': 'fake', 'chat_id': CHAT, 'message_id': idem}
        self.t.append_need_origin(self.records()[root['id']], text, src, idem)
        return self.origin_row(root, text)[-1]

    # ---- 开工、第一条提示、原件包 ----
    def agy(self):
        """装上假 agy 并定成任务缺省的智能体；它记下的调用就是 T8。"""
        self.install('agy'); self.ready('agy')

    def prompts(self, task):
        """假 agy 的调用记录里这件任务的第一条提示（T8）：提示开头是 [长任务 短名#N]。返回 [(调用记录, 提示)]。"""
        ref = self.ref(task); out = []
        for x in self.runs('agy'):
            s = prompt_text(x)
            if f'[长任务 {ref}]' in s[:200]: out.append((x, s))
        return out

    def start_prompt(self, task):
        """让这个节点真的开工：任务循环把它放出去，再 tasks.py run 跑这一轮。返回 (调用记录, 第一条提示)。"""
        for _ in range(4):
            self.e.tick()
            if self.records()[task['id']].get('status') == 'running': break
        self.assertEqual(self.records()[task['id']].get('status'), 'running', f'{self.ref(task)} 要先被任务循环放出去：{self.records()!r}')
        r = self.e.cli('run', str(task['id']))
        self.assertEqual(r.returncode, 0, f'tasks.py run {self.ref(task)} 要跑得成：' + (r.stdout + r.stderr)[-400:])
        rows = self.prompts(task)
        self.assertTrue(rows, f'假 agy 要收到 {self.ref(task)} 的第一条提示：{self.runs("agy")!r}')
        return rows[0]

    def block(self, prompt):
        """第一条提示里的 [来龙去脉] 块：从标记起，到下一行“仓库：”“任务书：”或第一个空行止；没有这一块回空串。"""
        i = prompt.find(HEAD)
        if i < 0: return ''
        ends = [j for j in (prompt.find('\n\n', i), prompt.find('\n仓库：', i), prompt.find('\n任务书：', i)) if j > i]
        return prompt[i:min(ends)] if ends else prompt[i:]

    def need_file(self, task):
        """任务自己目录里的原件包（state/tasks/<内部号>/need.txt）；没有回 None。"""
        p = self.e.inst / 'state' / 'tasks' / str(task['id']) / 'need.txt'
        return p.read_text(encoding='utf-8') if p.exists() else None

    def own_need(self, task):
        """任务自己不带参数的 tasks.py need（T3），返回标准输出全文。真跑完的节点先造场景切回在跑（只认在跑的任务）。"""
        self.t.update(task['id'], status='running', _force=True)
        r = self.as_task(task['id'], 'need')
        rc = last_json(r)
        return r.stdout + '\n' + str(rc.get('msg') or '')

    def need_text(self, as_tid, ref):
        """树外一件在跑的任务交 tasks.py need 短名#N（T3）：那个节点的全貌。"""
        r = self.as_task(as_tid, 'need', ref)
        rc = last_json(r)
        self.assertEqual((r.returncode, rc.get('ok')), (0, True), 'tasks.py need 要办得成：' + (r.stdout + r.stderr)[-500:])
        return str(rc.get('msg') or '')

    def grant_material(self, tid, content=SECRET):
        """任务用 tasks.py grant 申请读一份材料，主人批了：内容进这个任务的收件箱。"""
        path = self.e.work / 'secret' / 'material.txt'
        path.write_text(content + '\n', encoding='utf-8')
        r = self.as_task(tid, 'grant', '--read', str(path), '--why', '验收要看这份材料')
        rc = last_json(r)
        self.assertTrue(rc.get('ok'), f'tasks.py grant 要先收得下：{rc!r}；{(r.stdout + r.stderr)[-300:]}')
        self.ask('/approve g1')
        self.assertTrue(any(content in x.get('text', '') for x in self.inbox(tid)), f'批了以后材料要进这个任务的收件箱：{self.inbox(tid)!r}')

    def leak_pieces(self):
        """授权材料的首、中、尾三段：输出里不许出现任何一段。"""
        return (SECRET[:18], SECRET[len(SECRET) // 2:len(SECRET) // 2 + 18], SECRET[-18:], '[读权限', RECOVERY)


class HeadBlockTest(Base):
    """句 1–3：本地提示头。【E12、E3、T8、T3】"""

    def test_second_layer_start_prompt_has_the_context_block_with_root_and_owner_words(self):
        """句 1：根下第 2 层的任务开工：第一条提示里有一块以 [来龙去脉] 开头的文字，里面有根的编号和目标、主人原话的逐字全文、“全文 tasks.py need”。"""
        self.agy()
        root, node = self.handoff_root()
        _row, prompt = self.start_prompt(node)
        head = self.block(prompt)
        self.assertTrue(head, f'第一条提示里要有一块 {HEAD}：' + prompt[:800])
        self.assertIn(self.t.ref(root), head, '根的编号')
        self.assertIn(TITLE, head, '根的目标')
        self.assertIn(S1, head, '主人原话的逐字全文')
        self.assertIn('全文 tasks.py need', head)
        self.assertLessEqual(len(head), HEAD_CHARS, '本地块不超过 2000 字')

    def test_third_layer_start_prompt_lists_the_upper_addition_number_speaker_and_head(self):
        """句 2：第 3 层的任务开工：同一块里还列着它上级那条追加的编号、哪件上级的、谁说的、开头 60 字。"""
        self.agy()
        root, node = self.handoff_root()
        _head, outs = self.e.as_lead(block(self.e.repo, '改验证码', plan=''))   # 负责人在它这一轮里派一件：第 3 层
        self.assertTrue(outs and outs[0].get('ok'), f'负责人要派得成：{outs!r}')
        kid, = [t for t in self.records().values() if t.get('title') == '改验证码']
        self.assertEqual((kid.get('tree') or {}).get('parent'), node['id'], '前提：第 3 层挂在第一件工作节点下')
        node = self.start(node)
        self.ask(f'{self.t.ref(node)} {ADD_LONG}', mid='om_add_upper')
        adds = [x for x in (self.records()[node['id']].get('adds') or []) if x.get('text') == ADD_LONG]
        self.assertEqual(len(adds), 1, f'前提：追加记在上级节点的 adds 里：{self.records()[node["id"]].get("adds")!r}')
        node = self.finish(node)
        _row, prompt = self.start_prompt(kid)
        head = self.block(prompt)
        self.assertTrue(head, f'第 3 层的第一条提示里也要有 {HEAD}：' + prompt[:800])
        line, = [l for l in head.splitlines() if ADD_LONG[:30] in l]
        self.assertIn(f'i{adds[0]["n"]}', line, '追加的编号')
        self.assertIn(self.t.ref(node), line, '哪件上级的追加')
        self.assertIn(ADD_LONG[:60], line, '开头 60 字')
        self.assertTrue('小王' in line or '主人' in line, '谁说的：' + line)
        self.assertLessEqual(len(head), HEAD_CHARS, '本地块不超过 2000 字')

    def test_many_owner_words_keep_the_first_full_fold_far_ones_into_index_rows_and_need_is_full(self):
        """句 3：主人的原话合计超过 800 字：块里第一条给全，最近的接着给，再远的折成索引行，末行写着“共 N 条：全文 a 条、截断 b 条、只列索引 c 条”；
        任务自己的目录里有 need.txt，不带参数的 tasks.py need 打印它，不截。"""
        self.agy()
        root, node = self.handoff_root()
        texts = [S1] + [f'第{i + 2}句' + '乙' * 76 for i in range(40)]
        for i, x in enumerate(texts[1:]): self.append_origin(root, x, f'om_bulk{i}')
        self.assertGreater(sum(len(x) for x in texts), 800, '前提：原话合计超过 800 字')
        _row, prompt = self.start_prompt(node)
        head = self.block(prompt)
        self.assertIn(S1, head, '第一条给全')
        self.assertIn(texts[-1], head, '最近的接着给')
        self.assertNotIn(texts[1], head, '最远的那条不给全文')
        folded = [x for x in texts[1:] if x not in head and x[:40] in head]
        self.assertTrue(folded, f'再远的折成索引行（头 40 字还在）：{head[-600:]!r}')
        self.assertLessEqual(len(head), HEAD_CHARS, '本地块不超过 2000 字')
        m = PACK_LINE.search(head)
        self.assertTrue(m, '末行写明装了多少条：' + head[-300:])
        n, full, cut, index = map(int, m.groups())
        self.assertEqual(n, len(texts), '共 N 条')
        self.assertEqual(full + cut + index, n, '全文、截断、只列索引三类加起来是全部')
        self.assertGreaterEqual(full, 2, '第一条和最近的几条是全文')
        self.assertGreaterEqual(index, 1, '有只列索引的')
        body = self.need_file(node)
        self.assertTrue(body, f'任务自己的目录里要有 need.txt：{sorted(p.name for p in (self.e.inst / "state" / "tasks" / str(node["id"])).iterdir())!r}')
        for x in texts: self.assertIn(x, body, 'need.txt 不截：' + x[:8])
        out = self.own_need(node)
        for x in texts: self.assertIn(x, out, '不带参数的 tasks.py need 打印全文：' + x[:8])


class HeadOffTest(Base):
    """句 4 后半：tasks.tree.head_chars 配成 0。【T8】"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['tasks'].setdefault('tree', {})['head_chars'] = 0

    def test_zero_head_chars_removes_the_block_from_the_start_prompt(self):
        """句 4 后半：配置成 0 就不带这一块。"""
        self.agy()
        _root, node = self.handoff_root()
        _row, prompt = self.start_prompt(node)
        self.assertNotIn(HEAD, prompt, 'head_chars 是 0：第一条提示里不带这一块')


class FullTextTest(Base):
    """句 5、9：全文不轮转；任务自己的 need。【T3、T8】"""

    def test_hundred_origins_and_eighty_adds_are_all_in_need_txt_while_the_head_stays_small(self):
        """句 5（本地部分）、句 9 的目录那半：直写根的记录，原话 100 条、祖先追加 80 条（约 43800 字）。need.txt 里 180 条逐条全文都在；
        提示头那一块仍不超过 2000 字；不带参数的 tasks.py need 打印的就是这份全文。"""
        self.agy()
        root, node = self.handoff_root()
        texts = [S1] + [f'原话{i}：' + '乙' * 190 for i in range(99)]
        for i, x in enumerate(texts[1:]): self.append_origin(root, x, f'om_full{i}')
        adds = [{'n': i + 1, 'text': f'追加{i}：' + '丙' * 290, 'cls': NEED_CLS, 'owner': True, 'ts': time.time() + i} for i in range(80)]
        self.t.update(node['id'], adds=adds)
        everything = texts + [x['text'] for x in adds]
        self.assertGreater(sum(len(x) for x in everything), 40000, '前提：约 43800 字')
        node = self.finish(node)
        kid = self.child(node, title='改验证码', brief='把验证码接上')
        _row, prompt = self.start_prompt(kid)
        self.assertLessEqual(len(self.block(prompt)), HEAD_CHARS, '提示头那一块仍不超过 2000 字')
        body = self.need_file(kid)
        self.assertTrue(body, f'任务自己的目录里要有原件包：{self.records()[kid["id"]]!r}')
        for x in everything: self.assertIn(x, body, '全文不轮转，180 条逐条都在：' + x[:8])
        out = self.own_need(kid)
        for x in everything: self.assertIn(x, out, 'tasks.py need 打印的就是这份全文：' + x[:8])


class ResidueTest(Base):
    """句 6：会话残留预算。【T8】"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['tasks'].setdefault('tree', {})['session_residue_chars'] = RESIDUE_CHARS

    def same_line(self, root, name):
        """根下同一件事（线）上的一件活，排队等开工。"""
        return self.e.task(title=name, member=LEAD, thing='登录线', status='approved', tree={'parent': root['id']}, brief='接着把登录做完')

    def test_a_new_task_stops_continuing_the_session_once_the_heads_add_up_past_the_budget(self):
        """句 6：同一段会话里历次提示头累计超过预算——下一件任务不接着上一件的会话（假 agy 的记录里是新一局、会话号不同）；没到预算的照旧接着。"""
        self.agy()
        self.assertGreater(len(LONG_WORDS), 550)
        root, node = self.handoff_root(text=LONG_WORDS)
        self.finish(node)
        line = [self.same_line(root, name) for name in ('同线甲', '同线乙', '同线丙')]
        a, a_prompt = self.start_prompt(line[0])
        b = self.start_prompt(line[1])[0]
        c = self.start_prompt(line[2])[0]
        self.assertGreater(len(self.block(a_prompt)), RESIDUE_CHARS // 2, '前提：一件的提示头就过预算的一半，两件就超')
        self.assertEqual(a.get('method'), 'session/new', '第一件新开')
        self.assertIn(b.get('method'), ('session/load', 'session/resume'), '没到预算的照旧接着上一件的会话')
        self.assertEqual(b.get('conversation'), a.get('conversation'), '第二件接的是第一件的会话')
        self.assertEqual(c.get('method'), 'session/new', f'累计超过 {RESIDUE_CHARS} 字：第三件不带上一件的会话号')
        self.assertNotEqual(c.get('conversation'), b.get('conversation'))


class RulesAndWorkflowTest(Base):
    """句 7、8：系统提示不动；工作流只内联给主负责人自己的任务。【E12、E3、T8】"""

    def test_rules_file_is_shared_by_two_needs_and_never_holds_the_context_block(self):
        """句 8：同一个成员、同一个项目的两件任务，需求原话不同，开工用的系统提示文件是同一个；[来龙去脉] 的文字不在那个文件里。"""
        self.agy()
        (r1, n1), (r2, n2) = self.handoff_pair()
        file = lambda task: (lambda x: x[0] if isinstance(x, (tuple, list)) else x)(self.t.rules_for_task(self.t.load(task['id'])))
        f1, f2 = file(n1), file(n2)
        self.assertEqual(os.path.basename(str(f1)), os.path.basename(str(f2)), '开工用的系统提示文件是同一个')
        self.assertEqual(str(f1), str(f2))
        self.assertIn(S1, self.start_prompt(n1)[1], '第一件带它自己的原话')
        self.assertIn(S2, self.start_prompt(n2)[1], '第二件带它自己的原话')
        with open(str(f1), encoding='utf-8') as f: text = f.read()
        self.assertNotIn(HEAD, text, '来龙去脉不写进系统提示')
        for words in (S1, S2): self.assertNotIn(words, text, '原话不写进系统提示')

    def test_workflow_is_inlined_only_for_the_leads_own_node_and_named_as_a_command_elsewhere(self):
        """句 7 的工作流那半：主负责人自己的任务照旧内联工作流；别的节点的 [来龙去脉] 块里有一行“命令：tasks.py docs …”，不内联。"""
        self.agy()
        root, node = self.handoff_root()
        _head, outs = self.e.as_lead(block(self.e.repo, '改验证码', plan=''))   # 负责人在它这一轮里派一件：别的节点
        self.assertTrue(outs and outs[0].get('ok'), f'负责人要派得成：{outs!r}')
        kid, = [t for t in self.records().values() if t.get('title') == '改验证码']
        _row, prompt = self.start_prompt(node)
        self.assertIn('任务书写的验收就是全部标准', prompt, '主负责人自己的任务照旧内联工作流')
        self.assertEqual(COMMAND_LINE.findall(self.block(prompt)), [], '自己那一块里不用命令链接')
        _row, prompt = self.start_prompt(kid)
        self.assertTrue(COMMAND_LINE.findall(self.block(prompt)), '别的节点的那一块里有一行“命令：tasks.py docs …”：' + self.block(prompt)[-300:])
        self.assertNotIn('任务书写的验收就是全部标准', prompt, '工作流不内联给别的节点')


class OriginMissingTest(Base):
    """句 15：升级前建的根下的任务开工。【T8】"""

    def test_a_task_under_a_pre_upgrade_root_gets_the_missing_notice_and_no_owner_words(self):
        """句 15：origin_missing 的根下的任务开工：块里写着“这件需求是升级前建的，没有主人的原始需求”，后面列任务书开头；块里没有任何一条标成主人原话的文字。"""
        self.agy()
        old = self.e.task(title='老活', status='approved', member=LEAD, thing='老活线', brief=BRIEF_OLD)
        d = self.e.inst / 'state' / 'tasks' / str(old['id'])
        rec = json.loads((d / 'task.json').read_text(encoding='utf-8'))
        for k in ('tree', 'adds', 'need', 'kind'): rec.pop(k, None)   # 造场景：升级前的记录
        (d / 'task.json').write_text(json.dumps(rec, ensure_ascii=False), encoding='utf-8')
        self.e.start(); self.b, self.t = self.e.b, self.e.t; self.fake = self.b.channels.get("fake")
        old = self.records()[old['id']]
        self.assertIs(((old.get('need') or {}).get('origin_missing')), True, f'前提：起来以后它是拿不回原话的自根：{old!r}')
        _row, prompt = self.start_prompt(old)
        head = self.block(prompt)
        self.assertTrue(head, f'第一条提示里要有一块 {HEAD}：' + prompt[:800])
        self.assertIn('这件需求是升级前建的，没有主人的原始需求', head)
        self.assertIn(BRIEF_OLD[:20], head, '后面列任务书开头')
        self.assertFalse(re.search(r'(?<![A-Za-z#\d])o\d+', head), f'块里没有任何一条标成主人原话的条目：{head!r}')


class MoveCarryTest(Base):
    """MR3 挪来的那半（见 deferred-acc.md）：移动以后，目标根下次开工的原件包里有它。【E12、T8、T3】"""

    def test_moved_words_are_in_the_target_roots_next_start_prompt(self):
        """/task move 短名#R1 oN 短名#R2 以后：R2 下次开工的原件包（第一条提示、need.txt）中有这句。"""
        self.agy()
        (r1, n1), (r2, n2) = self.handoff_pair()
        row = self.append_origin(r1, ADD, 'om_move_source')
        self.finish(n1)   # 并行名额是一件：R1 那件先结束，R2 的节点才轮得到开工
        self.ask(f'/task move {self.ref(r1)} o{row["n"]} {self.ref(r2)}', mid='om_move_cmd')
        self.assertTrue(self.origin_row(r2, ADD), f'前提：原话挪到了 R2：{self.origins(r2)!r}')
        _row, prompt = self.start_prompt(n2)
        self.assertIn(ADD, prompt, 'R2 下次开工的原件包中有它')
        body = self.need_file(n2)
        self.assertTrue(body and ADD in body, 'R2 的 need.txt 里也有它')


class MaterialLeftOutTest(Base):
    """句 14 的本地部分：授权材料、恢复类不进原件包和全貌。【E12、T1、T3、T5】"""

    def test_need_txt_need_command_and_overview_never_carry_material_or_recovery_rows(self):
        """句 14：任务在跑时收件箱里有一条授权材料、一条恢复类指令；开工写的 need.txt、tasks.py need 短名#N 的全貌、/task 短名#N 里都没有它们。"""
        self.agy()
        root, node = self.handoff_root()
        node = self.start(node)
        self.t.inbox_add(node['id'], '服务', True, RECOVERY, upper=True, cls=RECOVERY_CLS)
        self.grant_material(node['id'])
        _row, prompt = self.start_prompt(node)
        body = self.need_file(node)
        self.assertTrue(body, f'任务自己的目录里要有原件包：{self.records()[node["id"]]!r}')
        viewer = self.start(self.e.task(title='看树的人', member=LEAD, thing='成员-负责人', status='approved'))
        shown = [body, self.need_text(viewer['id'], self.t.ref(node)), self.ask(f'/task {self.t.ref(node)}')]
        for text in shown:
            for piece in self.leak_pieces(): self.assertNotIn(piece, text, '授权材料和恢复类条目不进原件包和全貌')


class CloudPackTest(Base):
    """句 10、12、13、14 的云端部分：Claude cloud 的原件包。【E12、T6、T9】"""

    def cloud_ready(self):
        """装上假 agy（任务缺省）和夹具的假 claude（起例程那一步点它），配一个云端环境号。"""
        self.install('agy', claude=True); self.ready('agy')
        self.t.CLOUD['environment_id'] = 'env_test'
        self.addCleanup(self.t.CLOUD.pop, 'environment_id', None)

    def cloud_repo(self):
        """一个本地仓库，远端写成 GitHub 地址（不开网络也定得出开工基准）。"""
        p = self.e.base / 'gh'; p.mkdir()
        g = lambda *a: subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t', *a], cwd=p, capture_output=True, text=True, check=True)
        g('init', '-q', '-b', 'main'); (p / 'a.txt').write_text('x', encoding='utf-8'); g('add', '.'); g('commit', '-qm', 'init')
        g('remote', 'add', 'origin', GH_REMOTE)
        self.head = g('rev-parse', 'HEAD').stdout.strip()
        g('update-ref', 'refs/remotes/origin/main', self.head)
        return p

    def cloud_node(self, root, repo):
        """根下一件主人派的云端任务（exec=cloud），排队。"""
        return self.child(root, title='云端活', brief='云端任务书正文', exec='cloud', repo=str(repo))

    def cloud_run(self, task, resumed=False):
        """这个节点像放出去以后那样开一次云端例程（实例自己的 run_cloud，T9）：取远端换成不联网的桩，起例程那一步交给夹具的假 claude。
        resumed：上一轮例程交了结果、分支头已经在，这一次是续做（第二个例程）。返回 cloud-body.json 里那份提示。"""
        def no_net(*a, **k):
            out = f'{self.head}\trefs/heads/{task["branch"]}' if list(a[1:2]) == ['ls-remote'] else ''
            return subprocess.CompletedProcess(a, 0, out, '')
        old_git, run = self.t.git, subprocess.run
        def no_stdin(cmd, *a, **kw):   # 假 claude 读标准输入：别去读测试进程的
            if cmd and os.path.basename(str(cmd[0])) == 'claude': kw['stdin'] = subprocess.DEVNULL
            return run(cmd, *a, **kw)
        fields = dict(status='running', _force=True)
        if resumed: fields.update(session_started=True, turn=2, cloud={'trigger': 'trig', 'session': 's', 'after': self.head, 'since': time.time(), 'closed': True})
        self.t.update(task['id'], **fields)
        self.t.git, subprocess.run = no_net, no_stdin
        try: self.t.run_cloud(task['id'])
        finally: self.t.git, subprocess.run = old_git, run
        p = self.e.inst / 'state' / 'tasks' / str(task['id']) / 'cloud-body.json'
        events = [(e.get('kind'), str(e.get('text') or e.get('body') or '')[-200:]) for e in self.t.events(task['id'])][-2:]
        self.assertTrue(p.exists(), f'开跑要在任务目录里落下 cloud-body.json：{events!r}')
        return cloud_text(json.loads(p.read_text(encoding='utf-8')))

    def parts(self, prompt):
        """云端包的原话部分、规矩部分：整块从头到第一行带“项目规矩”的行之前是原话，从那一行起是规矩；没有规矩那一行时规矩部分是空。"""
        whole = self.block(prompt)
        i = prompt.find(HEAD)
        j = next((m.start() for m in re.finditer(r'^.*项目规矩.*$', whole, re.M)), -1)
        return (whole, whole[j:]) if j >= 0 else (whole, '')

    def test_cloud_prompt_carries_the_block_with_the_first_words_on_both_the_first_and_the_next_run(self):
        """句 10：exec=cloud 的任务开跑，cloud-body.json 里那份提示有一块 [来龙去脉]——第一条原话逐字全文在；原话那部分不超过 4000 字（cloud_chars）；
        块里没有“tasks.py need”字样；续做（第二个例程）那份也带。"""
        self.cloud_ready(); repo = self.cloud_repo()
        root, node = self.handoff_root()
        self.finish(node)
        kid = self.cloud_node(root, repo)
        words, rules = self.parts(self.cloud_run(kid))
        self.assertTrue(words, '云端提示里要有一块 [来龙去脉]')
        self.assertIn(S1, words, '第一条原话逐字全文在')
        self.assertIn(self.t.ref(root), words, '根的编号')
        self.assertNotIn('tasks.py need', words + rules, '云端机器上没有这条命令')
        self.assertLessEqual(len(words), CLOUD_CHARS, '原话那部分不超过 4000 字')
        self.assertLessEqual(len(rules), CLOUD_RULES_CHARS, '规矩那部分不超过 2400 字')
        again, _rules = self.parts(self.cloud_run(kid, resumed=True))
        self.assertTrue(again and S1 in again, '续做（第二个例程）那份也带')

    def test_cloud_pack_keeps_the_first_words_full_cuts_recent_ones_and_lists_the_rest_as_index(self):
        """句 12：原话超预算（第一条之后还有 30 条、每条 300 字）：云端包里保留第一条全文、最近几条（每条截到 200 字）、其余只列索引（头 40 字），原话那部分不超过 4000 字。"""
        self.cloud_ready(); repo = self.cloud_repo()
        root, node = self.handoff_root()
        texts = [S1] + [f'第{i}句' + '乙' * 295 for i in range(30)]
        for i, x in enumerate(texts[1:]): self.append_origin(root, x, f'om_cloud{i}')
        self.finish(node)
        kid = self.cloud_node(root, repo)
        words, _rules = self.parts(self.cloud_run(kid))
        self.assertTrue(words, '云端提示里要有一块 [来龙去脉]')
        self.assertIn(S1, words, '第一条全文保留')
        self.assertIn(texts[-1][:200], words, '最近几条的头 200 字')
        self.assertNotIn(texts[-1], words, '每条截到 200 字')
        listed = [x for x in texts[1:] if x[:40] in words and x[:200] not in words]
        self.assertTrue(listed, f'其余只列索引（头 40 字）：{words[-500:]!r}')
        self.assertLessEqual(len(words), CLOUD_CHARS, '整块不超过 4000 字')

    def test_redone_cloud_task_carries_where_it_came_from_and_the_prior_report_excerpt(self):
        """句 13：重做的任务在云端：云端包里带“重做自 短名#N”和上一份报告的摘录（不超过 600 字）。"""
        self.cloud_ready(); repo = self.cloud_repo()
        root, node = self.handoff_root()
        self.finish(node)
        kid = self.cloud_node(root, repo)
        self.finish(kid, report=REPORT)
        self.ask(f'/task redo {self.t.ref(kid)}', mid='om_cloud_redo')
        made = [t for t in self.records().values() if t.get('redo_of') == kid['id']]
        self.assertEqual(len(made), 1, f'要正好重做一个新节点：{self.records()!r}')
        made = self.records()[made[0]['id']]
        if made.get('exec') != 'cloud': self.t.update(made['id'], exec='cloud', _force=True)   # 这条只看云端包的内容
        words, _rules = self.parts(self.cloud_run(made))
        self.assertIn('重做自 ' + self.t.ref(kid), words)
        self.assertIn('结论：上一份报告', words, '结论行')
        self.assertIn('报告摘录开头', words, '摘录')
        self.assertNotIn('报告末尾不应全带', words, '上一份报告只带不超过 600 字的摘录')

    def test_cloud_pack_never_carries_material_or_recovery_rows(self):
        """句 14 的云端部分：收件箱里有一条授权材料、一条恢复类指令，云端包里没有它们的任何一段。"""
        self.cloud_ready(); repo = self.cloud_repo()
        root, node = self.handoff_root()
        self.finish(node)
        kid = self.cloud_node(root, repo)
        self.t.inbox_add(kid['id'], '服务', False, '[读权限 g9] ' + SECRET, cls=MATERIAL_CLS)
        self.t.inbox_add(kid['id'], '服务', True, RECOVERY, upper=True, cls=RECOVERY_CLS)
        prompt = self.cloud_run(kid)
        self.assertTrue(self.block(prompt), '云端提示里要有一块 [来龙去脉]')
        for piece in self.leak_pieces(): self.assertNotIn(piece, self.block(prompt), '云端包里没有授权材料和恢复类条目')


if __name__ == '__main__':
    unittest.main()
