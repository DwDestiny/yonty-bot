"""静默兜底棘轮（B 类：显式请求满足不了时换默认，用户不知道）。

Input:  app/**/*.py 的 AST；本文件里的登记表 REGISTRY
Output: unittest 结果；红的时候每条带位置和改法
Pos:    tests/ 下的静态棘轮，不连任何服务

扫的是 except 分支里的静默兜底：pass、continue、break、return/赋值一个空默认值
（None、False、0、空串、空列表/字典/集合，或全由这些值组成的元组）、
`or 空默认值`、三元里某一臂是空默认值、`sys.exit(0)` / `raise SystemExit(0)`。
return None, "原因" 这类带用户可见原因的返回值不算；抛错、决定日志、回执里写明原因的也不算。

看不见的写法：把异常对象或它的文字原样传下去（`x = e`、`x = str(e)`，下游拿它当原因还是当数据，
AST 判不出来）；把默认值藏进导入的常量、帮助函数或复杂对象语义里。新钩子不靠扫写法兜底：
本文件会把 app/hooks/ 下的 Python 护栏逐个用坏输入真跑一次，没装失败关闭就红。

登记表每条是 (文件, 函数, 种类, 源码片段) -> 次数。存量只许减：
- 新增或变多：先改成报错，或把原因写进用户看得见的回执/决策日志；确实只能静默的，评审后在登记表补原因并单独放行。
- 删掉或改写后：把登记表对应条目减掉，不留死登记。
"""
import ast
import collections
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import app_python_sources, repo_files  # noqa: E402

FIX = ('改法：1) 让错误继续抛出；2) 返回带错误/原因的值（例如 None, "原因" 或 {"error": ...}），并让它到用户看得见的回执、状态或决策日志；'
       '3) 确实只能静默的，在 REGISTRY 登记为什么。不要把失败换成空默认值继续跑。')

