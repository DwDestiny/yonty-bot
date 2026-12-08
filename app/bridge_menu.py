#!/usr/bin/env python3
"""bridge 的飞书菜单和快捷对话（5.0 S5）：机器人自定义菜单的点击（application.bot.menu_v6）按 event_key 回卡片；成员卡片的“对话”按钮设“对话中”。

Input:  菜单事件（operator_id、event_key、event_id，没有 chat_id）；卡片按钮 {"talk": 成员名} / {"back": 1}（card.action.trigger，有 chat_id）
Output: members/projects/todo/tasks/more 五张卡片（排按钮走 br.btn_rows）、“对话中”确认卡片；卡片发不了时退成同样内容的文字
Pos:    拆出去的 bridge 模块，经 br. 现取 bridge 的全局名字；按 __all__ 绑回 bridge。菜单进程的收事件在 bridge_perms.event_loop，就绪标记 br.MENU_READY
"""
import json
import time

__all__ = ["menu_handle", "menu_send", "members_card", "projects_card", "todo_card", "tasks_card", "talk_card", "talk_click", "menu_tasks"]

MENU_KEYS = ("members", "projects", "todo", "tasks", "more")
ROSTER_MAX = 40       # 一张卡片最多放几个成员（项目）；超出改发文字
ROSTER_FULL = 12      # 不超过这么多个时每人写全（介绍、管什么）；再多就每人一行，只留名字、头衔和现在在干什么（一个项目一个主负责人，十来个项目就过 12 了）
CARD_BYTES = 25000    # 飞书卡片整体约 30KB 上限：拼出来超过这个数也改发文字
TEXT_MAX = 2800       # 卡片里放文字的上限（飞书卡片整体有体积上限）


def _card(title, els, template="blue"):
    return {"schema": "2.0", "config": {"update_multi": True},
            "header": {"title": {"tag": "plain_text", "content": title}, "template": template}, "body": {"elements": els}}


def _fits(card):
    return card if len(json.dumps(card, ensure_ascii=False).encode()) <= CARD_BYTES else None


def _md(text, small=False):
    return dict({"tag": "markdown", "content": text}, **({"text_size": "notation"} if small else {}))


def _clip(text, n=TEXT_MAX):
    return text if len(text) <= n else text[:n] + "\n……（太长了，用文字命令看全部）"


def members_card():
    """成员卡片：按项目分组，每人名字、头衔、介绍、管什么、现在在干什么，一个“对话”按钮。人多（超过 ROSTER_FULL）时每人一行。名字还是占位名的多一行改名提示（只在名单里）。
    没有成员、超过 ROSTER_MAX 个或卡片太大返回 None（改发文字）。"""
    fs = br.members_facts()
    if not fs or len(fs) > ROSTER_MAX: return None
    els, proj, full = [], None, len(fs) <= ROSTER_FULL
    for f in fs:
        if f["project"] != proj: proj = f["project"]; els.append(_md(f"**项目 {proj or '（没挂项目）'}**"))
        head = f"**{f['name']}**" + (f"「{f['title']}」" if f["title"] else "")
        hint = (f["hint_card"] or "") if full and f.get("hint_card") else ("\n" + f["hint_card"].strip() if f.get("hint_card") else "")   # 占位名的改名提示：跟在这个成员的这一块里
        els.append(_md(head + (f"\n{f['intro']}\n{f['scope']}\n现在：{f['now']}" if full else f" · {f['now']}") + (("\n" if full else " · ") + "目标待补" if f["goal_todo"] else "") + hint))
        els += br.btn_rows([br.card_btn("对话", {"talk": f["name"]}, "primary")])
    els.append(_md(br.tasks.tr("menu.members_footer") + ("" if full else br.tasks.tr("menu.members_full")), True))
    return _fits(_card(f"成员（{len(fs)}）", els))


def projects_card():
    """项目卡片：每个项目的主负责人、成员数、在跑几个；有主负责人的带“找负责人”按钮。没有项目或超过 12 个返回 None。"""
    ps = br.projects_facts()
    if not ps or len(ps) > ROSTER_MAX: return None
    els = []
    for p in ps:
        els.append(_md(f"**{p['name']}**\n" + (f"主负责人：{p['lead_name']}" if p["lead_name"] else "还没有主负责人") + f"；成员 {p['member_count']} 个；在跑 {p['running']} 个"))
        if p["lead_name"]: els += br.btn_rows([br.card_btn("找负责人", {"talk": p["lead_name"]})])
    return _fits(_card(f"项目（{len(ps)}）", els))


def todo_card():
    """等我处理的事（和 /status 里“要你处理”同一份数据），带 /perms、/tasks 两个跳转按钮。"""
    need = br.need_list()
    return _card(f"待办（{len(need)}）" if need else "待办", [_md(_clip(br.need_text(need)))] + br.btn_rows([br.card_btn("权限请求", {"cmd": "/perms"}), br.card_btn("任务", {"cmd": "/tasks"})]),
                 "orange" if need else "green")


