"""斜杠命令唯一登记表：名字、使用人、私聊/群、帮助文字键、功能地图条目和分发归属。

Input:  无（纯数据；动态批准动词、可配置旁听命令由调用方传入）
Output: COMMAND_REGISTRY 和匹配/派生助手；bridge 分发、/help、功能地图棘轮共用
Pos:    命令面的唯一来源。加命令先在这里加一行；不要在帮助、分发、地图里各自登记
"""

HELP_ORDER = ("assign", "progress", "members", "automation", "perms", "agents", "system")

# 一条命令一行。owner/private/tasks/ambient/decide 是显示和分发约束；help=False 是不写进 /help 的命令面。
# 同一个 slash 下的子命令各占一行（/member 的改名和别名、/task 的存档后清）；map_usage=True 的行，功能地图按帮助里的整条写法（带操作数）单独验一条，地图棘轮从这里读，不在测试的 EXTRA_REQUIRED 另加例外。
COMMAND_REGISTRY = {
    'projects_init': {'slash': '/projects', 'usage': 'help.usage.projects_init', 'desc': 'help.cmd.projects_init', 'group': 'assign', 'feature': 'projects.md', 'handler': 'project_init', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'member_prefix': {'slash': '', 'usage': 'help.usage.member_prefix', 'desc': 'help.cmd.member_prefix', 'group': 'assign', 'feature': 'members.md', 'handler': 'route', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'task_follow': {'slash': '', 'usage': 'help.usage.task_follow', 'desc': 'help.cmd.task_follow', 'group': 'assign', 'feature': 'slash-commands.md', 'handler': 'task_follow', 'owner': False, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'tasks': {'slash': '/tasks', 'usage': 'help.usage.tasks', 'desc': 'help.cmd.tasks', 'group': 'progress', 'feature': 'slash-commands.md', 'handler': 'task', 'owner': False, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'task': {'slash': '/task', 'usage': 'help.usage.task', 'desc': 'help.cmd.task', 'group': 'progress', 'feature': 'slash-commands.md', 'handler': 'task', 'owner': False, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'task_clean_archive': {'slash': '/task', 'map_usage': True, 'usage': 'help.usage.task_clean_archive', 'desc': 'help.cmd.task_clean_archive', 'group': 'progress', 'feature': 'slash-commands.md', 'handler': 'task', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'todo': {'slash': '/todo', 'usage': 'help.usage.todo', 'desc': 'help.cmd.todo', 'group': 'progress', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'status': {'slash': '/status', 'usage': 'help.usage.status', 'desc': 'help.cmd.status', 'group': 'progress', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'why': {'slash': '/why', 'usage': 'help.usage.why', 'desc': 'help.cmd.why', 'group': 'progress', 'feature': 'slash-commands.md', 'handler': 'v2', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'team': {'slash': '/team', 'usage': 'help.usage.team', 'desc': 'help.cmd.team', 'group': 'progress', 'feature': 'slash-commands.md', 'handler': 'task', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'members': {'slash': '/members', 'usage': 'help.usage.members', 'desc': 'help.cmd.members', 'group': 'members', 'feature': 'members.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'member_rename': {'slash': '/member', 'usage': 'help.usage.member_rename', 'desc': 'help.cmd.member_rename', 'group': 'members', 'feature': 'members.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'member_alias': {'slash': '/member', 'usage': 'help.usage.member_alias', 'desc': 'help.cmd.member_alias', 'group': 'members', 'feature': 'members.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'projects': {'slash': '/projects', 'usage': 'help.usage.projects', 'desc': 'help.cmd.projects', 'group': 'members', 'feature': 'projects.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'talk': {'slash': '/talk', 'usage': 'help.usage.talk', 'desc': 'help.cmd.talk', 'group': 'members', 'feature': 'talk.md', 'handler': 'v2', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'back': {'slash': '/back', 'usage': 'help.usage.back', 'desc': 'help.cmd.back', 'group': 'members', 'feature': 'talk.md', 'handler': 'v2', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'bind': {'slash': '/bind', 'usage': 'help.usage.bind', 'desc': 'help.cmd.bind', 'group': 'members', 'feature': 'slash-commands.md', 'handler': 'v2', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'unbind': {'slash': '/unbind', 'usage': 'help.usage.unbind', 'desc': 'help.cmd.unbind', 'group': 'members', 'feature': 'slash-commands.md', 'handler': 'v2', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'listen': {'slash': '/listen', 'usage': 'help.usage.listen', 'desc': 'help.cmd.listen', 'group': 'members', 'feature': 'slash-commands.md', 'handler': 'ambient', 'owner': True, 'private': False, 'tasks': False, 'ambient': True, 'decide': False, 'help': True},
    'schedules': {'slash': '/schedules', 'usage': 'help.usage.schedules', 'desc': 'help.cmd.schedules', 'group': 'automation', 'feature': 'schedules.md', 'handler': 'v2', 'owner': False, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'schedule': {'slash': '/schedule', 'usage': 'help.usage.schedule', 'desc': 'help.cmd.schedule', 'group': 'automation', 'feature': 'schedules.md', 'handler': 'v2', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'webhook': {'slash': '', 'usage': 'help.usage.webhook', 'desc': 'help.cmd.webhook', 'group': 'automation', 'feature': 'webhook.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'webhook_list': {'slash': '/webhook', 'usage': 'help.usage.webhook_list', 'desc': 'help.cmd.webhook_list', 'group': 'automation', 'feature': 'webhook.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'perms': {'slash': '/perms', 'usage': 'help.usage.perms', 'desc': 'help.cmd.perms', 'group': 'perms', 'feature': 'perms.md', 'handler': 'perm', 'owner': True, 'private': True, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'perm_decide': {'slash': '', 'usage': 'help.usage.perm_decide', 'desc': 'help.cmd.perm_decide', 'group': 'perms', 'feature': 'perms.md', 'handler': 'perm', 'owner': True, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'model': {'slash': '/model', 'usage': 'help.usage.model', 'desc': 'help.cmd.model', 'group': 'agents', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'agents': {'slash': '/agents', 'usage': 'help.usage.agents', 'desc': 'help.cmd.agents', 'group': 'agents', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'usage': {'slash': '/usage', 'usage': 'help.usage.usage', 'desc': 'help.cmd.usage', 'group': 'agents', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'quota': {'slash': '/quota', 'usage': 'help.usage.quota', 'desc': 'help.cmd.quota', 'group': 'agents', 'feature': 'slash-commands.md', 'handler': 'quota', 'owner': True, 'private': True, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'cancel': {'slash': '/cancel', 'usage': 'help.usage.cancel', 'desc': 'help.cmd.cancel', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'queue', 'owner': False, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'new': {'slash': '/new', 'usage': 'help.usage.new', 'desc': 'help.cmd.new', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'queue', 'owner': False, 'private': True, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'stop': {'slash': '/stop', 'usage': 'help.usage.stop', 'desc': 'help.cmd.stop', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'v2', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'resume': {'slash': '/resume', 'usage': 'help.usage.resume', 'desc': 'help.cmd.resume', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'v2', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': True},
    'upgrade': {'slash': '/upgrade', 'usage': 'help.usage.upgrade', 'desc': 'help.cmd.upgrade', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'updates': {'slash': '/updates', 'usage': 'help.usage.updates', 'desc': 'help.cmd.updates', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'retro': {'slash': '/retro', 'usage': 'help.usage.retro', 'desc': 'help.cmd.retro', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'decide': {'slash': '/decide', 'usage': 'help.usage.decide', 'desc': 'help.cmd.decide', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': True, 'tasks': False, 'ambient': False, 'decide': True, 'help': True},
    'persona': {'slash': '/persona', 'usage': 'help.usage.persona', 'desc': 'help.cmd.persona', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': True, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'help': {'slash': '/help', 'usage': 'help.usage.help', 'desc': 'help.cmd.help', 'group': 'system', 'feature': 'slash-commands.md', 'handler': 'service', 'owner': False, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': True},
    'allow': {'slash': '/allow', 'approval': 'allow', 'group': 'perms', 'feature': 'perms.md', 'handler': 'perm', 'owner': True, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': False},
    'always': {'slash': '/always', 'approval': 'always', 'group': 'perms', 'feature': 'perms.md', 'handler': 'perm', 'owner': True, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': False},
    'deny': {'slash': '/deny', 'approval': 'deny', 'group': 'perms', 'feature': 'perms.md', 'handler': 'perm', 'owner': True, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': False},
    'approve': {'slash': '/approve', 'approval': 'approve', 'group': 'perms', 'feature': 'perms.md', 'handler': 'perm_or_task', 'owner': True, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': False},
    'reject': {'slash': '/reject', 'approval': 'reject', 'group': 'perms', 'feature': 'perms.md', 'handler': 'perm_or_task', 'owner': True, 'private': False, 'tasks': False, 'ambient': False, 'decide': False, 'help': False},
    'tree': {'slash': '/tree', 'group': 'progress', 'feature': 'slash-commands.md', 'handler': 'task', 'owner': False, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': False},
    'undo': {'slash': '/undo', 'group': 'progress', 'feature': 'slash-commands.md', 'handler': 'task', 'owner': True, 'private': False, 'tasks': True, 'ambient': False, 'decide': False, 'help': False},
}


def token(row, approval_cmd=None, listen=None):
    """这一行的实际第一个词。批准动词按实例配置现拼；旁听命令可被实例改名。"""
    if row.get("approval") and approval_cmd: return approval_cmd(row["approval"])
    if row.get("ambient") and listen: return listen
    return row.get("slash") or ""


def rows():
    return COMMAND_REGISTRY.items()


def slash_rows(approval_cmd=None, listen=None):
    """真正能从聊天里发出的斜杠命令：(命令 id, 第一个词, 行)。没有 slash 的帮助行（成员名前缀、自然语言 webhook）不算。"""
    out = []
    for cid, row in rows():
        tok = token(row, approval_cmd, listen)
        if tok.startswith("/"): out.append((cid, tok, row))
    return out


def matches(text, cid, approval_cmd=None, listen=None):
    """这条消息是不是登记命令 cid（只认命令本身或后面用空白接参数，/members 不算 /member）。
    cid 没登记过时记日志、当没匹配：不许因为一个写错的 id 把整条消息炸掉（静态棘轮管登记核对，这里是运行时兜底）。"""
    row = COMMAND_REGISTRY.get(cid)
    if row is None:
        import logging
        logging.getLogger("slash_registry").warning("slash command id %r is not registered; treating as no match", cid)
        return False
    tok = token(row, approval_cmd, listen)
    return bool(tok) and (text == tok or text.startswith(tok + " ") or text.startswith(tok + "\t"))


def help_tables():
    """/help 用的命令表和分组，从同一份登记派生；顺序就是 COMMAND_REGISTRY 的登记顺序。"""
    commands, groups = {}, {g: [] for g in HELP_ORDER}
    for cid, row in rows():
        if not row.get("help"): continue
        commands[cid] = row
        groups[row["group"]].append(cid)
    return commands, {g: tuple(xs) for g, xs in groups.items()}
