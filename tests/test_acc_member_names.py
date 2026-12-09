"""成员有名字、名单里看得到（议题 #134）的验收测试：名字的规则和唯一、没给名字时服务从名字表里取、/members 和成员详情的写法、
主人改名（新名字直达、旧名字不再直达，档案、在跑的任务、触发器、已批权限跟着走）、升级后占位名不动只在名单里提示、直达前缀、引用回复、handoff、任务回报的署名。

Input:  test_ops_cmds.Harness 的临时实例（scaffold 生成；Claude、lark-cli 都是假的）。主人的话和斜杠命令从 bridge.dispatch 进；
        服务命令走真的一轮私聊（假主控在这一轮里跑 python3 tasks.py 子进程）；成员任务里的动作走 tasks.py act（按任务身份）；
        升级场景把 state/members.json、state/projects.json 整份写成 origin/main 的格式（里面有占位名成员），再走服务启动时的迁移
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按接口约定写、只走公开入口，内容全是虚构的；不联网，不跑真的智能体。
        看结果只读：发出去的话和卡片、命令回执、任务收件箱里收到的原话
"""
import json, os, re, sys, time, types, unittest, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402

HINT = re.compile(r'rename|起个名字|改名', re.I)          # 约定 5 的提示；写法随“二选一”的改名入口变，只认关键词
PLACEHOLDER = re.compile(r'负责人\d*$|-S\d+$')            # “<项目>负责人”“<项目>-S<N>”
FORBIDDEN = re.compile(r'[\s@#/]')
CJK = re.compile(r'[一-鿿]')
OLD_LEAD, OLD_SCHED = 'proj负责人', 'proj-S3'              # 升级前就有的两个占位名成员


def uniq(p='话'): return f'{p}-{uuid.uuid4().hex[:8]}'


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values(): yield from walk(v)
    elif isinstance(node, list):
        for x in node: yield from walk(x)


