"""发起人认定棘轮（AST）：绕开 app/actor.py 直接读 owner_open_id、调 owner_id_for_app、拿 requester 的编号直接判身份的位置要登记，只许减。

Input:  git index 里的 app/**/*.py（tests/bases.py 的 repo_files，不自己扫磁盘）；app/actor.py 和 app/hooks/ 不扫
Output: unittest 结果；红的时候每条带位置和改法
Pos:    tests/ 下的静态棘轮，不是行为测试。认主人、认“谁看得到、谁管得了”只经 actor（actor_of、owner_ids_of、can_show、can_steer、always_key）
        和 bridge.can_see / can_steer / is_owner；钩子层只读 FCB_* 环境变量，本来就不认这些。

登记表每条是 (文件, 函数, 种类) -> 次数，和 test_origin_ratchet 一个写法：不按行号记；登记了却已经没有的红，逼人删掉，不留死登记。
种类：'owner_open_id'（直接读这个配置键）、'owner_id_for_app'（直接问渠道要某个应用下的主人编号）、'requester 编号'（拿 requester 的编号跟别的编号比）。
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

FIX = ('改法：认主人、认可见和可操控只经 app/actor.py（actor_of、owner_ids_of、can_show、can_steer、always_key）或 bridge.can_see / can_steer / is_owner；'
       '确实不能改的（加载配置的那一处、渠道登记表自己的实现、离线发消息的独立入口这类），评审后在 REGISTRY 登记为什么。')

# (文件, 函数, 种类) -> 次数。存量只许减：删掉或改写后把对应条目减掉，不留死登记。
REGISTRY = {
    # 加载配置、渲染守则：读的是配置本身，不认人
    ('app/bridge.py', '<module>', 'owner_open_id'): 1,   # 启动时把顶层 owner_open_id 读成 OWNER_OPEN_ID 常量；之后各处经渠道对象问，不再读键
    ('app/rules_size.py', 'render_rules', 'owner_open_id'): 1,   # 往实例守则里写主人的编号，是渲染配置不是认人
    # 渠道登记表：owner_id_for_app 的实现自己和 @ 主人的写法
    ('app/channels/base.py', 'owner_ref', 'owner_id_for_app'): 1,   # @ 主人用哪个编号是投递的事；认主人走渠道自己的 is_owner
    ('app/channels/feishu.py', 'is_owner', 'owner_id_for_app'): 1,   # 飞书渠道认主人的实现：按事件带的 feishu_app 问，actor_of 交事件给的就是它
    ('app/channels/feishu.py', 'card_handle', 'owner_id_for_app'): 1,   # 权限、对话、换智能体三种卡片按钮只认主人本人；事件带 feishu_app
    ('app/channels/feishu.py', 'tell_owner_standalone', 'owner_open_id'): 1,   # 服务进程不在时（定时器的看门狗）按配置直接发主人：没有渠道对象、没有实例状态可问
    # 主人编号的来源：查某个应用下主人编号的实现自己和它的缓存指纹
    ('app/bridge_channels.py', '_feishu_owner_fp', 'owner_open_id'): 1,   # 缓存指纹认的是配置原文：配置变了缓存作废
    ('app/bridge_channels.py', 'feishu_owner_open_id', 'owner_open_id'): 1,   # 各应用下主人编号的唯一来源；认人只经渠道 is_owner 和 actor.owner_ids_of
    # 提示怎么配：不是认人
    ('app/bridge_routing.py', 'feishu_owner_unrecognized_hint', 'owner_open_id'): 1,   # 主人在次要应用下认不出自己时提示去补哪一项配置
    ('app/tasks.py', '_owner_ids_cached', 'owner_open_id'): 1,   # 主人编号缓存的行只认主应用编号没换过的：核对来源用配置原文，认人仍经 actor.owner_ids_of
    # 回报轮里圈“这一轮能代跑命令”的任务池：按 requester 编号配对（和 can_steer 的可见性口径不是同一个），改成 actor.can_steer 要另开一单
    ('app/bridge_relay.py', 'relay_followups', 'requester 编号'): 1,
    ('app/bridge_routing.py', 'turn_directives', 'requester 编号'): 1,
}


def _str_of(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _key_read(node, key):
    """这个节点是不是直接读 key：X["key"] 或 X.get("key")。返回被读的对象，不是返回 None。"""
    if isinstance(node, ast.Subscript) and _str_of(node.slice) == key: return node.value
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'get' and node.args and _str_of(node.args[0]) == key: return node.func.value
    return None


def _id_read(node):
    return _key_read(node, 'id') is not None


def _requester_id_compare(node):
    """一次比较里，一边读的是 requester 的编号（x["requester"]["id"]、(x.get("requester") or {}).get("id")）：拿它跟别的值比就是绕开 actor 直判身份。"""
    if not isinstance(node, ast.Compare): return False
    return any("'requester'" in ast.dump(r) for side in [node.left] + list(node.comparators) for r in ast.walk(side) if _id_read(r))


def scan():
    """返回 (文件, 函数, 种类) -> 次数。app/actor.py 自己和钩子目录不算。"""
    hits = collections.Counter()
    for p in repo_files('app'):
        rel = p.relative_to(ROOT).as_posix()
        if p.suffix != '.py' or rel == 'app/actor.py' or rel.startswith('app/hooks/'): continue
        tree = ast.parse(p.read_text(encoding='utf-8'), filename=rel)
        scopes = []
        top = [n for n in ast.iter_child_nodes(tree) if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        if top: scopes.append(('<module>', list(top)))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)): scopes.append((node.name, node))
        for fname, scope in scopes:
            nodes = [n for x in scope for n in ast.walk(x)] if isinstance(scope, list) else list(ast.walk(scope))
            for n in nodes:
                if _key_read(n, 'owner_open_id') is not None: hits[(rel, fname, 'owner_open_id')] += 1
                elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'owner_id_for_app': hits[(rel, fname, 'owner_id_for_app')] += 1
                elif _requester_id_compare(n): hits[(rel, fname, 'requester 编号')] += 1
    return hits


class ActorRatchet(unittest.TestCase):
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

    def test_scanner_catches_each_kind(self):
        """自测：三种绕开写法各扫出一次，经 actor 的不算。"""
        import ast as _ast
        src = (
            "def a(ev, t):\n"
            "    x = CFG['owner_open_id']\n"
            "    y = CFG.get('owner_open_id')\n"
            "    z = ch.owner_id_for_app(ev.get('feishu_app'))\n"
            "    return (t.get('requester') or {}).get('id') == ev['sender_id']\n"
            "def b(ev, t, actor):\n"
            "    return actor.can_show(tk, t, actor.actor_of(ev, is_owner_fn=is_owner))\n"
        )
        tree = _ast.parse(src)
        scopes = [(n.name, n) for n in _ast.walk(tree) if isinstance(n, _ast.FunctionDef)]
        got = collections.Counter()
        for fname, scope in scopes:
            for n in _ast.walk(scope):
                if _key_read(n, 'owner_open_id') is not None: got[(fname, 'owner_open_id')] += 1
                elif isinstance(n, _ast.Call) and isinstance(n.func, _ast.Attribute) and n.func.attr == 'owner_id_for_app': got[(fname, 'owner_id_for_app')] += 1
                elif _requester_id_compare(n): got[(fname, 'requester 编号')] += 1
        self.assertEqual(got, collections.Counter({('a', 'owner_open_id'): 2, ('a', 'owner_id_for_app'): 1, ('a', 'requester 编号'): 1}))


if __name__ == '__main__':
    unittest.main()
