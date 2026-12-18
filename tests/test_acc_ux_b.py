"""体验批 B 的盲验收：成员对话轮不是交付任务；模型和思考档写具体值，探知不了就写“未固定”并同屏给固定命令；/agents 首屏写明缺省是怎么来的。

Input:  tests/bases.py 的 ProductThreadsCase 加 test_accept_flow.Inst 生成的临时实例（Claude、systemd、lark-cli 都是假的）；主人在私聊里发命令，走真的分发入口。
        智能体实际用什么模型这里探不到真的，用 PATH 最前面的假程序模拟：假 claude 会答 --version；跑一轮时读假配置文件
        <家目录>/.claude/settings.json 里的 model，在 init 里自报（没写就不报）。测试把 HOME 指到夹具目录，读到写到的都只是测试自己造的那份。
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按约定写（排查清单第 3、4、5 条）：断言只看主人收到的回执文字，不拿实例的内部存储对答案（造场景时要改的配置、
        状态不算）；内容全是虚构的，不联网，不跑真的 claude、agy。
"""
import json
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases  # noqa: E402
import test_accept_flow as A  # noqa: E402
from test_accept_flow import Inst  # noqa: E402

TURN_WORDS = '帮我看看登录页的报错'   # 主人对主负责人说的一句：服务为它起一轮成员对话
JOB = '上线登录页改版'   # 一件交付任务；标题里不带区名，免得和“交付任务”这一区认混
SEEN = 'claude-fake-4-5-uxb'   # 假配置文件里写的、假 claude 自报的模型
ZONES = ('交付任务', '对话中')
CTRL = r'(?:主控|controller)'   # /model 里主控这个对象
FOLLOW = re.compile(r'跟随[^。\n]*自己的设置')   # 约定：这句话不再出现
UNFIXED = re.compile(r'未固定[^。\n]{0,20}由\s*\**Claude Code\**[^。\n]{0,12}当场决定')   # “未固定，由 <家> 当场决定”
TOKEN = r'[^\s`，。：；;、（）()【】\[\]|｜]+'   # 命令里的一个词
HS = r'[^\S\n]'   # 同一行的空白：命令不跨行
PIN = (r'/model' + HS + r'+%s(?=' + HS + r')(?:' + HS + r'+%s)*?' + HS + r'+(?P<model>%s)' + HS + r'+(?P<effort>low|medium|high|xhigh|max)(?![A-Za-z0-9])')   # 固定模型和思考档的命令：/model 对象 … 模型 思考档
CJK = re.compile(r'[\u4e00-\u9fff]')
COMMAND = re.compile(r'`[^`\n]*`|/(?:model|agents|task|stop|resume)\b[^\n，。；;`]*')

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
if "--version" in sys.argv[1:]:
    print(os.environ.get("FAKE_CLAUDE_VERSION", "2.1.0 (Claude Code)")); sys.exit(0)
prompt = sys.stdin.read()
state, inst = os.environ["FAKE_STATE"], os.environ["FAKE_INST"]
os.makedirs(state, exist_ok=True)
n = len([f for f in os.listdir(state) if f.startswith("call")])
json.dump({"argv": sys.argv[1:], "prompt": prompt, "cwd": os.getcwd()}, open(os.path.join(state, f"call{n}.json"), "w"))
# 它“实际用的模型”：读自己的配置文件 ~/.claude/settings.json（跟真 Claude Code 同一个地方），在 init 里自报；没写就不报
model = ""
try:
    with open(os.path.join(os.environ.get("HOME", ""), ".claude", "settings.json")) as f: model = json.load(f).get("model") or ""
