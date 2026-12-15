"""验收回放：非 443 端口不能一边给主人看原地址、一边按去掉端口的规范地址取。

Input:  test_acc_fetchalways_variants.FetchAlwaysVariantTest 的假 IM 临时实例；本地 bare 仓库顶替 github.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：主幕僚只裁定 :443 归一后不算越权；
        :444 这类非默认端口要么拒掉，要么正文、存进请求的规格和交给 git 的地址都保留它，
        不能给主人看 https://host:444/... 却实际取 https://host/...。
"""
import os
import sys
import unittest

sys.path.insert(0, __file__.rsplit('/', 1)[0])
from test_fetchrepo import FetchAlwaysBase  # noqa: E402


class FetchAlwaysNonDefaultPortReplayTest(FetchAlwaysBase):
    """https://github.com:444/other/lib.git：非 443 端口不能静默当成 443 的同一个仓库。"""

    def setUp(self):
        super().setUp()
        # 同 test_acc_fetchalways_variants.py 的镜像：本地 bare 顶替网络地址；镜像外 http(s) 一律拒，绝不碰外网。
        self.fake_git.write_text(fr'''#!/usr/bin/env python3
import os, re, sys
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
args = []
with open(os.path.join(ROOT, 'git-urls.log'), 'a', encoding='utf-8') as log:
    for a in sys.argv[1:]:
        if re.match(r"https?://", a, re.I): log.write(a + '\n')
for a in sys.argv[1:]:
    mapped = False
    m = re.fullmatch(r"https://(?:[^/@\s]+@)?(github\.com|codeup\.aliyun\.com)(?::\d+)?/(.+?)(?:\.git)?/?", a, re.I)
    if m:
        host = m.group(1).lower()
        path = re.sub(r"/+", "/", m.group(2).lstrip('/'))
        p = os.path.join(ROOT, host, path + '.git')
        if os.path.isdir(p):
            a = p
            mapped = True
    if re.match(r"https?://", a, re.I) and not mapped:
        print('test mirror refuses network URL: ' + a, file=sys.stderr)
        sys.exit(128)
    args.append(a)
os.execv(REAL, [REAL] + args)
''', encoding='utf-8')
        self.fake_git.chmod(0o755)

    def test_nondefault_port_is_rejected_or_carried_through_unchanged(self):
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        url = 'https://github.com:444/other/lib.git'
        n = len(self.asks())
        out = self.task_fetch(task, url)
        if len(self.asks()) == n:
            self.assertIn('err', out, '非默认端口若不问主人，只能是明确拒绝，不能悄悄按别的地址取')
            self.assertFalse((self.ext(task).parent / '.lib.yonty-fetch.json').exists(), '拒绝时不能留下副本或标记')
            return

        ask = self.asks()[-1]
        card = ask['question']['title'] + '\n' + '\n'.join(ask['question']['body'])
        self.assertIn(':444', card, '主幕僚只裁定 :443 归一；非默认端口要在主人看到的正文里保留，或当场拒绝')
        self.click(ask, '允许一次')
        req = self.P.get(self.tk, 'p1') or {}
        spec = (req.get('exec') or {}).get('spec') or {}
        self.assertIn(':444', str(spec.get('input') or ''), '存进请求的地址不能把非默认端口抹掉')
        log = self.mirror_root / 'git-urls.log'
        used = log.read_text(encoding='utf-8').splitlines() if log.exists() else []
        self.assertTrue(any(':444' in x for x in used),
                        f'主人看到的是 :444 地址，交给 git 的也必须是它或当场拒绝；实际 git 地址：{used!r}')


if __name__ == '__main__':
    unittest.main()
