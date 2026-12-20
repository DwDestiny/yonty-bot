"""任务来源棘轮（AST）：绕开 origin_place 直接读来源字段、手拼含 chat_type 的来源字典的位置要登记，只许减。

Input:  git index 里的 app/**/*.py（tests/bases.py 的 repo_files，不自己扫磁盘）
Output: unittest 结果；红的时候每条带位置和改法
Pos:    tests/ 下的静态棘轮，不是行为测试。读任务来源只经 tasks.origin_place / origin_from（它们吃 None 和缺字段的老记录）；
        构造只走 tasks.origin，缺省形状只有 tasks.owner_home。需求根的 need["origin"]/chain["origin"]（主人原话列表）是另一个东西，不算。

登记表每条是 (文件, 函数, 读还是写, 片段) -> 次数，和 test_silent_fallback_ratchet 一个写法：
不按行号记（别人在上面加一行就移位）；登记了却已经没有的红，逼人删掉，不留死登记。
"""
import ast
import collections
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402

FIX = ('改法：读任务来源只经 tasks.origin_place / origin_from，构造只走 tasks.origin；'
       '确实不能改的（按原始值认身份配对、模块级函数拿不到 tk 这类），评审后在 REGISTRY 登记为什么。')

# (文件, 函数, 种类, 片段) -> 次数。存量只许减：删掉或改写后把对应条目减掉，不留死登记。
REGISTRY = {
    ('app/bridge_commands.py', 'owner_origin', 'write', 'dict 字面量含 chat_type'): 1,   # 主人私聊缺省形状在服务进程里的唯一真源（tasks.owner_home 在命令行进程里才用自己的兜底）；返回的就是构造入口的形状
    ('app/channels/feishu.py', 'talk_click', 'write', 'dict 字面量含 chat_type'): 1,   # 卡片按钮合成会话键的入参：session_key 只读渠道/私群/聊天三个键，这份字典不是落盘的任务来源
    ('app/feishu_tasks.py', 'show', 'read', 'chat_id'): 1,   # 认身份不按投递：synced() 已核过来源是飞书会话，这里取原始聊天号配对；补齐后的值不能用来认是哪家
    ('app/feishu_tasks.py', 'of', 'read', 'message_id'): 1,   # 认身份：按原始 message_id 配对这条飞书任务是哪条消息派出来的，补齐的值永远配不上真消息号
    ('app/feishu_tasks.py', 'history', 'read', 'chat_id'): 1,   # 同 show：synced() 核过后取原始聊天号
    ('app/feishu_tasks.py', 'tick', 'read', 'message_id'): 1,   # 同 of：按原始 message_id 归组
    ('app/scheduler.py', 'actor_of', 'read', 'key'): 1,   # 键身份配对：认这条链是不是建它的那个聊天，按原始会话键；模块级函数没有 tk
    ('app/scheduler.py', 'can_ctl', 'read', 'key'): 1,   # 同 actor_of
    ('app/scheduler.py', 'fire', 'read', 'channel'): 1,   # 请求者指纹按原始记录的渠道词；模块级函数没有 tk
    ('app/bridge_watch.py', 'origin_gone', 'read', 'channel'): 1,   # 投递去处的旧规矩按原始渠道词认：没写渠道的老记录不能被补齐成飞书后改投
    ('app/i18n.py', '<module>', 'write', 'dict 字面量含 chat_type'): 1,   # 不是任务来源：协议词表的命名空间键（chat_type 词表：私聊/direct message 的中英写法归一），词表本身不落盘进 origin
    ('app/tasks_tree_core.py', 'clean_initiator', 'write', 'dict 字面量含 chat_type'): 1,   # initiator 只随任务链认发起人，不当投递 origin 用；形状必须严格规范化，不能经 origin_place 把缺字段补成主人私聊
    ('app/tasks_tree_core.py', 'human_initiator', 'write', 'dict 字面量含 chat_type'): 1,   # 同上：服务拼发起人身份和来源会话，构造后立刻由 clean_initiator 规范；不是回报去处
}