REGISTRY = {('app/actions.py', '_load', 'return-default', 'return []'): 1,
 ('app/actions.py', '_log', 'return-default', 'return []'): 1,
 ('app/actions.py', 'get', 'return-default', 'return None'): 1,
 ('app/agent_updates.py', 'acp_probe', 'pass', 'pass'): 1,
 ('app/agent_updates.py', 'call', 'continue', 'continue'): 1,
 ('app/agent_updates.py', 'entries', 'return-default', 'return {}'): 1,
 ('app/agent_updates.py', 'hook_rows', 'continue', 'continue'): 1,
 ('app/agent_updates.py', 'hook_rows', 'return-default', 'return [], 0'): 1,
 ('app/agent_updates.py', 'run_group', 'pass', 'pass'): 1,
 ('app/acp.py', '_dispatch', 'pass', 'pass'): 1,   # 权限应答发不出去时本轮已经按协议失败交回，不能让收尾错误盖住原因
 ('app/acp.py', '_read', 'return-default', 'return'): 2,   # 读流线程把 bad_json/too_long/eof 放进 fatal 队列后才结束；调用方拿到的是明确协议错误
 ('app/acp.py', '_reply_error', 'pass', 'pass'): 1,   # 对端管道已断时没法再通知对端；当前请求会走 eof/io 错误交回
 ('app/acp.py', 'cancel', 'pass', 'pass'): 1,   # cancel 是收尾通知，管道已断时继续走硬杀，不能制造第二种失败
 ('app/acp.py', 'close', 'pass', 'pass'): 4,   # 进程退出竞态下的 reap；本轮结果已经由协议层或调用方交回
 ('app/acp.py', 'kill_group', 'pass', 'pass'): 2,   # 进程组已经退出是杀尾的正常竞态；权限错误也不能替代本轮原本的失败原因
 ('app/agents.py', '_agy_hook_row', 'return-default', 'return None'): 1,
 ('app/agents.py', '_accept', 'return-default', 'return'): 1,   # 套接字关闭后 accept 线程退出；每个连接自己的应答已经把失败告诉钩子
 ('app/agents.py', '_become_child_subreaper', 'pass', 'pass'): 1,   # 平台没有 subreaper 时仍按进程组清收；Linux 之外没有这个机制
 ('app/agents.py', '_is_agy_hook_process', 'return-default', 'return False'): 1,   # 身份读不出来就是不认，钩子会收到上报失败并判拒
 ('app/agents.py', '_kill_orphaned_children', 'pass', 'pass'): 2,   # 杀尾时进程退出和 waitpid 竞态是正常收尾
 ('app/agents.py', '_cli_meta', 'pass', 'pass'): 1,
 ('app/agents.py', '_env', 'pass', 'pass'): 1,
 ('app/agents.py', '_epoch', 'return-default', 'return None'): 1,
 ('app/agents.py', '_hooked', 'return-default', 'return False'): 1,
 ('app/agents.py', '_hooked', 'return-default', 'return []'): 1,
 ('app/agents.py', '_hooked_ids', 'return-default', 'return {}'): 1,
 ('app/agents.py', '_peer_pid', 'return-default', 'return None'): 2,   # 对端身份读不出来就是不认，钩子会收到上报失败并判拒
 ('app/agents.py', '_process_kids', 'continue', 'continue'): 1,   # /proc 里单个进程刚好退出是扫描竞态；身份核不出来会失败关闭
 ('app/agents.py', '_report_agy_decision', 'return-default', 'return False'): 2,   # 报不上就是钩子判拒；原因写进钩子给 agy 的应答
 ('app/agents.py', '_serve', 'assign-default', 'ok = False'): 1,   # 每一条连接都显式回 ok:false；调用方按判拒处理
 ('app/agents.py', '_serve', 'pass', 'pass'): 2,   # 连接收尾竞态；判定失败已经显式回给钩子
 ('app/agents.py', '_valid', 'return-default', 'return False'): 1,   # 形状不符就是拒绝这条上报，结果显式回给钩子
 ('app/agents.py', 'close', 'pass', 'pass'): 3,   # 临时套接字已经关掉或删掉是收尾竞态
 ('app/agents.py', '_program', 'return-default', 'return ""'): 1,
 ('app/agents.py', 'go', 'pass', 'pass'): 1,
 ('app/agents.py', 'paused', 'return-default', 'return ""'): 1,
 ('app/agents.py', 'permission', 'assign-default', 'allow = False'): 1,   # ACP 权限复核本身出错必须往严的方向答拒绝；应答就是这次工具的拒绝结果，不把异常吞成放行或继续跑
 ('app/agents.py', 'reattach', 'continue', 'continue'): 1,
 ('app/agents.py', 'rescrub', 'pass', 'pass'): 1,
 ('app/agents.py', 'summary', 'continue', 'continue'): 1,
 ('app/agents.py', 'summary', 'pass', 'pass'): 1,
 ('app/agents.py', 'summary', 'return-default', 'return ""'): 1,
 ('app/agents.py', 'usage', 'continue', 'continue'): 1,
 ('app/agents.py', 'write_json', 'pass', 'pass'): 1,
 ('app/bridge.py', 'kill_tree', 'continue', 'continue'): 1,
 ('app/bridge.py', 'kill_tree', 'pass', 'pass'): 1,
 ('app/bridge_ambient.py', 'amb_parse', 'return-default', 'return None'): 1,
 ('app/bridge_ambient.py', 'ambient_flush', 'return-default', 'return'): 1,
 ('app/bridge_ambient.py', 'ambient_judge', 'pass', 'pass'): 1,
 ('app/bridge_ambient.py', 'ambient_poll_once', 'continue', 'continue'): 1,
 ('app/bridge_ambient.py', 'cache_check_run', 'pass', 'pass'): 1,
 ('app/bridge_channels.py', 'feishu_task_loop', 'continue', 'continue'): 1,
 ('app/bridge_channels.py', 'ftask_notify', 'return-default', 'return None, None'): 1,
 ('app/bridge_channels.py', 'ftask_post', 'return-default', 'return ""'): 1,
 ('app/bridge_channels.py', 'react', 'return-default', 'return None'): 1,
 ('app/bridge_channels.py', 'wecom_clean_inbox', 'pass', 'pass'): 1,
 ('app/bridge_channels.py', 'wecom_loop', 'continue', 'continue'): 1,
 ('app/bridge_channels.py', 'wecom_send', 'return-default', 'return False'): 1,
 ('app/bridge_commands.py', 'owner_welcome', 'return-default', 'return'): 3,
 ('app/bridge_commands.py', 'welcome_backfill', 'return-default', 'return False'): 1,
 ('app/bridge_marks.py', 'box_sweep', 'pass', 'pass'): 1,
 ('app/bridge_marks.py', 'box_sweep', 'return-default', 'return'): 1,
 ('app/bridge_marks.py', 'box_take', 'pass', 'pass'): 1,
 ('app/bridge_marks.py', 'ident_start', 'pass', 'pass'): 1,
 ('app/bridge_marks.py', 'loop', 'return-default', 'return'): 1,
 ('app/bridge_marks.py', 'peer_pid', 'return-default', 'return None'): 1,
 ('app/channels/feishu.py', 'card_handle', 'return-default', 'return'): 1,
 ('app/channels/feishu.py', 'card_send', 'return-default', 'return ""'): 1,
 ('app/bridge_relay.py', 'cc_rows', 'return-default', 'return []'): 1,
 ('app/bridge_relay.py', 'task_relay', 'return-default', 'return'): 1,
 ('app/bridge_routing.py', 'answer', 'return-default', 'return'): 4,   # 四处都是异常后已回“这句没记下来，你再回一次”才结束；人已经知道没办成和下一步
 ('app/bridge_routing.py', 'deps_missing', 'return-default', 'return []'): 1,
 ('app/bridge_routing.py', 'handover', 'continue', 'continue'): 2,
 ('app/bridge_routing.py', 'hook_staged', 'pass', 'pass'): 1,
 ('app/bridge_routing.py', 'workflow_problem_lines', 'return-default', 'return []'): 1,
 ('app/bridge_turns.py', 'dispatch', 'pass', 'pass'): 1,
 ('app/bridge_turns.py', 'fetch_context', 'return-default', 'return [], None'): 1,
 ('app/bridge_turns.py', 'pend_put', 'return-default', 'return'): 1,
 ('app/bridge_turns.py', 'run_claude', 'pass', 'pass'): 1,
 ('app/bridge_turns.py', 'run_claude_once', 'return-default', 'return None'): 2,
 ('app/bridge_turns.py', 'stream_claude', 'continue', 'continue'): 1,
 ('app/bridge_turns.py', 'stream_claude', 'pass', 'pass'): 1,
 ('app/bridge_watch.py', 'plan_sync', 'continue', 'continue'): 1,
 ('app/bridge_watch.py', '_v2_tick', 'pass', 'pass'): 1,
 ('app/decide.py', '_jev_key_usable', 'return-default', 'return False'): 1,   # 读不出钥匙就返回“不沿用 jev”是这条函数本身的定义（rules 是没写 backend 时的缺省后端，不是失败的替代品）；配置成外部后端后钥匙读不出走 KeyMissing，日志、/status、fallback 标记都写明
 ('app/decide.py', 'rows', 'return-default', 'return []'): 1,
 ('app/delivery.py', 'load', 'return-default', 'return []'): 1,
 ('app/delivery.py', 'to_member', 'pass', 'pass'): 1,
 ('app/devices.py', '_expand', 'pass', 'pass'): 1,
 ('app/devices.py', '_task', 'return-default', 'return None'): 1,
 ('app/devices.py', 'lease', 'return-default', 'return None'): 1,
 ('app/devices.py', 'release', 'pass', 'pass'): 1,
 ('app/devices.py', 'release', 'return-default', 'return None'): 1,
 ('app/feishu_tasks.py', 'refill', 'continue', 'continue'): 1,
 ('app/fsio.py', 'create', 'pass', 'pass'): 1,
 ('app/fsio.py', 'write', 'pass', 'pass'): 1,
 ('app/gate.py', '_hist', 'return-default', 'return {}'): 1,
 ('app/gate.py', 'failed_names', 'return-default', 'return []'): 1,
 ('app/gate.py', 'family', 'pass', 'pass'): 1,
 ('app/gate.py', 'lock', 'return-default', 'return None'): 1,
 ('app/gate.py', 'reap', 'pass', 'pass'): 2,
 ('app/gate.py', 'tail', 'return-default', 'return ""'): 1,
 ('app/grants.py', '_load', 'return-default', 'return []'): 1,
 ('app/hooks/agent_hook.py', 'main', 'continue', 'continue'): 1,
 ('app/hooks/hook_supervisor.py', 'kill_group', 'pass', 'pass'): 1,
 ('app/hooks/hook_supervisor.py', 'run_entry', 'pass', 'pass'): 1,
 ('app/hooks/irreversible_gate.py', 'commands', 'return-default', 'return None'): 1,
 ('app/hooks/lark_identity.py', 'is_help', 'return-default', 'return False'): 1,
 ('app/hooks/task_inbox.py', '<module>', 'pass', 'pass'): 1,
 ('app/hooks/wire_check.py', 'run_supervisor', 'pass', 'pass'): 2,
 ('app/hooks/wire_check.py', 'run_supervisor', 'return-default', 'return None, b""'): 2,
 ('app/keyed.py', 'generation_of', 'return-default', 'return 0'): 1,
 ('app/keyed.py', 'request_generation', 'return-default', 'return 0'): 1,
 ('app/members.py', '_pm_leftovers', 'return-default', 'return ""'): 1,
 ('app/members.py', '_projects5', 'pass', 'pass'): 1,
 ('app/members.py', '_sched', 'return-default', 'return []'): 1,
 ('app/members.py', 'agent_warnings', 'pass', 'pass'): 1,
 ('app/members.py', 'migrate', 'pass', 'pass'): 1,
 ('app/members.py', 'projects_file_error', 'return-default', 'return ""'): 1,
 ('app/members.py', 'stop_triggers', 'pass', 'pass'): 1,
 ('app/outbox.py', '_rows', 'continue', 'continue'): 1,
 ('app/outbox.py', '_rows', 'return-default', 'return []'): 1,
 ('app/outbox.py', 'handled', 'pass', 'pass'): 1,
 ('app/outbox.py', 'in_box', 'return-default', 'return None'): 1,
 ('app/pack.py', '_file_text', 'return-default', 'return None'): 1,
 ('app/pack.py', '_plan_pack_impl', 'pass', 'pass'): 1,
 ('app/pack.py', 'read_pack_dir', 'continue', 'continue'): 4,
 ('app/perms.py', 'act_scope_ok', 'return-default', 'return False'): 1,
 ('app/present.py', '_cfg', 'return-default', 'return {}'): 1,
 ('app/resources.py', '_meminfo', 'pass', 'pass'): 1,
 ('app/resources.py', '_psi', 'return-default', 'return {}'): 1,
 ('app/resources.py', 'snapshot', 'pass', 'pass'): 1,
 ('app/retro.py', '_load_cfg', 'return-default', 'return {}'): 1,
 ('app/retro.py', 'results', 'continue', 'continue'): 1,
 ('app/retro.py', 'results', 'pass', 'pass'): 1,
 ('app/review.py', 'fetch', 'pass', 'pass'): 1,
 ('app/review.py', 'load', 'return-default', 'return {}'): 1,
 ('app/review.py', 'start', 'pass', 'pass'): 1,
 ('app/scheduler.py', '_load1', 'return-default', 'return None'): 1,
 ('app/scheduler.py', 'all_', 'pass', 'pass'): 1,
 ('app/scheduler.py', 'cron_next', 'return-default', 'return None'): 1,
 ('app/scheduler.py', 'probe_files', 'pass', 'pass'): 1,
 ('app/scheduler.py', 'probe_sig', 'pass', 'pass'): 1,
 ('app/scheduler.py', 'state_text', 'pass', 'pass'): 1,
 ('app/skillhub.py', '_remove_at', 'pass', 'pass'): 1,
 ('app/skillhub.py', '_stat_at', 'return-default', 'return None'): 1,
 ('app/skillhub.py', 'mark_alert', 'return-default', 'return False'): 1,
 ('app/skillhub.py', 'prepare_worktree', 'return-default', 'return [], []'): 3,
 ('app/skillhub.py', 'prompt_rows', 'return-default', 'return []'): 1,
 ('app/skillhub.py', 'register', 'pass', 'pass'): 2,
 ('app/skillhub.py', 'release_alert_pending', 'return-default', 'return False'): 1,
 ('app/skillhub.py', 'summary_of', 'return-default', 'return ""'): 1,
 ('app/tasks.py', '_task_file_key', 'return-default', 'return 0'): 1,   # task.json 刚好没了时版本按未知算，dirty 对账会按文件现状重建索引
 ('app/tasks.py', 'build', 'assign-default', 'self.store_key = None'): 1,   # 任务目录还没建就是空索引；下一次目录出现时 store_key 不同会重建
 ('app/tasks.py', 'build', 'assign-default', 'self.dirty_key, self.dirty_off = None, 0'): 1,   # 还没有任何跨进程改动时 dirty 文件不存在是正常空账
 ('app/tasks.py', 'refresh', 'assign-default', 'key = None'): 1,   # 任务目录不存在就是空店；下一次出现后目录键变化会重建
 ('app/tasks.py', 'refresh', 'assign-default', 'self.dirty_key, self.dirty_off = None, 0'): 1,   # dirty 文件被整个清掉时从空账重新接，不拿旧偏移硬读
 ('app/tasks.py', 'refresh', 'return-default', 'return'): 1,   # dirty 文件不存在就是没有外部改动；这本身是正常空账
 ('app/tasks.py', 'refresh', 'assign-default', 'data = b""'): 1,   # stat 后文件刚好被清掉：按这一轮没有新账处理，下一轮按新文件状态再读
 ('app/tasks.py', 'refresh', 'continue', 'continue'): 1,   # 单行坏账不挡住后面的任务号；坏行没有可核对的任务号，不能猜
 ('app/tasks.py', '_cgroup', 'return-default', 'return ""'): 1,
 ('app/tasks.py', '_file_text', 'return-default', 'return ""'): 1,
 ('app/tasks.py', '_freeze_scope', 'return-default', 'return'): 1,
 ('app/tasks.py', '_inbox_state', 'pass', 'pass'): 1,
 ('app/tasks.py', '_read', 'return-default', 'return []'): 2,
 ('app/tasks.py', '_stat', 'return-default', 'return []'): 1,
 ('app/tasks.py', 'ask_bridge', 'return-default', 'return None'): 1,
 ('app/tasks.py', 'charter', 'return-default', 'return ""'): 1,
 ('app/tasks.py', 'docs_oneliner', 'pass', 'pass'): 1,
 ('app/tasks.py', 'freeze_legacy_scope', 'return-default', 'return None'): 4,
 ('app/tasks.py', 'load', 'return-default', 'return None'): 2,
 ('app/tasks.py', 'note_agent_model', 'pass', 'pass'): 1,
 ('app/tasks.py', 'overview', 'pass', 'pass'): 1,
 ('app/tasks.py', 'persona_parts', 'pass', 'pass'): 1,
 ('app/tasks.py', 'seen_agent_model', 'return-default', 'return ""'): 1,
 ('app/tasks.py', 'shared_sections', 'return-default', 'return ""'): 1,
 ('app/tasks.py', 'unit_show', 'return-default', 'return {}'): 1,
 ('app/tasks_box.py', '_outbox_ack', 'pass', 'pass'): 1,
 ('app/tasks_box.py', '_private_cover', 'continue', 'continue'): 1,
 ('app/tasks_box.py', '_scope', 'return-default', 'return {}'): 1,
 ('app/tasks_box.py', 'alive', 'pass', 'pass'): 1,
 ('app/tasks_box.py', 'alive', 'return-default', 'return False'): 1,
 ('app/tasks.py', 'stream_finalize', 'return-default', 'return False'): 2,   # 压缩是后台巡检的幂等补做：任务锁被占时 False 只表示这一拍没做，任务留在重试集下一拍再来；不是真实失败，不占失败退避也不该刷决策日志
 ('app/tasks.py', 'stream_scan', 'continue', 'continue'): 1,   # stream.log 混着智能体 stderr 的普通文本；不是 JSON 的一行本来就不是用量事件，逐行记日志会把排障日志淹没
 ('app/tasks_box.py', 'charge_killed', 'pass', 'pass'): 1,
 ('app/tasks_box.py', 'marks_drain', 'return-default', 'return 0'): 1,
 ('app/tasks_box.py', 'offset', 'return-default', 'return 0'): 1,
 ('app/tasks_box.py', 'outbox_drain', 'return-default', 'return 0'): 1,
 ('app/tasks_box.py', 'probe_box', 'return-default', 'return None'): 2,
 ('app/tasks_box.py', 'sandbox', 'return-default', 'return None'): 1,
 ('app/tasks_box.py', 'stop', 'pass', 'pass'): 1,
 ('app/tasks_finish.py', '_gate_once', 'pass', 'pass'): 1,
 ('app/tasks_finish.py', 'diag_text', 'pass', 'pass'): 1,
 ('app/tasks_finish.py', 'recent_errors', 'return-default', 'return 0'): 1,
 ('app/tasks_quota.py', 'quota', 'return-default', 'return {}'): 1,
 ('app/tasks_quota.py', 'quota_park', 'return-default', 'return None'): 1,
 ('app/tasks_quota.py', 'quota_paused', 'return-default', 'return None'): 1,
 ('app/tasks_quota.py', 'spent_since', 'continue', 'continue'): 1,
 ('app/tasks_quota.py', 'spent_since', 'pass', 'pass'): 1,
 ('app/tasks_quota.py', 'spent_today', 'pass', 'pass'): 1,
 ('app/tasks_run.py', '_run', 'return-default', 'return'): 1,
 ('app/tasks_run.py', 'agent_events', 'continue', 'continue'): 1,
 ('app/tasks_run.py', 'own_peak', 'return-default', 'return 0'): 1,
 ('app/tasks_run.py', 'run_accept', 'continue', 'continue'): 1,
 ('app/tasks_run.py', 'stray_scopes', 'continue', 'continue'): 1,
 ('app/tasks_team.py', 'all_siblings', 'continue', 'continue'): 1,
 ('app/tasks_team.py', 'handback_take', 'pass', 'pass'): 1,
 ('app/tasks_team.py', 'handover_take', 'pass', 'pass'): 1,
 ('app/tasks_team.py', 'sibling', 'return-default', 'return {}'): 1,
 ('app/tasks_team.py', 'sibling_notes', 'return-default', 'return ""'): 1,
 ('app/team.py', 'builtin_wf', 'return-default', 'return False'): 1,
 ('app/team.py', 'load', 'return-default', 'return {}'): 1,
 ('app/team.py', 'rec_of', 'return-default', 'return None'): 1,
 ('app/team.py', 'shipped', 'return-default', 'return ""'): 1,
 ('app/team.py', 'workflow_issues', 'continue', 'continue'): 2,
 ('app/team.py', 'workflow_issues', 'return-default', 'return []'): 2,
 ('app/updates.py', 'check_bot', 'pass', 'pass'): 1,
 ('app/updates.py', 'current', 'return-default', 'return ""'): 1,
 ('app/updates.py', 'state', 'return-default', 'return {}'): 1,
 ('app/upgrade.py', 'current', 'return-default', 'return ""'): 1,
 ('app/upgrade.py', 'restore_state', 'pass', 'pass'): 1,
 ('app/webhook.py', '_json', 'return-default', 'return None'): 1,
 ('app/webhook.py', '_load', 'return-default', 'return []'): 1,
 ('app/webhook.py', 'watches', 'return-default', 'return []'): 1,
 ('app/wfpath.py', '__init__', 'continue', 'continue'): 2,
 ('app/wfpath.py', '_open_one', 'pass', 'pass'): 1,
 ('app/wfpath.py', 'open_dir_fd', 'pass', 'pass'): 1,
 ('app/wfpath.py', 'remove_tree_at', 'return-default', 'return'): 4,
 ('app/wfpath.py', 'resolved_path', 'return-default', 'return ""'): 1,
 ('app/wfpath.py', 'write_atomic', 'pass', 'pass'): 1,
 ('app/agents.py', '_agent_dir', 'assign-default', 'rules = ""'): 1,
 ('app/agents.py', 'load', 'assign-default', 'd = {}'): 1,   # 清单读坏按没查过重查；形状错误不写回、不覆盖原文件
 ('app/agents.py', 'load', 'return-default', 'return None'): 1,   # deps.json 读坏时调用方显式报错，不把失败写成“没有登记装法”
 ('app/agents.py', '_file_key', 'return-default', 'return None'): 1,   # 文件不存在本身就是缓存键不存在；调用方会重新走读取和错误路径
 ('app/agents.py', '_devin_internal_payload', 'assign-default', 'reason = ""'): 1,
 ('app/agents.py', '_git_marker', 'pass', 'pass'): 1,
 ('app/agents.py', '_write_ws', 'assign-default', 'mine = {}'): 1,
 ('app/agents.py', '_write_ws', 'assign-default', 'rules = ""'): 1,
 ('app/agents.py', 'devin_config', 'assign-default', 'rules = ""'): 1,
 ('app/agents.py', 'fail', 'assign-default', 'rows = []'): 1,
 ('app/agents.py', 'prepare', 'assign-default', 'old = ""'): 1,
 ('app/agents.py', 'prepare', 'assign-default', 'rules = ""'): 1,
 ('app/agents.py', 'profile', 'assign-default', 'installed = False'): 1,
 ('app/agents.py', 'profile', 'assign-default', 'missing = []'): 1,
 ('app/agents.py', 'profile', 'assign-default', 'ready = False'): 1,
 ('app/bridge_ambient.py', 'ambient_init', 'assign-default', 'ok = False'): 1,
 ('app/bridge_channels.py', '_lark_post', 'assign-default', 'mid = None'): 1,
 ('app/bridge_commands.py', 'owner_welcome', 'assign-default', 'st = {}'): 1,
 ('app/bridge_commands.py', 'project_init_command', 'assign-default', 'rolled = False'): 1,
 ('app/bridge_marks.py', 'ident_serve', 'assign-default', 'recs = None'): 2,
 ('app/bridge_marks.py', 'task_cmd', 'assign-default', 'wo = {}'): 1,
 ('app/channels/feishu.py', 'chat_is_private', 'assign-default', 'info = {}'): 1,
 ('app/bridge_relay.py', 'relay_post', 'assign-default', 'ok = False'): 1,
 ('app/bridge_routing.py', 'hook_command', 'assign-default', 'rate = 0'): 1,
 ('app/bridge_routing.py', 'hook_staged', 'assign-default', 's = None'): 1,
 ('app/bridge_turns.py', 'dispatch', 'assign-default', 'r = None'): 1,
 ('app/bridge_turns.py', 'run_claude', 'assign-default', 'again = None'): 2,
 ('app/bridge_turns.py', 'stream_claude', 'assign-default', 'line = ""'): 1,
 ('app/bridge_watch.py', 'direct_out', 'assign-default', 'out = False'): 1,
 ('app/bridge_watch.py', '_task_tick', 'assign-default', 'ok = False'): 1,
 ('app/bridge_watch.py', '_task_tick', 'assign-default', 'said = False'): 1,
 ('app/bridge_watch.py', 'tell_origin', 'assign-default', 'ok = False'): 1,
 ('app/delivery.py', '_next_id', 'assign-default', 'old = []'): 1,
 ('app/fsio.py', 'bump', 'assign-default', 'n = 0'): 1,
 ('app/fsio.py', 'bump', 'assign-default', 'st = None'): 1,
 ('app/gate.py', 'run', 'assign-default', 'rc = None'): 1,
 ('app/hooks/hook_supervisor.py', 'run_entry', 'assign-default', 'out = b""'): 1,
 ('app/keyed.py', '_load', 'assign-default', 'd = {}'): 1,
 ('app/keyed.py', 'current', 'assign-default', 'base = 0'): 1,
 ('app/keyed.py', 'current', 'assign-default', 'gen = 0'): 1,
 ('app/keyed.py', 'register', 'assign-default', 'base = 0'): 1,
 ('app/keyed.py', 'register', 'assign-default', 'gen = 0'): 1,
 ('app/members.py', '_mail_load', 'assign-default', 'd = {}'): 1,
 ('app/members.py', '_projects5', 'assign-default', 'ses = {}'): 1,
 ('app/members.py', 'agent_warnings', 'assign-default', 'notices = {}'): 1,
 ('app/members.py', 'load', 'assign-default', 'd = {}'): 1,
 ('app/members.py', 'migrate', 'assign-default', 'sp = {}'): 1,
 ('app/members.py', 'migrate', 'assign-default', 'team = {}'): 1,
 ('app/members.py', 'pload', 'assign-default', 'd = {}'): 1,
 ('app/pack.py', '_plan_pack_impl', 'or-default', 'return _file_text(pack, rel) or ""'): 1,
 ('app/pack.py', 'read_pack_dir', 'assign-default', 'data = None'): 1,
 ('app/pack.py', 'read_pack_dir', 'assign-default', 'names = []'): 1,
 ('app/pack.py', 'read_pack_dir', 'assign-default', 'root_names = []'): 1,
 ('app/pack.py', 'validate_manifest', 'assign-default', 'okp = False'): 1,
 ('app/perms.py', 'load', 'assign-default', 'd = {}'): 1,
 ('app/present.py', 'fmt_duration', 'assign-default', 'sec = 0'): 1,
 ('app/review.py', '_alert_once', 'assign-default', 'd = {}'): 1,
 ('app/review.py', 'fire', 'assign-default', 'payload = None'): 1,
 ('app/scheduler.py', 'probe', 'assign-default', 'out = None'): 1,
 ('app/scheduler.py', 'scope_text', 'assign-default', 's = {}'): 1,
 ('app/scheduler.py', 'watchdog', 'assign-default', 'st = {}'): 1,
 ('app/tasks.py', 'cli', 'assign-default', 'ql = ""'): 1,
 ('app/tasks.py', 'freeze_legacy_scope', 'assign-default', 'same = False'): 2,
 ('app/tasks.py', 'freeze_legacy_scope', 'assign-default', 'sc = {}'): 1,
 ('app/tasks.py', 'note_agent_model', 'assign-default', 'd = {}'): 1,
 ('app/tasks.py', 'persona_list', 'assign-default', 'n = 0'): 1,
 ('app/tasks_box.py', '_outbox_ack', 'assign-default', 'late = False'): 1,
 ('app/tasks_box.py', '_private_cover', 'assign-default', 'isdir = False'): 1,
 ('app/tasks_box.py', '_sandbox', 'assign-default', 'hub_safe = False'): 1,
 ('app/tasks_run.py', 'accept_out', 'assign-default', 'so = None'): 1,
 ('app/tasks_run.py', 'runtime', 'assign-default', 'd = {}'): 1,
 ('app/tasks_run.py', 'set_runtime', 'assign-default', 'd = {}'): 1,
 ('app/tasks_team.py', 'handback_take', 'assign-default', 'rec = None'): 1,
 ('app/tasks_team.py', 'handover_take', 'assign-default', 'rec = None'): 1,
 ('app/tasks_team.py', 'old_marks', 'assign-default', 'hb = None'): 1,
 ('app/tasks_team.py', 'record_text', 'assign-default', 'conv = ""'): 1,
 ('app/team.py', 'gate_conf', 'assign-default', 'raw_project = ""'): 1,
 ('app/team.py', 'workflow_issues', 'or-default', 'return workflow(cc, inst=inst, cfg=cfg).get("error") or ""'): 1,
 ('app/webhook.py', 'managed', 'assign-default', 'd = {}'): 1,
 ('app/webhook.py', 'secrets_load', 'assign-default', 'd = {}'): 1,
 ('app/wfpath.py', '_open_secure', 'assign-default', 'rp = ""'): 2,
 ('app/feishu_tasks.py', '__init__', 'assign-default', 'self.lists = {}'): 1,
 ('app/feishu_tasks.py', '__init__', 'assign-default', 'self.st = {}'): 1,
 ('app/hooks/git_guard.py', '<module>', 'assign-default', 'cred = []'): 1,
 ('app/hooks/lark_identity.py', '<module>', 'assign-default', 'cfg = {}'): 1,
 ('app/hooks/mcp_guard.py', '<module>', 'assign-default', 'allow = []'): 1,
 ('app/hooks/mcp_guard.py', '<module>', 'assign-default', 'cfg = {}'): 1,
 ('app/hooks/private_guard.py', '<module>', 'assign-default', 'SCOPE_READ = []'): 1,
 ('app/hooks/private_guard.py', '<module>', 'assign-default', 'projects = {}'): 1,
 ('app/hooks/wecom_guard.py', '<module>', 'assign-default', 'cfg = {}'): 1,
 ('app/hooks/wire_check.py', '<module>', 'assign-default', 'rc = 0'): 1,
 ('app/hooks/wire_check.py', 'main', 'assign-default', 'kind, payload = "", b""'): 1,
 ('app/pack.py', 'validate_pack', 'assign-default', 'errors = []'): 1,
 ('app/skillhub.py', '__enter__', 'assign-default', 'self.f = None'): 2,
 ('app/skillhub.py', 'load_diag', 'assign-default', 'd, err = {}, ""'): 1,
 ('app/skillhub.py', 'mount', 'assign-default', 'cleanup = ""'): 1,
 ('app/tasks.py', '<module>', 'assign-default', '_cb = ""'): 1,
 ('app/tasks.py', 'freeze_legacy_scope', 'assign-default', 'same = False'): 2,
 ('app/wfpath.py', '_open_one', 'assign-default', 'is_link = False'): 1,
 ('app/wfpath.py', '_open_secure', 'assign-default', 'rp = ""'): 2,
 ('app/tasks.py', '_inbox_state', 'assign-default', 'st = {"fetched": {}, "ack": {}}'): 1,
 ('app/wfpath.py', 'link_hops', 'break', 'break'): 1,
}