class Names(OC.Harness):
    """底座：以主人身份说话、发斜杠命令、让主控跑服务命令；看名单、看原话落到哪个任务、让成员的任务交回报。本身没有测试。"""
    LANG = None

    def setUp(self):
        if self.LANG:   # 英文实例：底座建实例时不带配置补丁，这里临时包一层
            real, lang = A.Inst, self.LANG
            A.Inst = lambda test, cfg_patch=None, lead=True: real(test, cfg_patch=lambda c: c.update(language=lang), lead=lead)
            try: super().setUp()
            finally: A.Inst = real
        else: super().setUp()
        self.calls, self.reacts = [], []

        def lark(args, stdin=None, timeout=60):   # 假 lark-cli：记下参数；发出去的消息给一个 ID（引用回复靠它认）
            ok = lambda d: types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': d}), stderr='')
            row = {'args': list(args), 'stdin': stdin or '', 'mid': ''}
            self.calls.append(row)
            self.e.sent.append(('lark', json.dumps(args, ensure_ascii=False, default=str), stdin or ''))
            if list(args[:2]) == ['im', 'chats']: return ok({'chat_mode': 'p2p'})
            if 'reactions' in args and 'create' in args:
                self.reacts.append(args[args.index('--message-id') + 1]); return ok({'reaction_id': f'rx{len(self.reacts)}'})
            if '+messages-send' in args or '+messages-reply' in args: row['mid'] = f'om_acc{len(self.calls)}'
            return ok({'message_id': row['mid'] or f'om_x{len(self.calls)}'})
        self.b.lark = lark
        self.b.CARD_READY['at'] = 0; self.addCleanup(self.b.CARD_READY.update, at=0)
        self.repo = str(self.e.repo)
        self.turns([])   # 主控默认不回话、不跑命令

    # ---- 主人说话 ----
    def tell(self, text, parent=None, **kw):
        """发一条消息（默认主人私聊）。返回服务回的文字（回复和直接发的文字消息，不含卡片）。"""
        n, k = len(self.e.sent), len(self.calls)
        ev = self.e.ev(text, **kw)
        if parent: ev['parent_id'] = parent
        self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        said = [str(c) for a, _, c in self.e.sent[n:] if a == 'reply']
        said += [r['stdin'] for r in self.calls[k:] if '--markdown' in r['args'] and r['stdin']]
        return '\n'.join(said)

    def parse(self, r, args):
        said = f'tasks.py {" ".join(map(str, args))} 的输出：{r.stdout!r} {r.stderr[-300:]!r}'
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        if not lines: self.fail('命令没有回执。' + said)
        try: d = json.loads(lines[-1])
        except ValueError: self.fail('回执不是 JSON。' + said)
        if not isinstance(d, dict) or not isinstance(d.get('ok'), bool): self.fail('回执应当是带 ok 的对象。' + said)
        return d

    def turn(self, *argvs, stdin='', words='办一下'):
        """主人私聊的一轮：假主控在这一轮里依次跑 python3 tasks.py …（真子进程）。返回每条的回执。"""
        n0 = len(self.outs)
        self.turns([('好', [(list(a), stdin) for a in argvs])])
        self.tell(words)
        got = self.outs[n0:]
        if len(got) != len(argvs): self.fail(f'这一轮应当跑 {len(argvs)} 条命令，实际跑了 {len(got)} 条')
        return [self.parse(r, a) for r, a in zip(got, argvs)]

    def text_of(self, d): return json.dumps(d, ensure_ascii=False)

    # ---- 成员 ----
    def add(self, name=None, repo=None, **kw):
        a = ['member', '--do', 'add', '--repo', repo or self.repo, '--intro', kw.pop('intro', '写稿的'), '--objective', kw.pop('objective', '把稿写好')]
        if name is not None: a += ['--name', name]
        for k, v in kw.items(): a += ['--' + k, v]
        return self.turn(a)[0]

    def added(self, name=None, **kw):
        r = self.add(name, **kw); self.assertIs(r['ok'], True, f'建成员（名字 {name!r}）应当办成：{r}')
        return r

    def lead(self, name):
        r = self.turn(['project', '--do', 'set', '--project', 'proj', '--member', name])[0]
        self.assertIs(r['ok'], True, r)

    def show(self, name): return self.turn(['member', '--do', 'show', '--name', name])[0]

    def cards(self, k):
        out = []
        for r in self.calls[k:]:
            a = r['args']
            if '--msg-type' in a and a[a.index('--msg-type') + 1] == 'interactive' and '--content' in a:
                try: out.append(json.loads(a[a.index('--content') + 1]))
                except ValueError: pass
        return out

    def card(self):
        """主人发 /members 收到的卡片（飞书卡片可用时）。"""
        self.b.CARD_READY['at'] = time.time(); k = len(self.calls)
        try: said = self.tell('/members')
        finally: self.b.CARD_READY['at'] = 0
        cards = self.cards(k)
        if not cards: self.fail(f'/members 应当发成员卡片，只收到：{said!r}')
        return cards[-1], said

    def roster(self):
        """名单上有谁：成员卡片上每人一个“对话”按钮，按钮值只带名字。"""
        names = []
        for n in walk(self.card()[0]):
            if n.get('tag') != 'button': continue
            for bh in n.get('behaviors') or []:
                v = bh.get('value') if isinstance(bh, dict) else None
                if isinstance(v, dict) and isinstance(v.get('talk'), str): names.append(v['talk'])
        return names

    def listing(self):
        """主人发 /members 收到的文字名单（卡片不可用时）。"""
        return self.tell('/members')

    def rows(self, text, names):
        """文字名单按成员切开：{名字: 它那一行（连同紧跟着的续行）}。一行去掉项目符号和加粗后以名字开头才算它的。"""
        out, cur = {}, None
        for line in text.split('\n'):
            s = re.sub(r'^[\s·•\-*>]+', '', line).replace('**', '')
            hit = next((n for n in sorted(names, key=len, reverse=True) if s.startswith(n) and not re.match(r'\w', s[len(n):len(n) + 1] or ' ')), None)
            if hit: cur = hit; out[cur] = s
            elif not line.strip(): cur = None
            elif cur: out[cur] += '\n' + s
        return out

    def row(self, name):
        text = self.listing(); got = self.rows(text, set(self.roster()) | {name})
        if name not in got: self.fail(f'/members 里没有以 {name} 开头的一行：{text!r}')
        return got[name]

    # ---- 原话落到哪 ----
    def landed(self, text):
        """收件箱里有这句原话的任务。"""
        return [t for t in self.t.all_tasks() if any(x.get('text') == text for x in self.t.inbox_items(t['id']))]

    def reach(self, prefix, text=None):
        """主人说“prefix + 一句话”：返回 (这句话, 收到它的任务, 服务回的文字, 主控有没有被叫起来)。"""
        text = text or uniq(); n = len(self.e.streams)
        said = self.tell(prefix + text)
        return text, self.landed(text), said, len(self.e.streams) > n

    def direct(self, name, sep='：'):
        """“名字：一句话”必须原样直达这个成员，主控不经手。返回收到它的任务。"""
        text, ts, said, ctrl = self.reach(name + sep)
        self.assertEqual(len(ts), 1, f'“{name}{sep}…”应当直达成员 {name}（服务回的：{said!r}）')
        self.assertFalse(ctrl, '直达的话不起主控的模型')
        return ts[0]

    def not_direct(self, name):
        text, ts, said, _ = self.reach(name + '：')
        self.assertEqual(ts, [], f'“{name}：…”不该再直达任何成员')
        self.assertNotIn(f'已送到 {name}', said)

    def report(self, t, body):
        """成员的任务做完交回报（服务按任务记录发给它的上级）。返回这次发到主人私聊的 [(消息 ID, 正文)]。"""
        k = len(self.calls)
        try:
            if self.t.load(t['id'])['status'] != 'running': self.t.update(t['id'], status='running')
            self.t.update(t['id'], status='done', finished=time.time())
            self.t.event(t['id'], 'done', body, body=body, note='')
        except Exception as e: self.fail(f'让任务交回报没办成：{e!r}')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        got = [(r['mid'], r['stdin']) for r in self.calls[k:] if '+messages-send' in r['args'] and '--user-id' in r['args'] and body in r['stdin']]
        self.assertEqual(len(got), 1, f'回报应当原样发到主人私聊一次：{[r["stdin"][:80] for r in self.calls[k:]]}')
        return got[0]

    # ---- 改名（约定 4：/member rename 旧 新，或成员设置命令加改名字段，二选一并写进帮助；两种都试） ----
    def help_text(self):
        return self.tell('/help') + '\n' + self.run_cmd(['member', '--help']).stdout

    def rename_argvs(self, old, new):
        """从 tasks.py member --help 里找改名的写法（约定说要写进帮助）：--do rename，或 set 的改名字段。"""
        h = self.run_cmd(['member', '--help']).stdout
        do_rename = bool(re.search(r'--do \{[^}]*\brename\b', h))
        flags = [o for o, desc in re.findall(r'^ {2}(--[a-z][a-z-]*)\b(.*(?:\n {6,}.*)*)', h, re.M)
                 if o not in ('--name', '--do') and (re.search(r'rename|new', o) or re.search(r'改名|新名字|新的名字|rename', desc))]
        out = [['member', '--do', 'set', '--name', old, f, new] for f in flags]
        if do_rename: out += [['member', '--do', 'rename', '--name', old, f, new] for f in (flags or ['--to'])]
        return out

    def try_rename(self, old, new, **who):
        """照约定的两种入口试着改名。返回 (改完后名单上的名字, 服务回的话)。who 给了（不是主人）就只试斜杠命令。"""
        before = self.roster()
        said = self.tell(f'/member rename {old} {new}', **who)
        after = self.roster()
        if after == before and not who:
            for argv in self.rename_argvs(old, new):
                said += '\n' + self.text_of(self.turn(argv)[0]); after = self.roster()
                if after != before: break
        return after, said

    def rename(self, old, new):
        """改名必须办成：名单上旧名字没了、新名字在。"""
        after, said = self.try_rename(old, new)
        if new not in after or old in after:
            self.fail(f'主人把 {old} 改名成 {new} 没办成（/member rename 和 member 命令的改名字段都试了）。名单：{after}；服务回的：{said[-300:]!r}')
        return said