def menu_tasks(who):
    """这个人能看的任务：主人看全部；别人只看自己派的（菜单事件没有聊天 ID，认不了“同一个聊天”）。"""
    ev = {"channel": "feishu", "chat_id": "", "sender_id": who}
    return [t for t in br.tasks.all_tasks() if br.is_owner(ev) or ((t.get("requester") or {}).get("channel") == "feishu" and (t.get("requester") or {}).get("id") == who)]


def tasks_card(who):
    owner = who == br.OWNER_OPEN_ID
    btns = ([br.card_btn("待办", {"cmd": "/todo"}), br.card_btn("定时任务", {"cmd": "/schedules"})] if owner else []) + [br.card_btn("全部命令", {"cmd": "/help"})]
    return _card("任务", [_md(_clip(br.tasks_text(br.menu_tasks(who))))] + br.btn_rows(btns))


def talk_card(name, until=None, title=""):
    """点了“对话”以后的确认卡片：对话对象、几点前不说话就过期、“回到主控”按钮。"""
    t = f"{name}" + (f"（{title}）" if title else "")
    tail = br.tasks.tr("menu.talk_until", until=br.tasks.present.fmt_time(until, br.tasks.LANG, cfg=br.tasks.CFG)) if until else ""
    return _card("对话中", [_md(br.tasks.tr("menu.talk_card", name=t, until=tail))]
                 + br.btn_rows([br.card_btn("回到主控", {"back": 1}, "primary")]), "green")


def talk_done_card(line):
    return _card("对话中", [_md(line)], "grey")


def _say_chat(chat, text):
    return br._lark_post(["im", "+messages-send", "--as", "bot", "--chat-id", chat, "--markdown", "-"], text)


def menu_send(who, card, text):
    """发给点菜单的人：卡片的按钮要回调进程在才有用（cards_on），不在就发同内容的文字。菜单事件没有聊天 ID，按 open_id 发。"""
    if card and br.cards_on() and br.card_send(card, open_id=who): return True
    return bool(br._lark_post(["im", "+messages-send", "--as", "bot", "--user-id", who, "--markdown", "-"], br.no_at_all(text)))


def menu_handle(ev):
    """一次菜单点击（application.bot.menu_v6）。主人按 event_key 回五张卡片；别人只回他自己能看的任务（和“更多”里他能用的两个按钮）。
    同一个 event_id 只办一次；不认识的 event_key 记日志不回。"""
    key, who, eid = ev.get("event_key") or "", ev.get("operator_id") or ev.get("operator_open_id") or "", ev.get("event_id") or ""
    if not key or not who: return
    if eid:
        if eid in br.MENU_SEEN: return
        br.MENU_SEEN.append(eid); del br.MENU_SEEN[:-200]
    if key not in MENU_KEYS: br.log.warning("menu key ignored: %r", key); return
    owner = who == br.OWNER_OPEN_ID
    if key == "more": return br.menu_send(who, br.more_card(owner), br.help_text({"channel": "feishu", "chat_type": "p2p", "sender_id": who}, owner))
    if not owner or key == "tasks":
        return br.menu_send(who, br.tasks_card(who), br.tasks_text(br.menu_tasks(who)))
    if key == "members": return br.menu_send(who, br.members_card(), br.members_text())
    if key == "projects": return br.menu_send(who, br.projects_card(), br.projects_text())
    return br.menu_send(who, br.todo_card(), br.need_text(br.need_list()))


def talk_click(v, chat, ev):
    """卡片按钮：{"talk": 成员名} 设“对话中”并回确认卡片；{"back": 1} 回主控。调用方已核过是主人在私聊里点的。
    键和主人在这个私聊里发消息的会话键一样（session_key），route() 才读得到。按钮值是名单上显示的名字，经名字入口（talk_set → resolve）找到人。"""
    key = br.session_key({"channel": "feishu", "chat_type": "p2p", "chat_id": chat})
    if v.get("back"):
        was = br.talk_get(key); br.talk_clear(key)
        line = br.tasks.tr("talk.back", name=br.tasks.members.name_of(br.tasks._me(), was)) if was else br.tasks.tr("talk.back_none")
        if ev.get("message_id") and br.cards_on() and br.card_update(ev["message_id"], talk_done_card(line)): return   # 确认卡片改成“已回到主控”，按钮去掉
        _say_chat(chat, line)
        return
    name = str(v.get("talk") or "")
    err = br.talk_set(key, name)
    if err: _say_chat(chat, f"没设成：{err}。"); return
    who = br.talk_get(key)   # 记下来的是键
    br.tasks.decide("对话中", member=who, why="卡片按钮")
    m = br.tasks.members.get(br.tasks._me(), who) or {}
    if br.cards_on() and br.card_send(br.talk_card(name, br.talk_until(key), m.get("title") or ""), chat_id=chat): return
    _say_chat(chat, br.tasks.tr("talk.enter", name=name))