# 共享飞书网关清场的正常竞态和轮询阴性：进程先退出、别的用户进程读不了、队列超时都不是失败；
# 权限以外的真错误已经上抛或写进日志，登记只覆盖这几条做不到别的结果的扫描/轮询分支。
REGISTRY.update({
    ('app/bridge_channels.py', '_pid_running', 'return-default', 'return False'): 1,   # stat 刚好消失就是进程已退出；清场目标已经达到
    ('app/bridge_channels.py', '_proc_entries', 'continue', 'continue'): 1,   # 扫 /proc 时进程先退出，或别的用户进程 cwd/cmdline 读不了：认不出就不当本实例进程，失败关闭
    ('app/bridge_channels.py', 'pump', 'continue', 'continue'): 1,   # queue.get(timeout) 超时是轮询阴性，不是错误；下一轮再取
    ('app/bridge_channels.py', 'stop_stale_feishu_transport', 'continue', 'continue'): 1,   # SIGTERM 前进程刚好退出：清场目标已经达到
    ('app/bridge_channels.py', 'stop_stale_feishu_transport', 'pass', 'pass'): 1,   # SIGKILL 前进程刚好退出：清场目标已经达到；权限等其它 OSError 已写 warning
})

# #163 零工具单轮的正常收尾抢尾：对方已经退出、非阻塞管道 select 后偶发未就绪、收尾时 fd 已关上。
# 这些不是把失败换成空结果接着跑；每一条只登记它自己的场景，别把新兜底塞进这一段。
REGISTRY.update({
    ('app/agents.py', '_kids_of', 'continue', 'continue'): 1,   # 扫 /proc 时那个进程先退出或 stat 还没读完：死了的不用杀，跳过它
    ('app/agents.py', '_kill_group', 'pass', 'pass'): 1,   # 要杀的进程组已经退出：收尾目标已经达到
    ('app/agents.py', 'drain', 'continue', 'continue'): 1,   # 非阻塞读在 select 后偶发仍未就绪：回到下一轮轮询
    ('app/agents.py', 'drain', 'pass', 'pass'): 1,   # stderr 读端收尾时已经关上：只归这个线程关，重复关无害
    ('app/agents.py', 'feed_in', 'continue', 'continue'): 1,   # 非阻塞写在 select 后偶发仍未就绪：回到下一轮轮询
    ('app/agents.py', 'feed_in', 'pass', 'pass'): 2,   # 被测程序先关闭 stdin（BrokenPipe）或写端收尾时已经关上
    ('app/agents.py', 'judge', 'continue', 'continue'): 1,   # 非阻塞读在 select 后偶发仍未就绪：回到下一轮轮询
    ('app/agents.py', 'judge', 'pass', 'pass'): 1,   # stdout 读端收尾时已经关上：只归这个线程关，重复关无害
    ('app/agents.py', 'kill_pid', 'pass', 'pass'): 1,   # 要补刀的进程已经退出：收尾目标已经达到
    ('app/agents.py', 'zero_launch', 'pass', 'pass'): 2,   # 起进程失败时关闭还没交出去的管道；收尾关闭报告管道，重复关无害
})