class WithMax(Names):
    """项目 proj 的主负责人是 Max（职责“宣发经理”，上级是主人），原来的“负责人”转到它下面。"""
    def setUp(self):
        super().setUp()
        self.added('Max', title='宣发经理', intro='管宣发的', objective='每周发三条')
        self.lead('Max')


# ================= 约定 1：名字的规则和唯一 =================
class NameRules(Names):
    def test_given_name_is_kept_and_short_names_accepted(self):
        """守卫：给了名字就用它；1 个字、12 个字（中英文）都收。"""
        for n in ('Max', '林', 'x' * 12, '小' * 12):
            with self.subTest(n):
                r = self.added(n); self.assertIn(n, self.text_of(r))
        self.assertLessEqual({'Max', '林', 'x' * 12, '小' * 12}, set(self.roster()))

    def test_whitespace_hash_slash_rejected(self):
        """守卫：带空白、#、/ 的名字被拒，名单不变。"""
        before = self.roster()
        for bad in ('a b', 'a\tb', 'a#b', 'a/b', '#Max', '/Max'):
            with self.subTest(bad): self.assertIs(self.add(bad)['ok'], False, bad)
        self.assertEqual(self.roster(), before)

    def test_at_sign_rejected(self):
        """@ 会和“@名字”的直达写法冲突：被拒。"""
        self.added('Okay')   # 对照：合规的能建
        before = self.roster()
        for bad in ('a@b', '@Max', 'Max@'):
            with self.subTest(bad):
                r = self.add(bad); self.assertIs(r['ok'], False, f'{bad!r} 应当被拒：{r}')
        self.assertEqual(self.roster(), before)

    def test_longer_than_twelve_rejected(self):
        """名字最多 12 个字符：13 个、20 个都被拒，回执说明原因。"""
        self.added('y' * 12)   # 对照：正好 12 个能建
        before = self.roster()
        for bad in ('y' * 13, '林' * 13, 'z' * 20):
            with self.subTest(bad):
                r = self.add(bad); self.assertIs(r['ok'], False, f'{len(bad)} 个字符的名字应当被拒：{r}')
                self.assertTrue(str(r.get('error') or r.get('msg') or '').strip(), r)
        self.assertEqual(self.roster(), before)

    def test_active_name_is_unique_across_the_instance(self):
        """守卫：全实例唯一——同项目、别的项目都不能再建同名的在岗成员。"""
        self.added('Max')
        side = self.e.work / 'side'; A.git_repo(side, self.e.base / 'side.git')
        self.assertIs(self.add('Max')['ok'], False, '同项目重名')
        self.assertIs(self.add('Max', repo=str(side))['ok'], False, '别的项目重名')
        self.assertIs(self.add('Sid', repo=str(side))['ok'], True, '对照：别的项目里不重名的能建')
        self.assertEqual(self.roster().count('Max'), 1)

    def test_retired_member_does_not_hold_the_name(self):
        """退场的成员不占名字：同名可以再建，新成员在名单上、能直达。"""
        self.added('Tom')
        r = self.turn(['member', '--do', 'retire', '--name', 'Tom', '--why', '不用了'])[0]; self.assertIs(r['ok'], True, r)
        self.assertNotIn('Tom', self.roster(), '对照：退场的不在名单上')
        r = self.add('Tom', intro='新来的')
        self.assertIs(r['ok'], True, f'退场的成员不占名字，Tom 应当能再建：{r}')
        self.assertEqual(self.roster().count('Tom'), 1)
        self.direct('Tom')


