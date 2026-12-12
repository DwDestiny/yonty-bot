"""成员别名和自动起名的验收回放（names-acc2）。

Input:  test_accept_flow 的临时实例（scaffold 生成；Claude、systemd、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的验收测试，只看约定：给已退场成员加别名的回执说的是加别名；/projects init 不写成员名时，内置名字表里被在岗成员别名占着的名字要跳过，成员要建得成；群里发 /member alias、/member unalias（参数不全也一样）的回执说的是别名自己的规矩，不借改名的说法（names-acc3）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_members as TM  # noqa: E402
from bases import OWNER  # noqa: E402


class RetiredMemberAliasReceiptTest(TM.Base):
    """给已退场成员加别名（主人私聊发 /member alias）：回执说的是加别名，不借改名的说法，别名也不生效。"""

    def _say(self, text):
        n = len(self.e.sent)
        self.b.dispatch(self.e.ev(text, sender=OWNER, chat='oc_p', chat_type='p2p'))
        self.e.drain()
        return '\n'.join(str(c) for a, _, c in self.e.sent[n:] if a == 'reply')

    def test_alias_slash_on_retired_member_talks_about_alias(self):
        self.add('Max')
        ok, msg = self.cmd('member', do='retire', name='Max', why='不要了')
        self.assertTrue(ok, msg)
        out = self._say('/member alias Max 小马')
        if self.LANG == 'en':
            self.assertIn('alias', out.lower(), out)
            self.assertNotIn('renam', out.lower(), out)
        else:
            self.assertIn('别名', out, out)
            self.assertNotIn('改名', out, out)
        self.assertIsNone(self.M.resolve(self.me, '小马'), '退场成员的别名不该认')
        self.assertFalse((self.M.get(self.me, 'Max') or {}).get('aliases'), '退场成员不该被写上别名')


class RetiredMemberAliasReceiptEnTest(RetiredMemberAliasReceiptTest):
    """英文实例：一样过，回执是英文。"""

    LANG = 'en'


class GroupAliasReceiptShortArgsTest(TM.Base):
    """主人在群里发参数不全的 /member alias、/member unalias：回执也要说别名自己的规矩（主人私聊），不借改名的说法。"""

    def _say(self, text):
        n = len(self.e.sent)
        self.b.dispatch(self.e.ev(text, sender=OWNER, chat='oc_g', chat_type='group'))
        self.e.drain()
        return '\n'.join(str(c) for a, _, c in self.e.sent[n:] if a == 'reply')

    def test_group_alias_receipt_without_full_args_talks_about_alias(self):
        self.add('Max')
        for cmd in ('/member alias', '/member unalias', '/member alias Max', '/member unalias Max'):
            out = self._say(cmd)
            self.assertIn('alias', out.lower(), f'{cmd} 在群里：{out}')
            self.assertNotIn('改名' if self.LANG != 'en' else 'rename', out, f'{cmd} 在群里：{out}')


class GroupAliasReceiptShortArgsEnTest(GroupAliasReceiptShortArgsTest):
    """英文实例：一样过。"""

    LANG = 'en'


class AutoNameSkipsAliasTest(TM.Base):
    """/projects init 不写成员名：服务从内置名字表取名字，被别人的别名占着的要跳过。"""

    def test_projects_init_without_name_skips_name_taken_by_alias(self):
        repo = self.e.work / 'other'
        A.git_repo(repo, self.e.base / 'other.git')
        lead = self.M.lead_of(self.me, 'proj')
        # 名字表里第一个没被在岗成员占着的名字：不写成员名时服务本来会挑它
        taken_alias = next(n for n in self.t.tr('member.names').split() if not self.M.taken(self.me, n))
        ok, msg = self.M.alias_add(self.me, lead['name'], taken_alias, by='小王')
        self.assertTrue(ok, msg)
        r = self.b.service_command(self.e.ev(f'/projects init {repo}'))
        made = self.M.lead_of(self.me, 'other')
        self.assertTrue(made, f'不写成员名，主负责人没建成：{r}')
        self.assertNotEqual(self.M.display(made), taken_alias, f'挑了被别名占着的名字：{r}')
        self.assertNotEqual(made['name'], lead['name'], '别名不该把新成员认到别的成员上')
        self.assertEqual(self.M.resolve(self.me, taken_alias), lead['name'], '别名还是认到原来那个成员')


class AutoNameSkipsAliasEnTest(AutoNameSkipsAliasTest):
    """英文实例：一样过，名字从英文名字表取。"""

    LANG = 'en'


if __name__ == '__main__':
    unittest.main()