# #169 隐式模型/思考档只是展示前的只读探知：函数合同就是探不到返回空串、不猜。
REGISTRY.update({
    ('app/agents.py', 'implicit_model_effort', 'continue', 'continue'): 1,   # 用户级配置不存在、读不了或坏 JSON：跳过这份继续看下一处；探不到按合同返回空串
    ('app/agents.py', 'implicit_model_effort', 'assign-default', 'stamp = 0'): 1,   # 程序文件 stat 失败只影响缓存键：按 0 让它失效重探，不把探测失败当成模型配置
})

# R8 升级护栏：命令切不开时，文字里有 tasks.py 和 upgrade 就按可能升级拒绝；没有就交给其它规则，不能因为切不开就拦掉所有命令
REGISTRY.update({
    ('app/hooks/scope_guard.py', 'tasks_upgrade_command', 'return-default', 'return "unknown" if _upgrade_text_hit(cmd) else ""'): 1,   # 空串表示“不是升级命令”，命令切不开本身不是错误；其余护栏照常判
})

# #134 成员引用的落盘核对（fsio.check_state → members.check_state）：原来盘上那份只用来分“哪些是新写的”，读不到时往严的方向办，不放行
REGISTRY.update({
    ('app/members.py', '_read', 'return-default', 'return None'): 2,   # 这个文件还没建过，或盘上原来那份不是 JSON：分不出新旧，按“全是新写的”逐个核（更严）；要写的内容本身不是 JSON 的在 fsio 那边已经拒写
})

