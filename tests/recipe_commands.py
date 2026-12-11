"""菜谱里的命令抽取：只认 ```bash-* 围栏里的单行 python3 tasks.py 命令和 EOF 标准输入。

Input:  app/docs-agent/recipes/*.md
Output: RecipeCommand 列表（标签、参数表、标准输入、原文行）
Pos:    tests/ 下菜谱防腐和场景验收共用的读取器；不写实例状态
"""
import re
import shlex
from collections import namedtuple
from pathlib import Path

RecipeCommand = namedtuple('RecipeCommand', 'tag argv stdin line')
START = re.compile(r'^```(bash(?:-[a-z0-9-]+)?)\s*$')
HEREDOC = re.compile(r"\s+<<['\"]?EOF['\"]?\s*$")


def _parse_block(tag, body):
    out, i = [], 0
    while i < len(body):
        line = body[i].strip()
        i += 1
        if not line or line.startswith('#') or not line.startswith('python3 tasks.py '):
            continue
        rest = line[len('python3 tasks.py '):].strip()
        stdin = ''
        if HEREDOC.search(rest):
            rest = HEREDOC.sub('', rest).rstrip()
            rows = []
            while i < len(body) and body[i].strip() != 'EOF':
                rows.append(body[i]); i += 1
            if i >= len(body): raise ValueError('命令的 EOF 没合上：' + line)
            i += 1
            stdin = '\n'.join(rows) + '\n'
        try: argv = shlex.split(rest)
        except ValueError as e: raise ValueError(f'命令引号拆不开：{line}: {e}') from None
        if argv: out.append(RecipeCommand(tag, argv, stdin, line))
    return out


def commands_in(path):
    """抽一个菜谱文件里的全部命令；围栏没合上就报错（防腐测试要红）。"""
    out, tag, body = [], '', []
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        m = START.match(line)
        if not tag and m:
            tag, body = m.group(1), []
            continue
        if tag and line.strip() == '```':
            out.extend(_parse_block(tag, body)); tag, body = '', []
            continue
        if tag: body.append(line)
    if tag: raise ValueError(f'{path} 的 {tag} 围栏没合上')
    return out


def substituted(cmd, values):
    """把 <占位> 换成这次场景的值；没写进 values 的 token 原样留下。"""
    argv = [values.get(x, x) for x in cmd.argv]
    stdin = cmd.stdin
    for k, v in values.items(): stdin = stdin.replace(k, v)
    return cmd._replace(argv=argv, stdin=stdin)