# ================= 约定 2：没给名字，服务从名字表里取 =================
class AutoName(Names):
    def auto(self, **kw):
        """不给名字建一个成员。返回 (服务给的名字, 回执)。名字从名单的前后差里认，不猜回执的写法。"""
        before = self.roster()
        r = self.add(None, **kw)
        self.assertIs(r['ok'], True, f'没给名字也应当建成（服务从名字表里取）：{r}')
        new = [n for n in self.roster() if n not in before]
        self.assertEqual(len(new), 1, f'名单上应当正好多一个人：{new}')
        return new[0], r

    def check_shape(self, name):
        self.assertTrue(1 <= len(name) <= 12, name)
        self.assertIsNone(FORBIDDEN.search(name), name)
        self.assertIsNone(PLACEHOLDER.search(name), f'{name} 还是占位名')
        self.assertNotIn('proj', name, '名字不该是项目短名拼出来的')
        self.assertFalse(name.startswith('临时'), name)

    def test_no_name_gets_one_from_the_table_and_receipt_says_it(self):
        name, r = self.auto()
        self.check_shape(name)
        self.assertIn(name, self.text_of(r), '回执里写明给了什么名字')

    def test_chinese_instance_gets_chinese_name(self):
        name, _ = self.auto()
        self.assertIsNotNone(CJK.search(name), f'中文实例取中文名，拿到的是 {name!r}')

    def test_two_unnamed_members_get_different_free_names(self):
        self.added('Max')
        a, _ = self.auto(); b, _ = self.auto()
        self.assertNotEqual(a, b)
        for n in (a, b): self.check_shape(n); self.assertNotEqual(n, 'Max', '不取已被占用的名字')
        self.assertEqual(len(set(self.roster())), len(self.roster()), '名单上没有重名')

    def test_auto_name_works_as_direct_prefix_and_signature(self):
        """服务给的名字就是它的名字：名单上那一行以它开头，用它开头的话直达，它的回报署这个名字。"""
        name, _ = self.auto(title='文案')
        self.lead(name)
        self.assertTrue(self.row(name).startswith(name))
        t = self.direct(name)
        _, dm = self.report(t, uniq('写好了'))
        self.assertTrue(dm.startswith(f'【{name}'), dm[:60])

    def test_auto_named_member_has_no_rename_hint(self):
        name, _ = self.auto()
        self.assertIsNone(HINT.search(self.row(name)), '名字表里取的不是占位名，不提示起名')


class AutoNameEnglish(Names):
    LANG = 'en'

    def test_english_instance_gets_english_name(self):
        before = self.roster()
        r = self.add(None, intro='writes posts', objective='ship three a week')
        self.assertIs(r['ok'], True, f'没给名字也应当建成：{r}')
        new = [n for n in self.roster() if n not in before]
        self.assertEqual(len(new), 1, new)
        name = new[0]
        self.assertTrue(name.isascii() and re.fullmatch(r'[A-Za-z][A-Za-z0-9._-]{0,11}', name), f'英文实例取英文名，拿到的是 {name!r}')
        self.assertIsNone(PLACEHOLDER.search(name)); self.assertNotIn('proj', name)
        self.assertIn(name, self.text_of(r))

    def test_given_name_still_kept_on_english_instance(self):
        """守卫：英文实例上给了名字照用。"""
        self.added('Max'); self.assertIn('Max', self.roster())


# ================= 约定 3：/members 和成员详情 =================
class Roster(WithMax):
    def test_members_line_starts_with_name_then_duty_project_status(self):
        """守卫：/members 里一个成员一行，以名字开头，后面有职责、所属项目、状态。"""
        self.added('Kid', title='文案')
        text = self.listing(); rows = self.rows(text, ['Max', 'Kid'])
        for name, duty in (('Max', '宣发经理'), ('Kid', '文案')):
            with self.subTest(name):
                self.assertIn(name, rows, text); line = rows[name]
                self.assertTrue(line.startswith(name))
                self.assertIn(duty, line); self.assertIn('proj', line)
                self.assertLess(line.index(duty), line.index('proj'), '职责在所属项目前面')
                self.assertRegex(line, r'闲着|空闲|在岗|在忙|在跑|在做|在干|待命|等', '有状态')
        self.assertIn('负责人', rows['Max'], '主负责人看得出来')

    def test_members_status_shows_what_it_is_doing(self):
        """守卫：成员有任务在跑时，名单上它那一行的状态变了。"""
        idle = self.row('Max')
        t = self.direct('Max')
        try: self.t.update(t['id'], status='running')
        except Exception as e: self.fail(repr(e))
        self.assertNotEqual(self.row('Max'), idle)

    def test_card_row_has_name_duty_project(self):
        """守卫：卡片上每人一块，以名字开头，带职责和项目；按钮值是名字。"""
        card, _ = self.card()
        blocks = [n.get('content', '') for n in walk(card) if n.get('tag') == 'markdown']
        mine = [b for b in blocks if b.replace('**', '').startswith('Max')]
        self.assertEqual(len(mine), 1, blocks)
        self.assertIn('宣发经理', mine[0]); self.assertIn('proj', mine[0])
        self.assertIn('Max', self.roster())

    def test_member_detail_starts_with_name_and_has_duty_project_status(self):
        """守卫：成员详情同理。"""
        r = self.show('Max'); self.assertIs(r['ok'], True, r)
        msg = str(r.get('msg') or '')
        self.assertTrue(msg.startswith('Max'), msg[:80])
        for s in ('宣发经理', 'proj', '管宣发的'): self.assertIn(s, msg)
        self.assertRegex(msg, r'在岗|闲着|空闲|在忙|在跑')

    def test_no_hint_for_properly_named_members(self):
        """守卫：没有占位名成员时，名单里没有起名的提示。"""
        self.assertIsNone(HINT.search(self.row('Max')))
        card, _ = self.card()
        mine = [n.get('content', '') for n in walk(card) if n.get('tag') == 'markdown' and str(n.get('content', '')).replace('**', '').startswith('Max')]
        self.assertEqual(len(mine), 1, mine); self.assertIsNone(HINT.search(mine[0]))

    def test_only_owner_sees_the_roster(self):
        """守卫：名单只给主人。"""
        said = self.tell('/members', sender=A.MATE, chat='oc_m')
        self.assertNotIn('宣发经理', said)