# 时区和 patch_json 的探测阴性、并发重试与正常收尾：空值只表示“没有这个文件/这条规则”，并发冲突会重读重试；
# 时区探测里权限等真错误不在这里吞。坏消息时间戳已经写进日志，调用方跳过那条消息，不再把它当成 epoch 0。
REGISTRY.update({
    ('app/bridge_turns.py', '_ts', 'return-default', 'return None'): 1,   # create_time 不是约定的系统本地时间：warning 进日志，fetch_context/ambient 跳过这条消息
    ('app/fsio.py', '_write_exact_mode', 'assign-default', 'now = None'): 1,   # None 是“换上之前目标仍不存在”的哨兵，和 patch_json 读到的 raw=None 对比；不是失败结果
    ('app/fsio.py', '_write_exact_mode', 'pass', 'pass'): 1,   # 原写入已经报错时清理临时文件不能再盖住原错；临时文件先被别人删掉也算收尾完成
    ('app/fsio.py', 'patch_json', 'continue', 'continue'): 1,   # 读到换上之间目标变了：放弃这次临时文件，按新内容重算重试
    ('app/tz.py', '_canonical_names', 'continue', 'continue'): 1,   # TZPATH 里某个 zone1970.tab/zone.tab 不存在是正常探测阴性，继续看下一个；权限等其它 OSError 会抛出
    ('app/tz.py', '_localtime_copy_name', 'return-default', 'return ""'): 1,   # localtime 不存在表示机器没有这份文件，按探测链继续退到 UTC；权限等其它 OSError 会抛出
    ('app/tz.py', '_localtime_name', 'return-default', 'return ""'): 1,   # localtime 不存在或悬空是正常探测阴性，按探测链继续退到 UTC；权限等其它 OSError 会抛出
    ('app/tz.py', '_read_file', 'return-default', 'return b""'): 1,   # 扫 tzdata 时候选文件刚好不存在：这份按不匹配处理；权限等其它 OSError 会抛出
    ('app/tz.py', '_rule_date', 'return-default', 'return None'): 1,   # POSIX 规则串里的日期规则不合法：这个 TZ 认不出，按探测链继续退；None 是解析阴性的合同
    ('app/tz.py', 'valid_name', 'return-default', 'return False'): 1,   # 这是“能不能加载”的谓词：ZoneInfoNotFoundError/ValueError 的答案是 False，不是失败被吞
})

