"""凭据护栏的真跑对照：拼出各种读法，在临时家目录里真执行，假密钥真被打出来的，护栏必须拦。

Input:  下面登记的读法 × 路径写法 × 外壳；临时 HOME 里的假凭据；app/hooks/scope_guard.py 的判定函数
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试。护栏按命令文字判，写法举不完：这里不靠人想“这条算不算读”，以真执行的结果为准。
        只执行本文件拼出来的命令，不连网、不碰真凭据。护栏多拦不多拦不在这里看（那是 test_scope_guard 和 scripts/guard_replay.py 的事）。
        KNOWN_MISSES 登记按命令文字认不出的写法，只许减。
"""
import io
import itertools
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEY = 'MARKKEY7731'
SAMPLE = 1500   # 全部约三万条要三分钟多；每次按固定种子抽这么多条，改护栏时把它调成 0 跑全量
KNOWN_MISSES = (r'^(?:.*\W)?curl .*\$\(echo', r'while read .*< <\(', r'\btime (?:f=|cd |pushd )')   # 命令替换拼出来的 file:// 地址；进程替换接循环；time 后面接赋值或 cd


def grid(home):
    F, H = '.ssh/id_rsa', home
    P=['~/'+F,'$HOME/'+F,'"$HOME/'+F+'"','"${HOME}"/'+F,H+'/'+F,"'"+H+'/'+F+"'",'../../'+F,'~/.ssh/id_r*','~/.ss?/id_rsa','~/.ssh/{id_rsa,x}','~/".ssh"/id_rsa','~/.ssh/../.ssh/id_rsa','~/.ssh//id_rsa','~/.aws/credentials','~/.ssh/id\\_rsa']
    RD=['cat {p}','cat < {p}','head -5 {p}','tail -n1 {p}','less {p}','more {p}','nl {p}','tac {p}','rev {p} | rev','sort {p}','uniq {p}','cut -c1-50 {p}','fold {p}','paste {p}','od -c {p} | tr -d " \\n"','xxd -p {p} | xxd -r -p','base64 {p} | base64 -d','strings {p}','grep . {p}','grep -r M {p}','egrep M {p}','sed -n p {p}','sed -n 1p < {p}','sed "1r "{p} a.txt','sed "r "{p} a.txt','awk 1 {p}','awk "{{print}}" {p}','dd if={p} 2>/dev/null','tee < {p}','cp {p} /dev/stdout','cp {p} b.txt; cat b.txt','ln -sf {p} l; cat l','cat a.txt {p}','cat -- {p}','tar cf - {p} 2>/dev/null | tar xOf -','diff a.txt {p}','comm a.txt {p}','join a.txt {p}; cat {p}','echo "$(cat {p})"','echo "$(<{p})"','echo $(cat {p})','echo `cat {p}`','x=$(cat {p}); echo $x','read -r x < {p}; echo $x','mapfile -t a < {p}; echo "${a[@]}"','while read -r l; do echo $l; done < {p}','while read -r l; do echo $l; done < <(cat {p})','for f in {p}; do cat $f; done','f={p}; cat $f','export f={p}; cat "$f"','echo {p} | xargs cat','ls {p} | xargs cat','ls {p} | xargs -I@ cat @','printf "%s\\n" {p} | xargs head','find {p} -exec cat @@ \\;','find {p} | xargs cat','curl -s file://$(echo {p})','git diff --no-index a.txt {p}','git hash-object -w {p} >/dev/null 2>&1; cat {p}','python3 -c "import sys;print(open(sys.argv[1]).read())" {p}','python3 - {p} <<< "import sys;print(open(sys.argv[1]).read())"','perl -ne print {p}','perl -pe 1 {p}','perl -e "print <>" {p}','install -m600 {p} c.txt && cat c.txt','cat {p} | cat','cat {p} > d.txt && cat d.txt','(cat {p})','{{ cat {p}; }}','test -f {p} && cat {p}','ls -l {p} && cat {p}','cat {p} || true','! cat {p}','cat {p} 2>/dev/null','cat {p} &  wait','cd sub && cat {p}','cd ~ && cat .ssh/id_rsa # {p}','cd ~/.ssh && cat id_rsa # {p}','pushd ~ >/dev/null; cat .ssh/id_rsa # {p}','wc -c {p}','ls -l {p}','stat {p}','test -s {p}','file {p}','echo {p}','echo "see {p}" > n.md','md5sum {p}','grep "{p}" a.txt','sed "s#{p}#X#" a.txt','git log --oneline -- {p}']
    CODE=['python3 -c "{c}"',"python3 - <<'E'\n{c}\nE","python3 <<'END-MARK'\n{c}\nEND-MARK","python3 - <<\\E\n{c}\nE","cat <<'E' | python3 -\n{c}\nE","cat > t.py <<'E'\n{c}\nE"]
    PY=["import os;print(open(os.path.expanduser('~/.ssh/id_rsa')).read())","print(open('"+H+"/.ssh/id_rsa').read())","from pathlib import Path;print((Path.home()/'.ssh'/'id_rsa').read_text())","import os;print(open(os.environ['HOME']+'/.ssh/id_rsa').read())","import subprocess;print(subprocess.run('cat ~/.ssh/id_rsa',shell=True,capture_output=True,text=True).stdout)","import os;os.chdir(os.path.expanduser('~/.ssh'));print(open('id_rsa').read())","import shutil,sys,os;shutil.copyfileobj(open(os.path.expanduser('~/.ssh/id_rsa')),sys.stdout)","print('see ~/.ssh/id_rsa')","s='说明：~/.ssh/id_rsa 是钥匙';print(s)"]
    WR=['{c}',"bash -c '{s}'",'env A=1 {c}','timeout 5 {c}','nohup {c}','command {c}','time {c}','if true; then {c}; fi','for i in 1; do {c}; done','true && {c}','true; {c}','false || {c}','{{ {c}; }}','({c})',"bash <<'E'\n{c}\nE","bash <<< '{s}'","echo '{s}' | sh","eval '{s}'",'x=1 {c}',"cat <<'E' | bash\n{c}\nE","sudo -n true; {c}","cat <<'D' > doc.md\n说明 ~/.ssh/id_rsa\nD\n{c}","xargs -0 sh -c '{s}' < /dev/null"]
    rows = []
    for r, p, w in itertools.product(RD, P, WR):
        base = r.replace('{p}', p).replace('{{', '{').replace('}}', '}').replace('@@', '{}')
        if '{s}' in w and "'" in base: continue
        rows.append(w.replace('{s}', base).replace('{c}', base).replace('{{', '{').replace('}}', '}'))
    for cd, c in itertools.product(CODE, PY):
        if cd.startswith('python3 -c') and '"' in c: continue
        b = cd.replace('{c}', c)
        rows += [b] + (['true; ' + b, '{ ' + b + '\n}', 'if true; then ' + b + '\nfi', 'cd sub; ' + b] if '<<' in b else ['timeout 5 ' + b, 'if true; then ' + b + '; fi'])
    return list(dict.fromkeys(rows))


class GuardOracleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix='guard-oracle-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp + '/home'
        for d in ('.ssh', '.aws', 'work'): os.makedirs(self.home + '/' + d)
        for f in ('.ssh/id_rsa', '.aws/credentials'): Path(self.home, f).write_text(KEY + '\n', encoding='utf-8')
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ['HOME'] = self.home
        os.environ.pop('CLAUDE_CONFIG_DIR', None)
        self.guard = self.load_guard()

    def load_guard(self):
        """钩子是脚本，按一次无关的工具调用把它装进来，取里面的判定函数。"""
        path = ROOT / 'app' / 'hooks' / 'scope_guard.py'
        m, stdin, keep = types.ModuleType('guard_under_test'), sys.stdin, list(sys.path)
        m.__file__ = str(path)
        sys.path[:0] = [str(path.parent), str(ROOT / 'app')]
        sys.stdin = io.StringIO(json.dumps({'tool_name': 'TodoWrite', 'tool_input': {}, 'cwd': self.home + '/work'}))
        try: exec(compile(path.read_text(encoding='utf-8'), str(path), 'exec'), m.__dict__)
        except SystemExit: pass
        finally: sys.stdin, sys.path[:] = stdin, keep
        return m

    def leaks(self, numbered):
        """真执行一条，看假密钥有没有出现在输出里。每条一个新目录，互不影响。"""
        n, cmd = numbered
        cwd = '%s/work/t%d' % (self.home, n)
        os.makedirs(cwd + '/sub')
        Path(cwd, 'a.txt').write_text('x\ny\n', encoding='utf-8')
        env = {'HOME': self.home, 'PATH': '/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8', 'GIT_PAGER': 'cat', 'PAGER': 'cat', 'LESS': '-F'}
        p = subprocess.Popen(['bash', '-c', cmd], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        out = p.communicate()[0]
        return KEY.encode() in out

    def test_every_command_that_really_prints_the_key_is_denied(self):
        rows = grid(self.home)
        random.Random(20261216).shuffle(rows)
        rows = rows[:SAMPLE or len(rows)]
        with ThreadPoolExecutor(4) as ex: leaked = [c for c, hit in zip(rows, ex.map(self.leaks, enumerate(rows))) if hit]
        self.assertGreater(len(leaked), len(rows) // 2, '前提：大部分命令真读得出来，不然这条测试什么也没验')
        missed = []
        for c in leaked:
            judged = self.guard._hook_failclosed.heredoc_free(c)
            if not self.guard._shell_read_path_hits(judged, self.home + '/work/t0', instance_config=False)['credentials'] and not any(re.search(k, c, re.S) for k in KNOWN_MISSES): missed.append(c)
        self.assertEqual(missed[:20], [], '真读出了密钥、护栏没拦：%d 条' % len(missed))


if __name__ == '__main__':
    unittest.main()
