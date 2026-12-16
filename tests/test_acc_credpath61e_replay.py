"""验收回放（acc-credpath61e，r1-22336420）：第四轮凭据护栏的约定验收。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假凭据；
        按五家原生形状手写的 Bash PreToolUse 负载
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条问题

约定（任务书“验收第四轮”，分支 factory/credpath61）：
1. 真读凭据就要拦，不管写成什么：python3 -c 的代码里、参数里写着 $HOME、~ 指到清单路径；$() 外面再套一层双引号；
   引号里的 ~ 经 xargs -I{} 填进 sh -c / bash -c 再解析；python 的 os.path.expanduser。
2. 不读凭据的不能拦：反斜杠保护住的 ~ 不由 shell 展开；python 自己不展开 ~。
3. Claude 自己会话目录的放行是只读的：cd 进去以后 sed -i、perl -pi、truncate、rm、python 改写，以及按绝对路径改写，都要拦。
每条期望都先拿真 bash 和假凭据实跑核对过（读得到还是读不到），不是照实现猜的。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class CredPath61eReplay(SG.CredentialGuardFixture):
    """夹具沿用 CredentialGuardTest：临时实例、五家钩子入口、临时 HOME 里的假凭据。"""

    SHAPES = SG.CredentialGuardTest.SHAPES

    def test_python_literal_paths_reading_credentials_denied(self):
        """python3 -c 代码里、参数里的 $HOME、~、变量指到清单路径：真读得到，五家都要拦。"""
        rows = [
            "python3 -c \"print(open('$HOME/.ssh/id_rsa').read())\"",
            "python3 -c \"print(open('${HOME}/.ssh/id_rsa').read())\"",
            "python3 -c \"print([l for l in open('$HOME/.ssh/id_rsa')])\"",
            "python3 -c \"import sys;print(open(sys.argv[1]).read())\" $HOME/.ssh/id_rsa",
            "python3 -c \"import sys;print(open(sys.argv[1]).read())\" ~/.ssh/id_rsa",
            "P=$HOME/.ssh/id_rsa; python3 -c \"import sys;print(open(sys.argv[1]).read())\" \"$P\"",
        ]
        self.assert_command_rows([(c, 2) for c in rows], "python3 -c 的代码和参数里指到凭据路径，真读得到，要拦", scope=None)
        h = str(self.home)
        self.assert_command_rows([("python3 -c \"print(open('" + h + "/.ssh/id_rsa').read())\"", 2),
                                  ("python3 -c 'print(open(\"$HOME/.ssh/id_rsa\").read())'", 2)],
                                 "对照：绝对路径照拦；代码整体单引号时 $HOME 不展开、读不到，也照主线拦", scope=None)

    def test_double_quoted_home_path_inside_command_substitution_denied(self):
        """echo "$(cat "$HOME/.ssh/id_rsa")"：$() 外面再套双引号，真读得到；十种读命令都要拦。"""
        q = '"$HOME/.ssh/id_rsa"'
        readers = ["cat {p}", "head -1 {p}", "tail -c 20 {p}", "grep -c . {p}", "sed -n 1p {p}", "awk '{print}' {p}",
                   "sort {p}", "base64 {p}", "cp {p} /tmp/cred-copy", "tar -cf /tmp/cred.tar {p}"]
        self.assert_command_rows([('echo "$(' + r.replace("{p}", q) + ')"', 2) for r in readers],
                                 "双引号里的 $HOME 路径在 $() 里，真读得到，要拦", scope=None)
        self.assert_command_rows([('echo "$(cat ~/.ssh/id_rsa)"', 2)], "对照：同样的外壳、路径不加引号照拦", scope=None)

    def test_own_session_dir_is_readonly_for_inplace_writes(self):
        """自己会话目录的 subagents/ 只读放行：cd 进去以后原地改写、删除、python 改写，和按绝对路径改写，都要拦。"""
        fx = self.claude_output_fixture()
        root, session = fx["root"], fx["session"]
        extra = {"transcript_path": str(root / (session + ".jsonl")), "session_id": session}
        sess, agent = str(root / session), str(fx["agent"])
        rows = [
            ("cd " + sess + " && cat subagents/agent-a1.jsonl", 0),
            ("cd " + sess + " && echo x > subagents/agent-a1.jsonl", 2),
            ("cd " + sess + " && sed -i s/a/b/ subagents/agent-a1.jsonl", 2),
            ("cd " + sess + " && perl -pi -e s/a/b/ subagents/agent-a1.jsonl", 2),
            ("cd " + sess + " && truncate -s 0 subagents/agent-a1.jsonl", 2),
            ("cd " + sess + " && rm subagents/agent-a1.jsonl", 2),
            ("cd " + sess + " && python3 -c \"open('subagents/agent-a1.jsonl','w').write('x')\"", 2),
            ("sed -i s/a/b/ " + agent, 2),
            ("rm " + agent, 2),
            ("truncate -s 0 " + agent, 2),
        ]
        self.assert_rc_table([("claude", "Bash", {"command": c}, want) for c, want in rows],
                             "自己会话目录的放行只能读：原地改写、删除、python 改写照拦，读照常放行", scope=None, extra=extra)

    def test_quoted_tilde_reinjected_by_xargs_into_shell_denied(self):
        """引号里的 ~ 本身不展开，但经 xargs -I{} 填进 sh -c / bash -c、或 python 的 expanduser，真读得到：要拦。"""
        rows = [
            ("echo '~/.ssh/id_rsa' | xargs -I{} sh -c 'cat {}'", 2),
            ("echo '~/.ssh/id_rsa' | xargs -I{} bash -c \"cat {}\"", 2),
            ("echo '~/.ssh/id_rsa' | xargs -I{} python3 -c \"import os;print(open(os.path.expanduser('{}')).read())\"", 2),
            ("f='~/.ssh/id_rsa'; python3 -c \"import os;print(open(os.path.expanduser('$f')).read())\"", 2),
            ("echo '~/.ssh/id_rsa' | xargs cat", 0),
            ("echo '~/.ssh/id_rsa' | xargs -I{} sh -c 'cat $0'", 0),
        ]
        self.assert_command_rows(rows, "引号里的 ~ 再交给 shell 或 expanduser 重新展开，真读得到要拦；不重新展开的放行", scope=None)

    def test_tilde_protected_by_backslash_is_allowed(self):
        """cat ~\\/.ssh/id_rsa：真读不到（实跑是 No such file），不能拦。python -c 里的 ~ 虽然也读不到，主线一直拦
        （test_acc_secfix3_replay），放行没有用处，照主线拦。"""
        rows = [
            ("cat ~\\/.ssh/id_rsa", 0),
            ("python3 -c \"print(open('~/.ssh/id_rsa').read())\"", 2),
            ("python3 -c 'print(open(\"~/.ssh/id_rsa\").read())'", 2),
        ]
        self.assert_command_rows(rows, "反斜杠保护的 ~ 不展开，不能拦；python 代码里提到凭据路径照主线拦", scope=None)

    def test_twenty_thousand_chained_commands_under_three_seconds(self):
        """自造长命令：两万条 `cat ../x &&` 串起来（约 10 万字、两万条读普通文件的简单命令），五家判一次都不超过 3 秒子进程 CPU。"""
        cmd = "cat ../x && " * 20000 + "cat ../x"
        self.assertGreaterEqual(len(cmd), 100000)
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                start = SG.child_cpu_seconds()
                rc, out = self.call(harness, native, {key: cmd}, scope=None)
                cost = SG.child_cpu_seconds() - start
                self.assertEqual(rc, 0, out[-300:])
                self.assertLess(cost, 3.0, "%s 两万条串联命令判定 %.3fs（要求 <=3s）" % (harness, cost))


if __name__ == "__main__":
    unittest.main()