# 上手向导的换入日志：两处是正常收尾和正常状态，不是把失败换成本地默认值继续跑（同文件里读不了、删不掉的都抛给调用方报主人）。
REGISTRY.update({
    ('app/setupjournal.py', 'read', 'return-default', 'return None'): 1,   # 实例里没有换入日志是正常状态（上次安装收尾干净）：没东西要回滚，不是失败
})


def is_default(n):
    if n is None: return True
    if isinstance(n, ast.Constant) and n.value in (None, False, 0, '', b''): return True
    if isinstance(n, (ast.List, ast.Dict, ast.Set)) and not (getattr(n, 'elts', []) or getattr(n, 'keys', [])): return True
    if isinstance(n, ast.Tuple) and (not n.elts or all(is_default(x) for x in n.elts)): return True
    if isinstance(n, ast.Call) and not n.args and not n.keywords and isinstance(n.func, ast.Name) and n.func.id in ('list', 'dict', 'tuple', 'set', 'frozenset'): return True
    return False


def emptyish(n):
    """会被当成“没有结果”的空默认值。0 常见于计数器，单凭它不算静默兜底。"""
    return is_default(n) and not (isinstance(n, ast.Constant) and n.value == 0)


def nested_default_shape(n):
    """写死的嵌套放行配置：{'private': {'paths': []}} 这种，叶子落到空默认值。"""
    if emptyish(n): return True
    if isinstance(n, ast.Dict): return bool(n.values) and all(nested_default_shape(v) for v in n.values if v is not None)
    if isinstance(n, (ast.List, ast.Tuple, ast.Set)): return bool(n.elts) and all(nested_default_shape(x) for x in n.elts)
    return False


def has_or_default(n):
    """表达式的结果本身是不是 `x or 空默认值`；藏在深层参数里的 `cfg or {}` 不一定决定返回值，不算。"""
    if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or): return any(emptyish(v) for v in n.values[1:])
    if isinstance(n, ast.Call) and n.args: return has_or_default(n.args[0])
    if isinstance(n, ast.IfExp): return has_or_default(n.body) or has_or_default(n.orelse)
    return False