# ================= 约定 4：改名 =================
class Rename(WithMax):
    def test_rename_is_in_help(self):
        self.assertRegex(self.help_text(), r'rename|改名', '改名的写法要写进帮助（/help 或 tasks.py member --help）')

    def test_new_name_reaches_same_member_old_name_does_not(self):
        t = self.direct('Max')
        self.rename('Max', 'Lin')
        names = self.roster(); self.assertIn('Lin', names); self.assertNotIn('Max', names)
        t2 = self.direct('Lin')
        self.assertEqual(t2['id'], t['id'], '新名字开头的话进它原来那个任务：任务和会话跟着成员走')
        self.not_direct('Max')
        text, ts, said, ctrl = self.reach('@Lin ')
        self.assertEqual([x['id'] for x in ts], [t['id']], '@新名字 也直达'); self.assertFalse(ctrl)

    def test_talk_follows_new_name(self):
        t = self.direct('Max')
        self.rename('Max', 'Lin')
        said = self.tell('/talk Lin'); self.assertIn('Lin', said)
        text, ts, _, ctrl = self.reach('')
        self.assertEqual([x['id'] for x in ts], [t['id']], '对话中不加前缀的话送给改名后的同一个成员'); self.assertFalse(ctrl)
        self.tell('/back')
        self.tell('/talk Max')
        text, ts, _, _ = self.reach('')
        self.assertEqual(ts, [], '旧名字进不了对话')

    def test_profile_follows(self):
        before = self.show('Max'); self.assertIs(before['ok'], True, before)
        self.rename('Max', 'Lin')
        after = self.show('Lin'); self.assertIs(after['ok'], True, f'用新名字看得到成员详情：{after}')
        msg = str(after.get('msg') or '')
        self.assertTrue(msg.startswith('Lin'), msg[:80])
        for s in ('宣发经理', '管宣发的', '每周发三条', 'proj', '主负责人'): self.assertIn(s, msg, '档案跟着走')
        self.assertIs(self.show('Max')['ok'], False, '旧名字查不到成员了')
        self.assertTrue(self.row('Lin').startswith('Lin')); self.assertIn('宣发经理', self.row('Lin'))

    def test_still_project_lead_after_rename(self):
        """主负责人改名后还是这个项目的主负责人：它的回报照旧直达主人。"""
        self.rename('Max', 'Lin')
        t = self.direct('Lin')
        _, dm = self.report(t, uniq('弄好了'))
        self.assertTrue(dm.startswith('【Lin'), dm[:60])
        said = self.tell('/projects'); self.assertIn('Lin', said); self.assertNotIn('Max', said)

    def test_triggers_follow(self):
        key = uniq('k')
        argv = lambda who: ['trigger', '--do', 'add', '--member', who, '--when', '每 30 分钟', '--session', '新开', '--name', 'n-' + key, '--key', key]
        r1 = self.turn(argv('Max'), stdin='看一眼数据')[0]; self.assertIs(r1['ok'], True, r1); ref = r1.get('ref'); self.assertTrue(ref, r1)
        self.rename('Max', 'Lin')
        lst = str(self.turn(['trigger', '--do', 'list'])[0].get('msg') or '')
        line = [l for l in lst.split('\n') if ref in l]
        self.assertEqual(len(line), 1, lst); self.assertIn('Lin', line[0]); self.assertNotIn('Max', line[0]); self.assertIn('active', line[0])
        r2 = self.turn(argv('Lin'), stdin='看一眼数据')[0]
        self.assertEqual((r2.get('ok'), r2.get('ref'), r2.get('changed')), (True, ref, 'none'), f'同一把键还是原来那条触发器：{r2}')
        self.assertIn(ref, str(self.show('Lin').get('msg') or ''))
        r3 = self.turn(argv('Max'), stdin='看一眼数据')[0]; self.assertIs(r3['ok'], False, '旧名字下挂不了触发器')

    def approved_read(self):
        """主人给 Max 批一条项目外的读权限。返回成员详情里“权限”那一行。"""
        out = self.e.base / 'acc-shared'; out.mkdir(exist_ok=True)
        r = self.turn(['member', '--do', 'set', '--name', 'Max', '--read', str(out), '--why', '要看共享资料'])[0]; self.assertIs(r['ok'], True, r)
        m = re.search(r'权限请求 (p\d+)', self.text_of(r)); self.assertTrue(m, r)
        self.assertRegex(self.tell('/allow ' + m.group(1)), '允许')
        return str(out), self.perm_line('Max')

    def perm_line(self, name):
        r = self.show(name); self.assertIs(r['ok'], True, r)
        hit = [l for l in str(r.get('msg') or '').split('\n') if str(self.e.base / 'acc-shared') in l]
        self.assertEqual(len(hit), 1, r)
        return hit[0]

    def test_approved_read_permission_is_shown(self):
        """守卫：主人批过的项目外读权限在成员详情里看得到。"""
        path, line = self.approved_read(); self.assertIn(path, line)

    def test_approved_permissions_follow(self):
        _, before = self.approved_read()
        self.rename('Max', 'Lin')
        self.assertEqual(self.perm_line('Lin'), before, '已批的权限一条不少')
        self.assertNotRegex(self.tell('/perms'), r'p\d+.*(Max|Lin)', '改名不让已批的权限重新去问主人')

    def always_rule(self):
        """Max 的任务申请读一个路径，主人点总是允许。返回 (Max 的任务, 路径)。"""
        p = self.e.base / 'acc-note.md'; p.write_text('核对材料', encoding='utf-8')
        t = self.direct('Max')
        try: self.t.update(t['id'], status='running')
        except Exception as e: self.fail(repr(e))
        r = self.read_grant(t, str(p))
        m = re.search(r'权限请求 (p\d+)', r); self.assertTrue(m, r)
        self.assertIn('总是允许', self.tell('/always ' + m.group(1)))
        return t, str(p)

    def read_grant(self, t, path):
        """成员的任务进程里跑 python3 tasks.py grant（服务按任务记录认出是哪个成员）。"""
        self.b.grant(os.getpid(), {'task': t['id']})
        try: r = self.run_cmd(['grant', '--read', path, '--why', '核对材料'])
        finally: self.b.ungrant(os.getpid())
        return r.stdout + r.stderr

    def test_always_allow_rule_is_bound_to_member(self):
        """守卫：总是允许的规则绑在成员身上，下一次不再问。"""
        t, path = self.always_rule()
        self.assertNotIn('权限请求', self.read_grant(t, path))
        self.assertIn('Max', self.tell('/perms'))

    def test_always_allow_rule_follows(self):
        t, path = self.always_rule()
        self.rename('Max', 'Lin')
        out = self.read_grant(t, path)
        self.assertNotIn('权限请求', out, '总是允许的规则跟着成员走，改名后不重新问')
        rules = self.tell('/perms'); self.assertIn('Lin', rules); self.assertNotIn('Max', rules)

    def test_quote_reply_and_signature_follow(self):
        """改名前它发的话，主人引用回复仍然送到它；改名后的回报署新名字。"""
        t = self.direct('Max')
        mid, dm = self.report(t, uniq('第一版好了'))
        self.assertTrue(dm.startswith('【Max · 宣发经理】'), dm[:60]); self.assertTrue(mid)
        self.rename('Max', 'Lin')
        words = uniq('引用着回'); n = len(self.e.streams)
        self.tell(words, parent=mid)
        self.assertEqual([x['id'] for x in self.landed(words)], [t['id']], '引用回复送回同一个成员的同一个任务')
        self.assertEqual(len(self.e.streams), n, '引用回复不进主控')
        _, dm2 = self.report(t, uniq('第二版好了'))
        self.assertTrue(dm2.startswith('【Lin · 宣发经理】'), dm2[:60]); self.assertNotIn('Max', dm2.split('\n')[0])

    def test_handoff_follows(self):
        self.rename('Max', 'Lin')
        words = uniq('把价格表重写一遍')
        self.turn(['handoff', '--to', 'Lin', '--title', '重写价格表'], stdin='背景：上周说过', words=words)
        self.assertEqual(len(self.landed(words)), 1, 'handoff --to 新名字：主人的原话到这个成员')
        words2 = uniq('再改一下登录页')
        self.turn(['handoff', '--to', 'Max', '--title', '处理登录页'], stdin='背景', words=words2)
        self.assertEqual(self.landed(words2), [], 'handoff --to 旧名字送不到')
        words3 = uniq('缺标题的一件')
        r = self.turn(['handoff', '--to', 'Lin'], stdin='背景', words=words3)[0]
        self.assertIs(r['ok'], False, r)
        self.assertEqual(self.landed(words3), [], '不带 --title 送不到')

    def test_taken_invalid_and_unknown_names_refused(self):
        self.added('Kid', title='文案')
        self.rename('Kid', 'Kim')   # 对照：改名本身办得成
        base = sorted(self.roster())
        for old, new, why in (('Kim', 'Max', '已被占用的名字'), ('Kim', 'y' * 13, '超过 12 个字符'), ('Kim', 'a@b', '带 @'), ('Kim', 'a#b', '带 #'),
                              ('没这个人', 'Zed', '旧名字不存在'), ('Kid', 'Zed', '改名前的旧名字')):
            with self.subTest(why):
                after, said = self.try_rename(old, new)
                self.assertEqual(sorted(after), base, f'{why}：应当被拒，名单不变')
        self.assertIn('宣发经理', str(self.show('Max').get('msg') or ''), 'Max 还是原来那个 Max')
        self.direct('Kim'); self.direct('Max')

    def test_refusing_taken_name_says_why(self):
        self.added('Kid')
        self.rename('Kid', 'Kim')
        after, said = self.try_rename('Kim', 'Max')
        self.assertIn('Kim', after)
        self.assertRegex(said, r'Max', '拒绝时说明哪个名字被占了')

    def test_only_owner_renames(self):
        self.added('Kid')
        self.rename('Kid', 'Kim')   # 对照：主人改得成
        base = sorted(self.roster())
        for who in (dict(sender=A.MATE, chat='oc_m'), dict(sender=A.MATE, chat='oc_g', chat_type='group')):
            with self.subTest(who):
                after, _ = self.try_rename('Kim', 'Eve', **who)
                self.assertEqual(sorted(after), base, '同事改不了成员的名字')

    def test_rename_several_times(self):
        t = self.direct('Max')
        self.rename('Max', 'Lin'); self.rename('Lin', 'Ann'); self.rename('Ann', 'Eve')
        self.assertEqual(self.direct('Eve')['id'], t['id'])
        for old in ('Max', 'Lin', 'Ann'): self.not_direct(old)


