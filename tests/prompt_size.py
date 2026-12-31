"""注入给三种角色（主控聊天、项目主负责人、普通成员）的规则字数度量，中英分别。

Input:  test_accept_flow.Inst 的临时实例（假 Claude、假 IM，不连任何真服务）
Output: measure() 返回 {语言: {角色: 字符数}}；角色的系统提示按产品真入口拼（chat_text / task_text）
Pos:    slim 棘轮（test_prompt_size_ratchet.py）和基线度量共用；字数按字符（len），不是字节
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROLES = ("ctrl", "lead", "member")


def measure_one(test, lang):
    """起一个 lang 实例，返回三种角色注入规则正文的字符数。主控按 chat_text()；负责人和成员按 task_text（带各自档案）。"""
    import test_accept_flow as A
    # 长 TMPDIR 会把实例路径注入到提示词里，造成假阳性红灯；在 /tmp 可写时强制用 /tmp，结束后恢复。
    use_tmp = os.path.isdir("/tmp") and os.access("/tmp", os.W_OK)
    saved_tempdir = tempfile.tempdir
    had_tmpdir = "TMPDIR" in os.environ
    saved_tmpdir_env = os.environ.get("TMPDIR")
    if use_tmp:
        tempfile.tempdir = "/tmp"
        os.environ["TMPDIR"] = "/tmp"
    try:
        e = A.Inst(test, cfg_patch=(lambda cfg: cfg.update(language="en")) if lang == "en" else None)
        t = e.t
        # 实例默认有 proj 的主负责人；再造一个普通成员
        repo = str(e.repo)
        ctx = {'by': '度量', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}}
        ok, msg = t.members.command(t._me(), 'member', dict(do='add', name='小兵', repo=repo, intro='干活的', objective='把活干好'), ctx)
        assert ok, msg
        out = {"ctrl": len(t.chat_text())}
        for role, who in (("lead", t.members.lead_of(t._me(), 'proj')), ("member", t.members.get(t._me(), "小兵") or {})):
            prof = t.members.profile(t, who) if who else ""
            # 成员的注入 = 系统提示（task_text）+ 开工首轮提示（first_prompt，角色模板、交接栏、收件箱等守则段都拼在里面）
            job = e.task(member=(who or {}).get('name') or '负责人', role='开发', project='proj', thing=t.MAIN_THING)
            out[role] = len(t.task_text("proj", "", prof)) + len(t.first_prompt(job, 'base-commit'))
        e.finish_threads()
        return out
    finally:
        if use_tmp:
            tempfile.tempdir = saved_tempdir
            if had_tmpdir:
                os.environ["TMPDIR"] = saved_tmpdir_env
            else:
                os.environ.pop("TMPDIR", None)


def measure(test):
    """中英各量一遍：{'zh': {'ctrl': n, 'lead': n, 'member': n}, 'en': {...}}"""
    return {lang: measure_one(test, lang) for lang in ("zh", "en")}