FIELDS = {'chat_id', 'chat_type', 'message_id', 'channel', 'key'}
SAFE_FUNCS = {'origin_place', 'origin_from', 'origin_chat', 'session_key'}   # 经过这些漏斗的不算绕开


def _str_of(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _origin_access(node):
    """这个表达式里有没有直接取任务来源（["origin"] 或 .get("origin")）。need/chain 的 origin（需求根的主人原话列表）不算。"""
    found = []
    for sub in ast.walk(node):
        hit = None
        if isinstance(sub, ast.Subscript) and _str_of(sub.slice) == 'origin': hit = sub
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == 'get' \
                and sub.args and _str_of(sub.args[0]) == 'origin': hit = sub
        if hit is None: continue
        src = ast.dump(hit.value if isinstance(hit, ast.Subscript) else hit.func.value)
        if 'need' in src or 'chain' in src: continue
        found.append(hit)
    return found


def _fed_to_safe(tree, d):
    """这个字典是不是 origin_from/origin_place 的输入（喂给漏斗补齐的原料，不是落盘的成品）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, (ast.Attribute, ast.Name)):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id
            if name in ('origin_place', 'origin_from') and any(arg is d for arg in node.args):
                return True
    return False


def _wrapped_in_safe(tree, hit):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, (ast.Attribute, ast.Name)):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id
            if name in SAFE_FUNCS:
                for arg in list(node.args) + [k.value for k in node.keywords]:
                    for sub in ast.walk(arg):
                        if sub is hit: return True
    return False


def scan_scope(scope, tree):
    """一个函数（或模块顶层）里的违规：裸读来源字段、手拼含 chat_type 的非事件字典。"""
    out = []
    nodes = scope if isinstance(scope, list) else [scope]
    for node in (n for x in nodes for n in ast.walk(x)):
        if isinstance(node, ast.Dict):
            keys = {_str_of(k) for k in node.keys if k is not None}
            if 'chat_type' in keys and not keys & {'sender_id', 'sender_name', 'content', 'create_time', 'mentions', 'by_member'} \
                    and not _fed_to_safe(tree, node):
                out.append(('write', 'dict 字面量含 chat_type'))
        target, fname = None, None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'get' \
                and node.args and _str_of(node.args[0]) in FIELDS:
            target, fname = node.func.value, _str_of(node.args[0])
        elif isinstance(node, ast.Subscript) and _str_of(node.slice) in FIELDS:
            target, fname = node.value, _str_of(node.slice)
        if target is not None:
            for hit in _origin_access(target):
                if not _wrapped_in_safe(tree, hit):
                    out.append(('read', fname))
                    break
    return out


def scan():
    """返回 (文件, 函数, 种类, 片段) -> 次数。tasks.py 的构造入口 origin 和缺省形状 owner_home 自己不算。"""
    hits = collections.Counter()
    for p in repo_files('app'):
        if p.suffix != '.py': continue
        rel = str(p.relative_to(ROOT))
        tree = ast.parse(p.read_text(encoding='utf-8'), filename=rel)
        top = [n for n in ast.iter_child_nodes(tree) if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        scopes = []
        if top: scopes.append(('<module>', list(top)))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scopes.append((node.name, node))
        for fname, scope in scopes:
            if rel in ('app/tasks.py', 'app/tasks_tree_core.py') and fname in ('origin', 'owner_home'): continue   # 构造入口和缺省形状自己
            for kind, what in scan_scope(scope, tree):
                hits[(rel, fname, kind, what if kind == 'write' else what)] += 1
    return hits


class OriginRatchet(unittest.TestCase):
    def test_registry_only_shrinks(self):
        hits = scan()
        problems = []
        for key, n in sorted(hits.items()):
            if key not in REGISTRY:
                problems.append(f'新增 {key}×{n}。{FIX}')
            elif n > REGISTRY[key]:
                problems.append(f'变多 {key}：登记 {REGISTRY[key]} 次，现在 {n} 次。{FIX}')
        for key in REGISTRY:
            if key not in hits:
                problems.append(f'死登记 {key}：这个位置已经没有了，把 REGISTRY 里的条目删掉，不留死登记。')
        self.assertEqual(problems, [], '\n'.join(problems))


if __name__ == '__main__':
    unittest.main()