def ifexp_has_default(n):
    if not isinstance(n, ast.IfExp): return False
    if emptyish(n.body) and emptyish(n.orelse): return True
    # 另一臂是函数调用时，None/空值常常是“没有错误/不用处理”的正常控制流；静态看不出来，先不算
    for empty, other in ((emptyish(n.body), n.orelse), (emptyish(n.orelse), n.body)):
        if empty and not isinstance(other, ast.Call): return True
    return has_or_default(n.body) or has_or_default(n.orelse)


def zero_exit_call(n):
    if not isinstance(n, ast.Call): return False
    f = n.func
    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
    base = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ''
    if name == '_exit' and base == 'os':
        return len(n.args) == 1 and isinstance(n.args[0], ast.Constant) and n.args[0].value in (0, False)
    if name != 'exit' or (base and base != 'sys'): return False
    return not n.args or is_default(n.args[0])


def zero_system_exit(n):
    if not isinstance(n, ast.Raise) or n.exc is None: return False
    x = n.exc
    if isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id == 'SystemExit':
        return not x.args or is_default(x.args[0])
    return isinstance(x, ast.Name) and x.id == 'SystemExit'


def defaultish_expr(n):
    return is_default(n) or nested_default_shape(n) or has_or_default(n) or ifexp_has_default(n)


def _src(text, n):
    return ' '.join(((ast.get_source_segment(text, n) or ast.unparse(n)).strip().replace('\n', ' ')).split())[:100]


def _walk_no_nested(n):
    """遍历 except 分支，但不钻进嵌套函数/类：那里的兜底归嵌套作用域自己。"""
    stack = list(ast.iter_child_nodes(n))
    while stack:
        x = stack.pop()
        yield x
        if not isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            stack += list(ast.iter_child_nodes(x))


def re_search_name(src, name):
    return any(part == name or part.startswith(name + '.') or part.startswith(name + '[') for part in re_split_names(src))


def re_split_names(src):
    import re
    return [x for x in re.split(r"[^A-Za-z0-9_]+", src) if x]


def scan_text(text, rel='<memory>'):
    """一份源码里的命中点 [(文件, 函数, 种类, 源码片段, 行号)]。嵌套函数里的 except 归嵌套函数，不算外层的。"""
    tree = ast.parse(text)
    parent = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    rows = []

    def scope_of(n):
        x = n
        while id(x) in parent:
            x = parent[id(x)]
            if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)): return x.name
        return '<module>'

    def owner_fn(n):
        x = n
        while id(x) in parent:
            x = parent[id(x)]
            if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)): return x
        return None

    def in_except(n):
        x = n
        while id(x) in parent:
            x = parent[id(x)]
            if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)): return None, True
            if isinstance(x, ast.ExceptHandler): return x, False
            if isinstance(x, ast.Try): return None, False   # 嵌套 try 的 try/finally/else 不是外层 except 分支
        return None, False

    for n in ast.walk(tree):
        kind = ''
        if isinstance(n, ast.Pass): kind = 'pass'
        elif isinstance(n, ast.Continue): kind = 'continue'
        elif isinstance(n, ast.Break): kind = 'break'
        elif isinstance(n, ast.Return) and (is_default(n.value) or ifexp_has_default(n.value) or zero_exit_call(n.value)): kind = 'return-default'
        elif isinstance(n, ast.Expr) and zero_exit_call(n.value): kind = 'exit-allow'
        elif zero_system_exit(n): kind = 'exit-allow'
        if kind:
            handler, boundary = in_except(n)
            if handler is not None and not boundary:
                rows.append((rel, scope_of(n), kind, _src(text, n), n.lineno))

    # except 里把变量改回空默认值：就算默认值在分支里 return、分支外 return，或只是换掉结果状态，都算静默兜底
    for h in [x for x in ast.walk(tree) if isinstance(x, ast.ExceptHandler)]:
        for n in _walk_no_nested(h):
            if isinstance(n, ast.Assign) and defaultish_expr(n.value) or isinstance(n, ast.AnnAssign) and n.value is not None and defaultish_expr(n.value):
                rows.append((rel, scope_of(n), 'assign-default', _src(text, n), n.lineno))
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'setdefault' and len(n.args) >= 2 and is_default(n.args[1]):
                rows.append((rel, scope_of(n), 'mutate-default', _src(text, n), n.lineno))

    # finally 里把结果改回空默认值：异常路径和正常路径都被它盖住
    for tr in [x for x in ast.walk(tree) if isinstance(x, ast.Try) and x.finalbody]:
        for n in list(tr.finalbody):
            for x in [n] + list(_walk_no_nested(n)):
                if isinstance(x, ast.Assign) and (has_or_default(x.value) or ifexp_has_default(x.value)):
                    rows.append((rel, scope_of(x), 'assign-default', _src(text, x), x.lineno))

    # contextlib.suppress 本身就是静默兜底：with 和装饰器两种写法都算
    for n in ast.walk(tree):
        hit = ''
        if isinstance(n, ast.With):
            for it in n.items:
                src = ast.unparse(it.context_expr)
                if 'contextlib.suppress' in src or src.startswith('suppress('): hit = _src(text, n)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in n.decorator_list:
                src = ast.unparse(d)
                if 'contextlib.suppress' in src or src.startswith('suppress('): hit = '@' + src
        if hit: rows.append((rel, scope_of(n), 'suppress', hit[:100], n.lineno))

    # try/except 之后 return x or 空默认值：异常路径拿不到 x 或 x 被置空时，失败被换成默认值
    for fn in [x for x in ast.walk(tree) if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        if not any(isinstance(x, ast.ExceptHandler) for x in ast.walk(fn)): continue
        for n in ast.walk(fn):
            if isinstance(n, ast.Return) and isinstance(n.value, ast.BoolOp) and isinstance(n.value.op, ast.Or) and any(is_default(x) for x in n.value.values[1:]):
                rows.append((rel, fn.name, 'or-default', _src(text, n), n.lineno))
    return rows

SUPPORT_HOOKS = {'hook_failclosed.py', 'hook_supervisor.py', 'wire_check.py'}


def tracked_py(dirpath):
    """dirpath 这一层 git 管的 Python 文件（不递归到子目录）。"""
    return [p for p in repo_files('app') if p.parent == dirpath and p.suffix == '.py']


def scaffold_wired_hooks():
    """scaffold 的 settings 里 hook("x.py") 接进去的钩子清单。清单只是盘点，安全断言靠下面的真实运行。"""
    tree = ast.parse((ROOT / 'scripts' / 'scaffold.py').read_text(encoding='utf-8'))
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'settings' for t in n.targets):
            for x in ast.walk(n.value):
                if isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id == 'hook' and x.args and isinstance(x.args[0], ast.Constant):
                    out.add(x.args[0].value)
    return out


def guard_hook_inventory():
    """行为结构测试管所有 Python 护栏入口：app/hooks/ 下的，加上 scaffold 接进 settings 的。支撑进程和兜底模块不是入口。"""
    disk = {p.name for p in tracked_py(APP / 'hooks')} - SUPPORT_HOOKS
    return sorted(disk | {x for x in scaffold_wired_hooks() if x.endswith('.py')} - SUPPORT_HOOKS)