# ================= 约定 5：升级 =================
def old_member(name, repo, parent, title='', intro='老成员', **kw):
    """origin/main 格式的一条成员记录。"""
    return dict({'name': name, 'template': '执行', 'role': '开发', 'agent': 'claude', 'model': '', 'effort': '', 'repo': repo, 'project': 'proj', 'line': '',
                 'parent': parent, 'perms': None, 'session': '接着', 'token': {}, 'status': 'active', 'created': time.time() - 30 * 86400, 'by': '主控',
                 'intro': intro, 'goal': '把活做好', 'persona': '', 'title': title, 'about': intro}, **kw)


class Upgrade(Names):
    """老实例：状态文件是 origin/main 的格式，Max 是主负责人，另有两个占位名成员；服务照平时那样起来（跑启动时的迁移）。"""
    def setUp(self):
        super().setUp()
        st = self.e.inst / 'state'
        members = {m['name']: m for m in (old_member('Max', self.repo, '主人', '宣发经理', '管宣发的'),
                                           old_member(OLD_LEAD, self.repo, 'Max', '项目负责人', 'proj 项目的负责人，原来项目经理会话里的事由它接手', by='升级（5.0）'),
                                           old_member(OLD_SCHED, self.repo, 'Max', '', '每天写日报', by='升级'))}
        (st / 'members.json').write_text(json.dumps({'members': members, 'approvals': [], 'seq': 0}, ensure_ascii=False, indent=1), encoding='utf-8')
        (st / 'projects.json').write_text(json.dumps({'proj': {'lead': 'Max', 'repo': self.repo, 'by': '主人', 'at': time.time() - 30 * 86400}}, ensure_ascii=False, indent=1), encoding='utf-8')
        self.k0 = len(self.e.sent)
        try: self.b.migrate_start(); self.b.upgrade_tick()
        except Exception as e: self.fail(f'老状态上服务起不来：{e!r}')
        self.all = ['Max', OLD_LEAD, OLD_SCHED]

    def test_placeholder_names_are_not_changed(self):
        """守卫：升级后名字不自动改，照旧能直达、能进对话。"""
        self.assertEqual(sorted(self.roster()), sorted(self.all))
        for n in (OLD_LEAD, OLD_SCHED): self.direct(n)
        self.assertIn(OLD_SCHED, self.tell('/talk ' + OLD_SCHED))
        rows = self.rows(self.listing(), self.all)
        self.assertEqual(sorted(rows), sorted(self.all))

    def test_text_roster_hints_on_placeholder_rows_only(self):
        text = self.listing(); rows = self.rows(text, self.all)
        self.assertEqual(sorted(rows), sorted(self.all), text)
        for n in (OLD_LEAD, OLD_SCHED):
            self.assertRegex(rows[n], HINT, f'占位名成员 {n} 那一行要多一句起名的提示：{text!r}')
        self.assertNotRegex(rows['Max'], HINT, '有名字的成员不提示')
        self.assertEqual(len(HINT.findall(rows[OLD_LEAD])), len(HINT.findall(rows[OLD_SCHED])), '每个占位名成员一句')

    def test_card_roster_also_hints(self):
        card, said = self.card()
        blocks = [n.get('content', '') for n in walk(card) if n.get('tag') == 'markdown']
        for n in (OLD_LEAD, OLD_SCHED):
            mine = [b for b in blocks if b.replace('**', '').startswith(n)]
            self.assertEqual(len(mine), 1, blocks)
            self.assertRegex(mine[0], HINT, f'卡片上 {n} 那一块也要有起名的提示')
        self.assertNotRegex([b for b in blocks if b.replace('**', '').startswith('Max')][0], HINT)

    def test_hint_is_never_pushed(self):
        """守卫：提示只在名单里，服务不主动推：起来之后、几轮定时检查之后、直达和回报里都没有。"""
        for _ in range(3): self.e.tick(); self.b.delivery_tick(); self.e.drain()
        t = self.direct(OLD_SCHED)
        self.tell('/projects'); self.tell('/todo'); self.tell('/status')
        pushed = [str(c) for _, a, c in self.e.sent[self.k0:] if HINT.search(str(c)) or HINT.search(str(a or ''))]
        self.assertEqual(pushed, [])

    def test_hint_goes_away_after_rename(self):
        self.rename(OLD_SCHED, '小林')
        names = ['Max', OLD_LEAD, '小林']
        text = self.listing(); rows = self.rows(text, names)
        self.assertEqual(sorted(rows), sorted(names), text)
        self.assertNotRegex(rows['小林'], HINT, '起了名字就不再提示')
        self.assertRegex(rows[OLD_LEAD], HINT, '另一个占位名成员的提示还在')
        self.direct('小林'); self.not_direct(OLD_SCHED)

    def test_new_unnamed_member_after_upgrade_gets_table_name(self):
        """升级后的实例上新建成员不给名字：从名字表里取，不是占位名，也不提示。"""
        before = self.roster()
        r = self.add(None); self.assertIs(r['ok'], True, f'没给名字也应当建成：{r}')
        new = [n for n in self.roster() if n not in before]
        self.assertEqual(len(new), 1, new)
        self.assertIsNone(PLACEHOLDER.search(new[0]), new[0])
        self.assertNotRegex(self.row(new[0]), HINT)