except Exception: pass
text = "做完了"
subprocess.run([sys.executable, os.path.join(inst, "tasks.py"), "handback", "--verdict", "done"], input=text, capture_output=True, text=True)
p = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
init = {"type": "system", "subtype": "init"}
if model: init["model"] = model
p(init)
p({"type": "result", "result": text, "is_error": False, "total_cost_usd": 0.1, "session_id": "sess-" + str(n)})
'''


def word(s):
    """整词匹配（high 不匹配 xhigh）。"""
    return re.compile(r'(?<![A-Za-z0-9])' + re.escape(s) + r'(?![A-Za-z0-9])')


def pins(text, obj):
    """回执里固定 obj（主控，或一件活的编号）的模型和思考档的命令，原文照抄到思考档为止。返回 [(命令原文, 模型, 思考档)]。"""
    return [(m.group(0), m.group('model'), m.group('effort')) for m in re.finditer(PIN % (obj, TOKEN, TOKEN), text)]


class Base(bases.ProductThreadsCase):
    lang = 'zh'

    def setUp(self):
        super().setUp()
        self.e = Inst(self, cfg_patch=lambda c: c.update(language=self.lang))
        self.b, self.t = self.e.b, self.e.t
        self.fake_claude()
        old = os.environ.get('HOME'); os.environ['HOME'] = str(self.e.home)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))

    def fake_claude(self, model=''):
        """PATH 最前面的假 claude 换成会答 --version 的那个；model 写了就写进假配置文件（这家 CLI 自己定的模型）。"""
        f = self.e.bin / 'claude'; f.write_text(FAKE_CLAUDE, encoding='utf-8'); f.chmod(0o755)
        d = self.e.home / '.claude'; d.mkdir(exist_ok=True)
        (d / 'settings.json').write_text(json.dumps({'model': model} if model else {}), encoding='utf-8')

    # ---- 主人这一侧 ----
    def say(self, text):
        """主人在私聊里发一条，走真的分发入口；返回这一条收到的回执文字。"""
        n = len(self.e.sent)
        self.b.dispatch(self.e.ev(text)); self.e.drain()
        out = [s[2] for s in self.e.sent[n:] if s[0] == 'reply' and isinstance(s[2], str)]
        self.assertTrue(out, f'{text} 没有回执')
        return '\n'.join(out)

    def got(self):
        """服务巡检一拍，新发给主人的（回在会话里的）。"""
        n = len(self.e.sent); self.b.task_tick(); self.e.drain()
        return [s[2] for s in self.e.sent[n:] if s[0] == 'reply' and isinstance(s[2], str)]

    def talk(self, launch=True):
        """主人对主负责人说一句（“成员名：”直达），服务起一轮成员对话。launch：服务巡检一拍，把这一轮放出去。返回这一轮的编号。"""
        ref = re.search(r'[\w.-]+#\d+', self.say(f'负责人：{TURN_WORDS}'))
        if launch: self.e.tick()
        return ref.group(0) if ref else self.t.ref([x for x in self.t.all_tasks() if x.get('chat')][-1])

    def start_notice(self, job):
        """让这件活真的开一轮（假 claude），返回主人收到的开工通知。"""
        self.t.update(job['id'], turn=1, launched=time.time())
        self.t.run(job['id'])
        got = self.got()
        hit = [x for x in got if 'Claude Code' in x and self.t.ref(job) in x]
        self.assertEqual(len(hit), 1, f'开工通知没发出来，或者发了不止一条：{got}')
        return hit[0]

    def ctrl_line(self, out):
        """/model 回执里说主控的那一行。"""
        hit = [l for l in out.split('\n') if 'Claude Code' in l and re.search(r'主控|[Cc]ontroller', l)]
        return hit[0] if hit else out.split('\n')[0]

    def job_line(self, out, job):
        hit = [l for l in out.split('\n') if self.re(self.t.ref(job)).search(l)]
        self.assertTrue(hit, f'回执里没有 {self.t.ref(job)}：\n{out}')
        return hit[0]

    def re(self, ref): return re.compile(re.escape(ref) + r'(?!\d)')

    def english(self, text, label=False):
        """英文实例里的一段：去掉命令以后不该再有中文。label：开头有称呼（“某某：”）的也去掉，称呼不在这一批。
        返回剩下的英文词（不算智能体的名字）。"""
        rest = COMMAND.sub('', text)
        head = re.split(r'[:：]', rest, 1)[0]
        if label and re.search(r'[:：]', rest) and len(head.split()) <= 2: rest = re.split(r'[:：]', rest, 1)[1]
        self.assertFalse(CJK.search(rest), f'英文实例里这一段还是中文：\n{text}')
        return [w for w in re.findall(r'[A-Za-z]{2,}', rest) if w not in ('Claude', 'Code')]

    def sentences(self, text):
        """回执按行、再按句号和分号切开（英文的“. ”也算）：新写的句子跟别的中文挤在一行时，只看新写的这一句。"""
        return [s for l in text.split('\n') for s in re.split(r'[。；;｜|]|\.\s+', l)]

    def clauses(self, text, pat):
        """带 pat 的那几个短句（句子里面再按逗号切开）。"""
        return [c for s in self.sentences(text) for c in re.split(r'[，,]', s) if re.search(pat, c)]

    def model_segment(self, text):
        """回执里“智能体 · 模型 · 思考档”那一段：从 Claude Code 起到中文逗号（后面接的是别的，不在这一批）或行尾。"""
        for l in text.split('\n'):
            i = l.find('Claude Code')
            if i >= 0: return l[i:].split('，')[0]
        self.fail(f'回执里没有模型说明：\n{text}')

    # ---- 按约定核对 ----
    def assert_unfixed(self, text, obj, line=None):
        """探知不了模型：写“未固定，由 <家> 当场决定”，同一屏给固定的命令（可直接发，同时定模型和思考档），不再写“跟随…自己的设置”。
        line：模型说明在哪一行就只在这一行找“未固定”；不给就整段找。"""
        self.assertFalse(FOLLOW.search(text), f'还在写“跟随…自己的设置”：\n{text}')
        self.assertRegex(line or text, UNFIXED, f'没有写明未固定、由谁当场决定：\n{text}')
        self.assertTrue(pins(text, obj), f'同一屏没有可直接发的固定命令（要同时定模型和思考档）：\n{text}')

    def pin_ctrl(self, out, unfixed=True):
        """照 /model 首屏给的命令发一遍，下一屏主控这一行就是具体的模型和思考档。
        unfixed：没定主控的模型，这一屏要写明未固定；英文实例的说法不认词，由调用方自己核。"""
        if unfixed: self.assert_unfixed(out, CTRL, self.ctrl_line(out))
        self.assertTrue(pins(out, CTRL), f'同一屏没有可直接发的固定命令（要同时定模型和思考档）：\n{out}')
        cmd, model, effort = pins(out, CTRL)[0]
        self.say(cmd)
        after = self.ctrl_line(self.say('/model'))
        self.assertIn(model, after, f'照 {cmd} 固定了，/model 没显示这个模型：\n{after}')
        self.assertRegex(after, word(effort), f'照 {cmd} 固定了，/model 没显示这个思考档：\n{after}')
        self.assertFalse(UNFIXED.search(after), f'已经固定了，不再说未固定：\n{after}')

    def zones(self, text, needle, marks):
        """text 里 needle 所在的每一行归哪一区：区名写在任务前面的算行内写法；不然往上找最近的区名行。
        区名行不带任务（编号或标题）；两区名都带的行是总览，不算区名。返回 [(这一行, 区名)]，找不到区名是空串。"""
        out, lines = [], text.split('\n')
        for i, l in enumerate(lines):
            hit = needle.search(l)
            if not hit: continue
            before = [(l.find(z), z) for z in ZONES if 0 <= l.find(z) < hit.start()]
            if before: out.append((l, max(before)[1])); continue
            z = ''
            for j in range(i - 1, -1, -1):
                if any(m.search(lines[j]) for m in marks): continue
                names = [x for x in ZONES if x in lines[j]]
                if names: z = names[0] if len(names) == 1 else ''; break
            out.append((l, z))
        return out

    def disable_agent(self, name):
        """主人在 config.json 的 tasks.agents 里把这家写成 false（关掉）；磁盘上的和进程里的一份一起改。"""
        self.t.T.setdefault('agents', {})[name] = False
        p = self.e.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8')); cfg['tasks'].setdefault('agents', {})[name] = False
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')


# ================= 一、成员对话轮不是交付任务 =================
class TurnIsNotDeliveredTask(Base):
    def check_two_zones(self, out, turn, job):
        """/tasks 分“交付任务”“对话中”两区：对话轮只出现在“对话中”，那一行不带分支、工作树、检查点；交付任务在“交付任务”。"""
        self.assertIn('交付任务', out, f'/tasks 没有“交付任务”这一区：\n{out}')
        self.assertIn('对话中', out, f'/tasks 没有“对话中”这一区：\n{out}')
        marks = [self.re(turn), self.re(self.t.ref(job)), re.compile(TURN_WORDS), re.compile(JOB)]
        ts = self.zones(out, self.re(turn), marks)
        self.assertTrue(ts, f'/tasks 里没有这轮对话 {turn}：\n{out}')
        for line, zone in ts:
            self.assertEqual(zone, '对话中', f'这轮对话不在“对话中”这一区：\n{out}')
            self.assertNotRegex(line, r'bot/', f'对话轮不该显示分支：\n{line}')
            self.assertNotIn('工作树', line, f'对话轮不该显示工作树：\n{line}')
            self.assertNotIn('检查点', line, f'对话轮不该显示检查点：\n{line}')
        js = self.zones(out, self.re(self.t.ref(job)), marks)
        self.assertTrue(js, f'/tasks 里没有交付任务 {self.t.ref(job)}：\n{out}')
        for line, zone in js: self.assertEqual(zone, '交付任务', f'交付任务不在“交付任务”这一区：\n{out}')

    def test_tasks_puts_running_turn_in_chat_zone_only(self):
        turn, job = self.talk(), self.e.task(title=JOB)
        self.check_two_zones(self.say('/tasks'), turn, job)

    def test_tasks_puts_queued_turn_in_chat_zone_only(self):
        turn, job = self.talk(launch=False), self.e.task(title=JOB)
        self.check_two_zones(self.say('/tasks'), turn, job)

    def test_finished_turn_not_listed_among_delivered(self):
        """做完的对话轮也不混进交付任务的“最近结束”；要列也只能列在“对话中”。"""
        turn = self.talk()
        self.t.update([x['id'] for x in self.t.all_tasks() if x.get('chat')][-1], status='done', posted=99)
        job = self.e.task(title='修支付回调', status='done', finished=time.time())
        out = self.say('/tasks')
        self.assertRegex(out, self.re(self.t.ref(job)), f'做完的交付任务要照旧列出来：\n{out}')
        for line, zone in self.zones(out, self.re(turn), [self.re(self.t.ref(job))]):
            self.assertEqual(zone, '对话中', f'做完的对话轮混进了交付任务：\n{out}')

    def test_task_view_of_turn_says_it_is_a_conversation(self):
        """/task 看对话轮，第一行写明这是成员对话、不是交付任务。"""
        turn = self.talk()
        for cmd in (f'/task {turn}', f'/task info {turn}'):
            with self.subTest(cmd=cmd):
                first = self.say(cmd).split('\n')[0]
                self.assertIn('成员对话', first, f'第一行没写明这是成员对话：\n{first}')
                self.assertIn('不是交付任务', first, f'第一行没写明不是交付任务：\n{first}')

    def test_stop_and_resume_task_level(self):
        """任务级 /stop 短名#N 与 /resume 短名#N：停对话轮不混入交付清单，停单任务不影响同项目其他任务；无参回用法与候选。
        按 #349（2026-12-18 主人废除项目级停工并由主幕僚裁定同步更新验收契约），停复工改为指定具体任务项短名#N。"""
        turn, job = self.talk(), self.e.task(title=JOB)
        other = self.e.task(title='同项目另一件')
        tref, jref, oref = turn, self.t.ref(job), self.t.ref(other)
        out = self.say('/stop ' + tref)
        self.assertRegex(out, self.re(tref), f'按编号停对话轮要回执：\n{out}')
        self.assertRegex(out, '停', out)
        after = self.say('/tasks')
        self.assertNotRegex(after, self.re(tref), f'停住的对话轮不该混进交付清单：\n{after}')
        self.assertRegex(after, self.re(jref)); self.assertRegex(after, self.re(oref))
        out = self.say('/stop ' + jref)
        self.assertRegex(out, self.re(jref), f'按编号停交付任务要有回执：\n{out}')
        status = self.say('/status')
        self.assertRegex(status, self.re(oref), f'停一件任务不影响同项目其他任务：\n{status}')
        n = self.say('/stop')
        self.assertIn('/stop 短名#N', n); self.assertRegex(n, self.re(oref))
        r = self.say('/resume')
        self.assertIn('/resume 短名#N', r); self.assertRegex(r, self.re(jref))
        self.assertNotRegex(r, self.re(tref), f'候选不列对话轮：\n{r}')
        out = self.say('/resume ' + jref)
        self.assertRegex(out, self.re(jref), f'按编号复工要有回执：\n{out}')
        self.assertRegex(out, '复工|恢复|继续|接着', out)
        status = self.say('/status')
        self.assertRegex(status, self.re(oref))

    def test_stop_with_only_a_turn_going_replies_usage(self):
        """只在跟成员说话、没有交付任务时发无参 /stop、/resume：回用法和候选，不动对话轮。
        按 #349（2026-12-18 主人废除项目级停工并由主幕僚裁定同步更新验收契约），停复工改为指定具体任务项短名#N。"""
        turn = self.talk()
        for cmd, usage in (('/stop', '/stop 短名#N'), ('/resume', '/resume 短名#N')):
            with self.subTest(cmd=cmd):
                out = self.say(cmd)
                self.assertIn(usage, out, f'{cmd} 要回用法：\n{out}')
                self.assertNotRegex(out, self.re(turn), f'{cmd} 的候选不该列对话轮：\n{out}')
        after = self.say('/tasks')
        self.assertRegex(after, self.re(turn), f'无参 /stop、/resume 不动对话轮（还在对话清单里）：\n{after}')


class TeamView(Base):
    def test_temp_member_shown_by_what_it_does(self):
        """/team 里临时成员显示“临时：<做什么>”，不出现“成员-临时-…”这类内部命名。"""
        self.e.dispatch_text('开发', '写一页文档'); self.e.tick()
        x = self.e.by_title('写一页文档'); self.t.update(x['id'], turn=1, launched=time.time()); self.t.run(x['id'])   # 跑完一轮，这件事才进 /team
        out = self.say('/team')
        self.assertNotRegex(out, r'成员-', f'/team 里还有内部命名：\n{out}')
        self.assertRegex(out, r'临时(成员)?[:：][^\n]*写一页文档', f'临时成员没显示成“临时：<做什么>”：\n{out}')


# ================= 二、模型和思考档 =================
class ModelAndEffort(Base):
    def test_ctrl_unfixed_says_so_and_pin_command_works(self):
        """没定主控的模型：/model 写明未固定、由谁当场决定，同一屏给固定的命令；照着发，下一屏就是具体的模型和思考档。"""
        self.pin_ctrl(self.say('/model'))

    def test_unfixed_task_on_model_task_info_and_start_notice(self):
        """没定模型的活：/model、/task info、开工通知三处都写明未固定，同一屏给固定这件活的命令。"""
        job = self.e.task(title='没定模型的活', model='', effort='')
        obj = re.escape(self.t.ref(job))
        out = self.say('/model')
        self.assert_unfixed(out, obj, self.job_line(out, job))
        self.assert_unfixed(self.say(f"/task info {self.t.ref(job)}"), obj)
        self.assert_unfixed(self.start_notice(job), obj)

    def test_fixed_task_on_model_task_info_and_start_notice(self):
        """定了模型的活：三处都写具体的模型和思考档。"""
        job = self.e.task(title='定好的活', model='sonnet', effort='high')
        for where, text in (('/model', self.job_line(self.say('/model'), job)), ('/task info', self.say(f"/task info {self.t.ref(job)}")),
                            ('开工通知', self.start_notice(job))):
            with self.subTest(where=where):
                self.assertIn('sonnet', text, f'{where} 没写具体的模型：\n{text}')
                self.assertRegex(text, word('high'), f'{where} 没写具体的思考档：\n{text}')

    def test_model_reported_by_cli_is_shown(self):
        """假配置文件定了模型、假 claude 跑一轮时自报：之后 /model 和 /task info 写这个具体模型。跑之前探知不到，就照实写未固定。"""
        self.fake_claude(SEEN)
        first = self.e.task(title='先跑的一件', model='', effort='')
        before = self.ctrl_line(self.say('/model'))
        self.assertFalse(FOLLOW.search(before), f'还在写“跟随…自己的设置”：\n{before}')
        self.assertTrue(SEEN in before or UNFIXED.search(before), f'跑之前要么写探知到的具体模型，要么照实写未固定：\n{before}')
        self.t.update(first['id'], turn=1, launched=time.time()); self.t.run(first['id'])
        job = self.e.task(title='后来的活', model='', effort='')   # 没定模型、还没开工
        out = self.say('/model')
        self.assertIn(SEEN, self.ctrl_line(out), f'/model 没写主控实际会用的模型：\n{out}')
        self.assertIn(SEEN, self.job_line(out, job), f'/model 没写这件活实际用的模型：\n{out}')
        self.assertIn(SEEN, self.say(f"/task info {self.t.ref(job)}"), '/task info 没写这件活实际用的模型')


class ModelAndEffortEn(Base):
    lang = 'en'

    def test_ctrl_unfixed_in_english_and_pin_command_works(self):
        """英文实例：主控这一行是英文的说法，固定命令照着发就管用。"""
        out = self.say('/model')
        self.assertFalse(FOLLOW.search(out), f'英文实例里还有中文的“跟随…自己的设置”：\n{out}')
        self.assertGreaterEqual(len(self.english(self.ctrl_line(out), label=True)), 3, f'英文实例里主控这一行没把话说完：\n{out}')
        self.pin_ctrl(out, unfixed=False)

    def test_unfixed_task_in_english_on_task_info_and_start_notice(self):
        """英文实例：没定模型的活，/task info 和开工通知里模型那一段是英文，固定命令在同一屏。"""
        job = self.e.task(title='unpinned job', model='', effort='')
        obj = re.escape(self.t.ref(job))
        for where, text in (('/task info', self.say(f"/task info {self.t.ref(job)}")), ('开工通知', self.start_notice(job))):
            with self.subTest(where=where):
                self.assertFalse(FOLLOW.search(text), f'还有“跟随…自己的设置”：\n{text}')
                self.assertGreaterEqual(len(self.english(self.model_segment(text))), 2, f'英文实例里模型那一段不是英文的说法：\n{text}')
                self.assertTrue(pins(text, obj), f'同一屏没有可直接发的固定命令：\n{text}')


# ================= 三、/agents 首屏 =================
class AgentsFirstScreen(Base):
    def test_auto_default_screen_says_how_and_how_to_change(self):
        """按顺序自动选的：首屏写明是按顺序选的，同一屏给固定的命令、恢复自动的命令和改顺序的地方。"""
        out = self.say('/agents')
        self.assertRegex(out, r'按顺序|自动', f'首屏没写明缺省是怎么来的：\n{out}')
        self.assertRegex(out, r'/agents\s+use\s+(?:claude|agy|devin|pi|zcode)\b', f'首屏没给固定的命令：\n{out}')
        self.assertRegex(out, r'/agents\s+use\s+auto\b', f'首屏没给恢复自动的命令：\n{out}')
        self.assertIn('agents_order', out, f'首屏没给改顺序的地方：\n{out}')

    def test_owner_fixed_default_screen_says_so(self):
        """主人固定的：首屏写明缺省的是谁、是主人定的（同一句里）。"""
        A.vendor_fakes(self.e)
        self.say('/agents use agy')
        out = self.say('/agents')
        said = [s for s in self.sentences(out) if re.search(r'Antigravity|agy', s)]
        self.assertTrue(said, f'首屏没写缺省的是谁：\n{out}')
        self.assertTrue(any(re.search(r'(?:主人|你)[^，。；\n]{0,6}(?:定的|固定)', s) for s in said), f'首屏没写明是主人定的：\n{out}')

    def test_degraded_default_screen_says_what_you_chose_and_why(self):
        """降级了：首屏写“你定的是 X，因为 Y 不能用，这次用 Z”。"""
        A.vendor_fakes(self.e)
        self.say('/agents use agy')
        self.disable_agent('agy')
        out = self.say('/agents')
        self.assertRegex(out, r'你定的是[^。\n]{0,12}(?:Antigravity|agy)', f'没写你定的是谁：\n{out}')
        self.assertRegex(out, r'因为[^。\n]*不能用', f'没写为什么不能用：\n{out}')
        self.assertRegex(out, r'这次[^。\n]{0,3}用[^。\n]{0,12}(?:Claude Code|claude)', f'没写这次用的是谁：\n{out}')


class AgentsFirstScreenEn(Base):
    lang = 'en'

    def test_auto_default_screen_in_english_with_commands(self):
        out = self.say('/agents')
        said = [s for s in self.sentences(out) if 'Claude Code' in s and re.search(r'(?i)\border\b|automatic', s)]
        self.assertTrue(said, f'首屏没用英文写明缺省的是谁、是按顺序选的：\n{out}')
        self.assertGreaterEqual(len(self.english(said[0], label=True)), 3, f'英文实例里缺省这一句没把话说完：\n{out}')
        for pat, why in ((r'/agents\s+use\s+(?:claude|agy|devin|pi|zcode)\b', '固定的命令'), (r'/agents\s+use\s+auto\b', '恢复自动的命令'), (r'agents_order', '改顺序的地方')):
            self.assertTrue(re.search(pat, out), f'首屏没给{why}：\n{out}')
            for c in self.clauses(out, pat): self.english(c)   # 给命令的这几个短句不能还是中文

    def test_owner_fixed_and_degraded_in_english(self):
        A.vendor_fakes(self.e)
        self.say('/agents use agy')
        out = self.say('/agents')
        said = [s for s in self.sentences(out) if re.search(r'Antigravity|agy', s) and re.search(r'(?i)\byou\b|owner', s)]
        self.assertTrue(said, f'首屏没用英文写明缺省的是谁、是你定的：\n{out}')
        self.assertGreaterEqual(len(self.english(said[0], label=True)), 2, f'英文实例里缺省这一句没把话说完：\n{out}')
        self.disable_agent('agy')
        out = self.say('/agents')
        line = [l for l in out.split('\n') if 'Antigravity' in l and 'Claude Code' in l]
        self.assertTrue(line, f'降级了，首屏没写你定的是谁、这次用谁：\n{out}')
        for zh in ('你定的是', '不能用', '这次用'): self.assertNotIn(zh, line[0], f'英文实例里降级这一句还是中文：\n{out}')   # 括号里不能用的原因可能还是中文，不在这一批
        self.assertRegex(line[0], r'(?i)\byou\b', f'没写是你定的：\n{out}')
        self.assertRegex(line[0], r"(?i)cannot|can.t|unavailable|not (?:usable|available|used|working|ready)|unusable|disabled|turned off|\boff\b", f'没写为什么不能用：\n{out}')
        self.assertRegex(line[0], r"(?i)this time|instead|for now|fall|(?:is|are|will be|being) used|\buses\b", f'没写这次用的是谁：\n{out}')


if __name__ == '__main__':
    unittest.main()