def calls_hook_failclosed_install(path):
    """这份护栏入口的语法树里有没有 hook_failclosed.install()。只认显式调用， import 了不算。"""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    aliases, direct = {'hook_failclosed'}, set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name == 'hook_failclosed': aliases.add(a.asname or 'hook_failclosed')
        elif isinstance(n, ast.ImportFrom) and n.module == 'hook_failclosed':
            direct.update(a.asname or a.name for a in n.names if a.name == 'install')
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call): continue
        f = n.func
        if isinstance(f, ast.Attribute) and f.attr == 'install' and isinstance(f.value, ast.Name) and f.value.id in aliases: return True
        if isinstance(f, ast.Name) and f.id in direct: return True
    return False


def hook_behavior_instance(td):
    """把 app/ 的代码和护栏模板复制成一份最小实例：钩子的相对 import、tasks.py 读同目录 config.json 都和线上一致。"""
    inst = td / 'inst'
    (inst / 'hooks').mkdir(parents=True)
    for p in tracked_py(APP): shutil.copy2(p, inst / p.name)
    for p in tracked_py(APP / 'hooks'): shutil.copy2(p, inst / 'hooks' / p.name)
    (inst / 'claude-settings.json').write_text('{"hooks": {"PreToolUse": []}}', encoding='utf-8')
    return inst


def hook_failclosed_problems():
    """每个护栏入口都 static 断言装了 hook_failclosed.install()，再喂几类坏输入真跑：坏 stdin、config.json 读不到或坏 JSON、claude-settings.json 坏 JSON。
    配置类输入不替护栏判定该放还是该拦（有的配置有安全缺省），但内部异常不许吐 traceback，也不许用 0/2 以外的退出码；exit 2 必须写原因。"""
    problems = []
    with tempfile.TemporaryDirectory() as tds:
        td = Path(tds)
        inst = hook_behavior_instance(td)
        valid_cfg = inst / 'config.json'
        valid_input = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': 'echo hi'}, 'cwd': str(td)}, ensure_ascii=False)
        scenarios = [
            ('stdin 不是 JSON', 'not json', '{}', '{"hooks": {"PreToolUse": []}}', True),
            ('stdin 形状不对', '[]', '{}', '{"hooks": {"PreToolUse": []}}', True),
            ('config.json 读不到', valid_input, None, '{"hooks": {"PreToolUse": []}}', False),
            ('config.json 是坏 JSON', valid_input, '{bad', '{"hooks": {"PreToolUse": []}}', False),
            ('claude-settings.json 是坏 JSON', valid_input, '{}', '{bad', False),
        ]
        for name in guard_hook_inventory():
            src = APP / 'hooks' / name
            if not src.exists():
                problems.append(f'scaffold 接进的钩子不存在：{name}')
                continue
            if not calls_hook_failclosed_install(src):
                problems.append(f'{name} 没有调用 hook_failclosed.install()；内部异常没有失败关闭。装 hook_failclosed.install()。')
            path = inst / 'hooks' / name
            if not path.exists():
                problems.append(f'{name} 没复制进行为检查实例')
                continue
            for label, stdin, cfg_text, settings_text, strict in scenarios:
                if cfg_text is None: valid_cfg.unlink(missing_ok=True)
                else: valid_cfg.write_text(cfg_text, encoding='utf-8')
                (inst / 'claude-settings.json').write_text(settings_text, encoding='utf-8')
                env = dict(os.environ, FCB_CONFIG=str(valid_cfg), FCB_OWNER='1', FCB_PRIVATE='1', YB_HOOK_LOG=str(td / 'hook.log'), PYTHONDONTWRITEBYTECODE='1')
                env.pop('FCB_TASK_ID', None); env.pop('FCB_SCOPE', None); env.pop('FCB_SCHEDULE', None)
                if strict: env['FCB_TASK_ID'] = '1'   # 任务类钩子先看到任务号才会读 stdin；坏输入在碰任务状态之前就应当失败关闭
                try:
                    r = subprocess.run([sys.executable, str(path)], input=stdin, capture_output=True, text=True, env=env, timeout=12)
                except subprocess.TimeoutExpired:
                    problems.append(f'{name} 吃{label} 12 秒没退出')
                    continue
                bad_shape = r.returncode not in (0, 2) or 'Traceback (most recent call last)' in r.stderr or (r.returncode == 2 and not r.stderr.strip())
                if strict and (r.returncode != 2 or not r.stderr.strip()): bad_shape = True
                if bad_shape:
                    problems.append(f'{name} 吃{label}没有失败关闭：exit {r.returncode}，stderr 末尾 {(r.stderr or "")[-120:]!r}。装 hook_failclosed.install()。')
    return problems


def scan_app():
    rows = []
    for p in app_python_sources():
        rows += scan_text(p.read_text(encoding='utf-8'), p.relative_to(ROOT).as_posix())
    return rows


def counts(rows):
    return collections.Counter((path, func, kind, src) for path, func, kind, src, _ in rows)


class SilentFallbackRatchetTest(unittest.TestCase):
    def test_scanner_finds_only_silent_except_branches(self):
        src = 'def f():\n    try: x()\n    except ValueError: pass\n'
        self.assertEqual(counts(scan_text(src)), collections.Counter({('<memory>', 'f', 'pass', 'pass'): 1}))
        loud = 'def f():\n    try: x()\n    except ValueError: return None, "为什么不行"\n'
        self.assertEqual(counts(scan_text(loud)), collections.Counter())
        nested = 'def f():\n    try: x()\n    except ValueError:\n        def g():\n            try: y()\n            except ValueError: pass\n'
        self.assertEqual(counts(scan_text(nested)), collections.Counter({('<memory>', 'g', 'pass', 'pass'): 1}))
        os_exit = 'import os\ndef f():\n    try: x()\n    except ValueError: os._exit(0)\n'
        self.assertEqual(counts(scan_text(os_exit)), collections.Counter({('<memory>', 'f', 'exit-allow', 'os._exit(0)'): 1}))
        nonzero = 'import os\ndef f():\n    try: x()\n    except ValueError: os._exit(2)\n'
        self.assertEqual(counts(scan_text(nonzero)), collections.Counter())

    def test_registry_only_shrinks(self):
        scanned = scan_app()
        now = counts(scanned)
        old = collections.Counter(REGISTRY)
        extra = now - old
        missing = old - now
        problems = []
        for key, n in sorted(extra.items()):
            rows = [r for r in scanned if r[:4] == key]
            at = rows[0][-1] if rows else 0
            problems.append(f'新增 {n} 处 {key[0]}:{key[1]} 第 {at} 行 {key[2]} `{key[3]}`。{FIX}')
        for key, n in sorted(missing.items()):
            problems.append(f'少了 {n} 处 {key[0]}:{key[1]} {key[2]} `{key[3]}`：这是好事，把 REGISTRY 对应条数减掉；不是删掉失败的原因。')
        problems += hook_failclosed_problems()
        self.assertEqual(problems, [], '\n'.join(problems))


if __name__ == '__main__':
    unittest.main()