# ================= 约定 6：直达前缀、引用回复、handoff、回报署名都用名字 =================
class UsesNames(WithMax):
    def test_colon_and_at_prefix_reach_member(self):
        """守卫：“名字：”和“@名字 ”开头的话原样直达，主控不经手。"""
        t = self.direct('Max')
        text, ts, _, ctrl = self.reach('@Max ')
        self.assertEqual([x['id'] for x in ts], [t['id']]); self.assertFalse(ctrl)

    def test_comma_prefix_reaches_member(self):
        """约定里的例子：“Max，帮我看下……”——名字后面跟逗号也是直达前缀，其余一字不动。"""
        words = '帮我看下 ' + uniq('首页') + '，别动登录页'
        _, ts, said, ctrl = self.reach('Max，', words)
        self.assertEqual(len(ts), 1, f'“Max，…”应当直达 Max（服务回的：{said!r}）'); self.assertFalse(ctrl)

    def test_unknown_name_prefix_goes_to_controller(self):
        """守卫：不是成员名的前缀不当直达。"""
        text, ts, _, ctrl = self.reach('没有这个人：')
        self.assertEqual(ts, []); self.assertTrue(ctrl)

    def test_report_is_signed_with_name_and_duty(self):
        """守卫：成员的回报开头一行署“【名字 · 职责】”。"""
        t = self.direct('Max')
        _, dm = self.report(t, uniq('做好了'))
        self.assertTrue(dm.startswith('【Max · 宣发经理】\n'), dm[:60])

    def test_quote_reply_reaches_the_member_who_said_it(self):
        """守卫：引用成员的那条话回复，送回这个成员，不进主控。"""
        t = self.direct('Max')
        mid, _ = self.report(t, uniq('做好了'))
        words = uniq('引用着回'); n = len(self.e.streams)
        self.tell(words, parent=mid)
        self.assertEqual([x['id'] for x in self.landed(words)], [t['id']]); self.assertEqual(len(self.e.streams), n)

    def test_handoff_to_name_delivers_owner_words_verbatim(self):
        """守卫：主控 handoff --to 名字，主人的原话到这个成员；写不存在的名字送不到。"""
        words = uniq('把首页的价格表重写一遍，\n  要有三档')
        self.turn(['handoff', '--to', 'Max', '--title', '重写价格表'], stdin='背景：上周说过', words=words)
        ts = self.landed(words); self.assertEqual(len(ts), 1)
        self.assertEqual(ts[0]['id'], self.direct('Max')['id'], '和直达进的是同一个成员的任务')
        words2 = uniq('另一件事')
        self.turn(['handoff', '--to', '没有这个人', '--title', '另一件事'], stdin='背景', words=words2)
        self.assertEqual(self.landed(words2), [])
        words3 = uniq('缺标题的另一件')
        r = self.turn(['handoff', '--to', 'Max'], stdin='背景', words=words3)[0]
        self.assertIs(r['ok'], False, r)
        self.assertEqual(self.landed(words3), [], '不带 --title：回执拒收，原话送不到')

    def test_subordinate_report_is_attributed_by_name_to_its_upper(self):
        """守卫：下级的回报交给上级成员，署下级的名字，不直接发主人。"""
        self.added('Kid', title='文案')
        up = self.direct('Max')
        try: self.t.update(up['id'], status='running')
        except Exception as e: self.fail(repr(e))
        t = self.direct('Kid'); body = uniq('稿子好了'); k = len(self.calls)
        try:
            self.t.update(t['id'], status='running'); self.t.update(t['id'], status='done', finished=time.time())
            self.t.event(t['id'], 'done', body, body=body, note='')
        except Exception as e: self.fail(repr(e))
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        got = [x for x in self.t.inbox_items(up['id']) if body in str(x.get('text'))]
        self.assertEqual(len(got), 1, '下级的回报进上级成员的收件箱')
        self.assertIn('Kid', str(got[0].get('who')) + str(got[0].get('text')))
        self.assertFalse([r for r in self.calls[k:] if '--user-id' in r['args'] and body in r['stdin']], '不越过上级直接发主人')


if __name__ == '__main__':
    unittest.main()
