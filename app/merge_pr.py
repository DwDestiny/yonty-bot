"""受控箱外 PR 合并与审批判定契约桩（6.14.0 Wave-0）：先冻结入口签名与失败关闭的默认值，业务实现留给后续波次。

Input:  成员（m）、任务（t）、操作请求（req）、审批请求（x）和执行器（run），由 tasks/bridge 在后续波次注入
Output: 稳定性判定布尔值；参数解析、请求记录、合并回执的契约签名（本波未实现，调用即抛 NotImplementedError）
Pos:    app/ 下的独立合并模块；Wave-1 平台层、审批/护栏层和核心实现接入这里，本波只导出契约和安全默认值
"""

METHODS = ("merge", "squash", "rebase")

__all__ = (
    "METHODS", "member_has_open_line", "member_can_merge", "task_chain_ok",
    "rule_auto_ok", "parse_pr_arg", "request_from_task", "merge_from_ctrl", "execute_approved",
)


def member_has_open_line(tk, m) -> bool:
    """成员是否有开着的线；Wave-0 暂按否。"""
    return False


def member_can_merge(tk, m) -> bool:
    """成员是否可以申请合并；Wave-0 暂按否。"""
    return False


def task_chain_ok(tk, t) -> bool:
    """任务链是否允许合并；Wave-0 暂按否。"""
    return False


def rule_auto_ok(tk, exec_, subject, to, key) -> bool:
    """已有规则能否自动放行；Wave-0 失败关闭，一律不放行。"""
    return False


def parse_pr_arg(tk, pr, repo="") -> tuple:
    """解析 --pr 和 --repo；Wave-0 未实现。"""
    raise NotImplementedError


def request_from_task(tk, m, t, req, rid="", run=None, send_perm=None, supersede_notify=None) -> dict:
    """任务里的成员发起合并请求；Wave-0 未实现。"""
    raise NotImplementedError


def merge_from_ctrl(tk, req, used=None, run=None) -> dict:
    """主控在主人私聊里直接发起合并；Wave-0 未实现。"""
    raise NotImplementedError


def execute_approved(tk, x, yes, why, run=None) -> object:
    """执行已批准的合并请求；Wave-0 未实现。"""
    raise NotImplementedError
