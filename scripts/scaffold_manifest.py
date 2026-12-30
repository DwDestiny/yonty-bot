"""实例顶层软链清单的唯一来源：scaffold 建哪些，setup 向导就认哪些。

Input:  无（纯常量，给 scripts/scaffold.py 和 scripts/setup.py 共用）
Output: CODE、CODE_DIRS、HOOKS、INSTANCE_LINKS、RETIRED
Pos:    scripts/ 下的共享清单；改实例顶层结构只改这里
"""

CODE = ("bridge.py", "tasks.py", "actor.py", "rules_size.py", "wfpath.py", "wfpath_tree.py", "wfpath_heredoc.py", "wfpath_ind_strip.py", "wfpath_ind_scan.py", "wfpath_ind_xargs.py", "wfpath_inline.py", "wfpath_writes.py", "wfpath_commit.py", "bridge_channels.py", "bridge_turns.py", "bridge_keep.py", "bridge_marks.py", "bridge_commands.py", "slash_registry.py", "bridge_watch.py", "bridge_routing.py", "bridge_relay.py", "bridge_ambient.py", "bridge_perms.py", "bridge_menu.py", "tasks_quota.py", "tasks_team.py", "tasks_run.py", "tasks_box.py", "tasks_finish.py", "tasks_diag.py", "tasks_cloud.py", "tasks_env.py", "tasks_mcp.py", "tasks_stream.py", "tasks_lifecycle.py", "tasks_tree_core.py", "tasks_tree_needs.py", "tasks_tree_ops.py", "tasks_index.py", "tasks_cost.py", "tasks_team_ops.py", "tasks_sandbox.py", "tasks_cli.py", "upgrade.py", "delivery.py", "resources.py", "devices.py", "scheduler.py", "actions.py", "fsio.py", "outbox.py", "team.py", "updates.py", "agent_updates.py", "decide.py", "agents.py", "agents_claude.py", "agents_agy_core.py", "agents_agy_svc.py", "agents_agy_acp.py", "agents_agy_cls.py", "agents_pi_guard.py", "agents_devin_acp.py", "agents_devin_cloud.py", "agents_discover.py", "agents_avail.py", "agents_routing.py", "acp.py", "gate.py", "ops.py", "merge_pr.py", "feishu_tasks.py", "retro.py", "grants.py", "webhook.py", "members.py", "members_names_store.py", "members_names_lookup.py", "members_projects.py", "members_perms.py", "members_widen.py", "members_add.py", "members_set.py", "members_profile.py", "members_mailbox.py", "members_cli.py", "projects.py", "perms.py", "permcaps.py", "review.py", "i18n.py", "tr.py", "proto.py", "proto_wire.py", "proto_handlers.py", "proto_channels.py", "proto_board.py", "voice.py", "present.py", "psecrets.py", "sysreq.py", "tz.py", "scrub.py", "replay.py", "keyed.py", "skillhub.py", "setupjournal.py", "deps.json")
CODE_DIRS = ("channels", "platforms", "texts")   # 代码目录另列：CODE 里只放文件，实例和测试夹具都照它逐个 read_text/copy
HOOKS = ("hook_failclosed.py", "lark_identity.py", "private_guard.py", "wecom_guard.py", "git_guard.py", "task_inbox.py", "mcp_guard.py", "command_guard.py",
         "device_guard.py", "irreversible_gate.py", "scope_guard.py", "scope_guard_paths.py", "scope_guard_cred.py",
         "scope_guard_cred_scan.py", "scope_guard_lex.py", "scope_guard_readers.py", "scope_guard_classify.py",
         "scope_guard_git.py", "scope_guard_eval.py", "agent_hook.py", "hook_supervisor.py", "wire_check.py", "agy_hook.sh", "devin_hook.sh", "pi_guard.mjs")
# scaffold 在实例顶层建的软链：顶层的 current 另有专门处理，不在这份清单里
INSTANCE_LINKS = CODE + CODE_DIRS + ("hooks", "workflows", "docs-agent")
# 退役的顶层软链：以前在清单里、后来删了的（pack.py 随模式包整套删掉）。升级和 scaffold 时清掉——
# 只删确实指向 current/<同名> 的软链，实文件和指向别处的不碰
RETIRED = ("pack.py",)
