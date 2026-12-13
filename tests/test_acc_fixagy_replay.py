"""验收回放（fixagy，2026-12-13）：agy 走 ACP 时带范围又有 shell 的成员，建成员和改范围都要当场拒；不听话的写法也要拦到。

约定（任务书 fixagy-acc）：
1. 改范围（member set）给不带范围的 agy 成员加上 Bash：当场拒，回执说清两条出路（去掉 Bash，或 transport 配 stream-json）；
   被拒后成员档案不动。不涉 shell 的改范围照常能改。
2. 回执跟着实例语言：中文实例中文、英文实例英文。
3. 不听话的写法：别名、大小写写 bash、tools 写成 "Bash(git:*)" 这类限定写法，都要拦到——不能回“建好了”再把名字悄悄丢掉，
   否则主人以为给了 shell，到派活才失败（这次改的就是不等到派活才失败）。

入口：members.command('member', …)。tasks.py member --do add / --do set 认完身份后落到的就是它（ctl 的 member 也走它）。
建成员时写 Bash 的原样写法在 tests/test_members.py 的 AcpScopedShellTest；这里补改范围、语言和不听话的写法。

第二轮（fixagy-acc2）补：权限工具名写进档案前统一规范化（认不出的当场拒并列出可用写法）。Normalization 是这一轮用 ctl
主人路径走过、再回放下来的写法（认不出的名字、空格逗号混写、重复写两遍、非 agy 成员不被误伤、stream-json 带 Bash 能建）；
StreamJsonAlias 按约定 2 的字面写（stream-json 都不拦）。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_members as M  # noqa: E402

VARIANTS = ('bash', 'Bash(git:*)', 'Bash(git status:*)', 'BASH', 'shell', 'run_command')


def _acp(test):
    test.t.T['agents']['agy'].update(transport='acp')
    test.addCleanup(test.t.T['agents']['agy'].pop, 'transport', None)


class ScopeChange(M.Base):
    def test_set_adding_bash_is_refused_and_leaves_the_member_alone(self):
        """不带范围的 agy 成员改范围加 Bash：当场拒；回执带 ACP、shell 和两条出路；成员还是不带范围。"""
        _acp(self)
        self.add('Agy', agent='agy')
        ok, msg = self.cmd('member', do='set', name='Agy', tools='Read Bash', why='要跑命令')
        self.assertFalse(ok, msg)
        for word in ('ACP', 'shell', 'Bash', 'stream-json'):
            self.assertIn(word, msg)
        self.assertFalse(self.M.get(self.me, 'Agy').get('perms'), '被拒了就不该留下半截范围')
        ok, msg = self.cmd('member', do='set', name='Agy', tools='Read Write', why='要改文件')
        self.assertTrue(ok, msg)   # 不涉 shell 的改范围照常

    def test_set_with_variant_shell_spellings_is_refused(self):
        _acp(self)   # 主幕僚补：同上，原先漏设 ACP
        for i, tools in enumerate(VARIANTS):
            with self.subTest(tools=tools):
                self.add(f'Agy{i}', agent='agy')   # 每种写法各一个不带范围的成员
                ok, msg = self.cmd('member', do='set', name=f'Agy{i}', tools='Read Write ' + tools, why='要跑命令')
                self.assertFalse(ok, f'tools 里写 {tools!r} 没被拒：{msg}')


class ScopeChangeEn(ScopeChange):
    LANG = 'en'

    def test_set_adding_bash_receipt_is_english(self):
        """英文实例：回执是英文，不带汉字。"""
        _acp(self)
        self.add('Agy', agent='agy')
        ok, msg = self.cmd('member', do='set', name='Agy', tools='Read Bash', why='run commands')
        self.assertFalse(ok, msg)
        self.assertIn('ACP', msg); self.assertIn('stream-json', msg)
        self.assertNotRegex(msg, r'[\u4e00-\u9fff]')


class VariantSpellings(M.Base):
    def test_add_with_variant_shell_spellings_is_refused(self):
        _acp(self)   # 主幕僚补：只有 ACP+范围+shell 拒（约定“stream-json 都不拦”），这条原先漏设 ACP
        for i, tools in enumerate(VARIANTS):
            with self.subTest(tools=tools):
                ok, msg = self.cmd('member', do='add', name=f'V{i}', agent='agy', repo=self.repo, intro='测试成员',
                                   objective='把活做好', read=self.shared, tools='Read Write ' + tools)
                self.assertFalse(ok, f'tools 里写 {tools!r} 没被拒：{msg}')

    def test_variant_spellings_never_yield_shell(self):
        """退一步的底线：没被拒的那些写法，建出来的成员有效权限里也不能有 shell（派活时按存下来的 tools 翻译）。"""
        _acp(self)
        pc = self.t._mod('permcaps')
        for i, tools in enumerate(VARIANTS):
            with self.subTest(tools=tools):
                ok, _msg = self.cmd('member', do='add', name=f'V{i}', agent='agy', repo=self.repo, intro='测试成员',
                                    objective='把活做好', read=self.shared, tools='Read Write ' + tools)
                if not ok:
                    continue   # 当场拒了，本来就没有成员
                perms = self.M.get(self.me, f'V{i}').get('perms') or {}
                self.assertNotIn('shell.exec', pc.translate_legacy_tools(perms.get('tools') or []), f'{tools!r} 建出来的成员拿到了 shell')


def _tools(test, name):
    return ((test.M.get(test.me, name) or {}).get('perms') or {}).get('tools')


MIXED = ('Read,Bash,Write', 'Read，Bash', 'Read Bash Bash', 'Read Bash bash', 'Read\tBash', 'Read\nBash', 'read write bash')
ALIASES = ('bash', 'BASH', 'Shell', 'run_command', 'execute_command')
CANON_SHELL = ['Read', 'Write', 'Bash']


class Normalization(M.Base):
    """第二轮（fixagy-acc2）：规范化本身的不听话用法——认不出的名字、空格逗号混写、重复写两遍；非 agy 成员不被误伤。"""

    def test_unknown_name_is_refused_wholesale_and_lists_spellings(self):
        """认不出的工具名：整条拒、不留半个成员；回执点出认不出的那个，并列出可用写法、shell 别名和限定写法。"""
        for tools, bad in (('Read Write foo', 'foo'), ('Read Write sH', 'sH'), ('Read Write Bash foo', 'foo'), ('Read,Write,foo', 'foo')):
            with self.subTest(tools=tools):
                ok, msg = self.cmd('member', do='add', name='Unk', agent='agy', repo=self.repo, intro='测试成员', objective='把活做好', tools=tools)
                self.assertFalse(ok, f'tools 里写 {tools!r} 没被拒：{msg}')
                self.assertIn(bad, msg)
                for word in ('可用写法', 'Bash(git:*)', 'Read', 'Write'):
                    self.assertIn(word, msg)
                self.assertIsNone(self.M.get(self.me, 'Unk'), '被拒了就不该留下半个成员')

    def test_agy_unknown_name_is_refused_on_set_and_leaves_the_scope_alone(self):
        """改范围时认不出的名字同样当场拒，成员原来的范围不动。"""
        self.add('Unk2', agent='agy', tools='Read Write')
        ok, msg = self.cmd('member', do='set', name='Unk2', tools='Read Write Bash foo', why='手滑')
        self.assertFalse(ok, msg)
        self.assertIn('foo', msg)
        self.assertEqual(_tools(self, 'Unk2'), ['Read', 'Write'])

    def test_mixed_separators_and_duplicates_normalize_then_get_judged(self):
        """空格、中英逗号、Tab、换行混写，重复写两遍：先归一去重再判定。ACP 下只要带了 shell 就拒（回的是 ACP 的两条出路）；
        不带 shell 的存盘是归一去重后的 canonical 形。"""
        _acp(self)
        for i, tools in enumerate(MIXED):
            with self.subTest(tools=tools):
                ok, msg = self.cmd('member', do='add', name=f'Mix{i}', agent='agy', repo=self.repo, intro='测试成员', objective='把活做好', tools=tools)
                self.assertFalse(ok, f'tools 里写 {tools!r} 没被拒：{msg}')
                self.assertIn('ACP', msg); self.assertIn('stream-json', msg)
                self.assertIsNone(self.M.get(self.me, f'Mix{i}'))
        self.add('MixOk', agent='agy', tools='Read Write read')
        self.assertEqual(_tools(self, 'MixOk'), ['Read', 'Write'], '小写的 read 归一成 Read，重复的去掉')
        self.add('MixOk2', agent='agy', tools='read write')
        self.assertEqual(_tools(self, 'MixOk2'), ['Read', 'Write'])

    def test_bare_shell_alone_is_refused_under_acp(self):
        """最省事的写法：tools 只写一个 Bash（没有读写工具）也要拒；tools 留空是不带范围，不拦。"""
        _acp(self)
        for i, tools in enumerate(('Bash', 'bash', 'Shell')):
            with self.subTest(tools=tools):
                ok, msg = self.cmd('member', do='add', name=f'Only{i}', agent='agy', repo=self.repo, intro='测试成员', objective='把活做好', tools=tools)
                self.assertFalse(ok, f'tools 里写 {tools!r} 没被拒：{msg}')
                self.assertIn('stream-json', msg)
        self.add('Bare', agent='agy')   # 不写 tools 就是不带范围（ctl 的 --tools 留空也不带）
        self.assertIsNone(self.M.get(self.me, 'Bare').get('perms'), '不带范围')

    def test_set_adding_bash_twice_or_with_unknown_is_still_refused(self):
        """改范围的不听话写法：重复写两遍 Bash、和认不出的名字混着写，都拒；被拒后档案不动。"""
        _acp(self)
        self.add('Twice', agent='agy')
        for tools in ('Read Bash Bash', 'Read bash BASH', 'Read Write Bash foo'):
            with self.subTest(tools=tools):
                ok, msg = self.cmd('member', do='set', name='Twice', tools=tools, why='要跑命令')
                self.assertFalse(ok, f'tools 里写 {tools!r} 没被拒：{msg}')
                self.assertFalse(self.M.get(self.me, 'Twice').get('perms'), '被拒了就不该留下半截范围')

    def test_claude_members_are_not_blocked_by_the_agy_rule(self):
        """非 agy 成员不被误伤：实例里 agy 配的是 ACP，claude 成员带 Bash 照常能建；别名、大小写归一成 Bash，
        Bash(...) 限定（括号里带空格）原样留成一个工具名；认不出的照样整条拒。"""
        _acp(self)
        # 认不出的先查：负责人名下最多 8 个在岗下级，占满以后回的是上限那条，看不到这条
        for tools in ('Read Write foo', 'Read Write Bash foo'):
            with self.subTest(tools=tools):
                ok, msg = self.cmd('member', do='add', name='ClUnk', agent='claude', repo=self.repo, intro='测试成员', objective='把活做好', tools=tools)
                self.assertFalse(ok, f'tools 里写 {tools!r} 没被拒：{msg}')
                self.assertIn('foo', msg)
                self.assertIsNone(self.M.get(self.me, 'ClUnk'))
        for i, alias in enumerate(ALIASES + ('Bash',)):
            with self.subTest(alias=alias):
                self.add(f'Cl{i}', agent='claude', tools=f'Read Write {alias}')
                self.assertEqual(_tools(self, f'Cl{i}'), CANON_SHELL)
        self.add('ClMix', agent='claude', tools='Read,Bash,Write')
        self.assertEqual(_tools(self, 'ClMix'), ['Read', 'Bash', 'Write'], '逗号拆开后按书写顺序存')
        self.add('ClDup', agent='claude', tools='Read Bash bash')
        self.assertEqual(_tools(self, 'ClDup'), ['Read', 'Bash'], '写两遍（一遍小写）只留一个 Bash')

    def test_claude_qualified_spelling_is_kept_as_one_tool(self):
        """claude 成员的 Bash(...) 限定写法：括号里带空格也留成一个工具名，原样存盘（不拆、不丢限定）。
        单独一条：负责人名下最多 8 个在岗下级，别的写法已占满。"""
        _acp(self)
        for name, tools, stored in (('ClQ', 'Read Write Bash(git status:*)', 'Bash(git status:*)'), ('ClQ2', 'Read Write Bash(git:*)', 'Bash(git:*)')):
            self.add(name, agent='claude', tools=tools)
            self.assertEqual(_tools(self, name), ['Read', 'Write', stored])

    def test_agy_on_stream_json_with_canonical_bash_is_created(self):
        """第二条出路走得通：transport 配 stream-json 后 agy 成员带 canonical 的 Bash 能建，存盘是 Bash。"""
        self.add('Sj', agent='agy', tools='Read Write Bash')
        self.assertEqual(_tools(self, 'Sj'), CANON_SHELL)


class NormalizationEn(M.Base):
    LANG = 'en'

    def test_refusals_are_english(self):
        """英文实例：认不出、ACP 拒、改范围拒的回执都是英文，不带汉字。"""
        _acp(self)
        ok, msg = self.cmd('member', do='add', name='Unk', agent='agy', repo=self.repo, intro='test member', objective='do the work', tools='Read Write foo')
        self.assertFalse(ok, msg)
        for word in ('foo', 'Bash(git:*)', 'shell'):
            self.assertIn(word, msg)
        self.assertNotRegex(msg, r'[\u4e00-\u9fff]')
        ok, msg = self.cmd('member', do='add', name='Sh', agent='agy', repo=self.repo, intro='test member', objective='do the work', tools='Read Write Bash')
        self.assertFalse(ok, msg)
        for word in ('ACP', 'shell', 'Bash', 'stream-json'):
            self.assertIn(word, msg)
        self.assertNotRegex(msg, r'[\u4e00-\u9fff]')
        self.add('Plain', agent='agy')
        ok, msg = self.cmd('member', do='set', name='Plain', tools='Read bash', why='run commands')
        self.assertFalse(ok, msg)
        self.assertIn('ACP', msg); self.assertIn('stream-json', msg)
        self.assertNotRegex(msg, r'[\u4e00-\u9fff]')


class StreamJsonAlias(M.Base):
    def test_agy_alias_spelling_on_stream_json_is_not_blocked(self):
        """约定 2 的字面：不带 shell、不带范围、stream-json 都不拦；这一轮的说明：各家 shell 别名认成 shell。
        别名认成 shell 就是 Bash，stream-json 下该和 claude 成员写 Shell 一样能建、存盘归一成 Bash。
        现在当场拒（fixagy-acc2 第二轮验收发现，现为红）：主人在 ACP 下按回执把 transport 配成 stream-json、原样再发一遍，还是被拒。"""
        for i, alias in enumerate(ALIASES + ('bash', 'BASH')):
            with self.subTest(alias=alias):
                self.add(f'A{i}', agent='agy', tools=f'Read Write {alias}')
                self.assertEqual(_tools(self, f'A{i}'), CANON_SHELL)


if __name__ == '__main__':
    unittest.main()
