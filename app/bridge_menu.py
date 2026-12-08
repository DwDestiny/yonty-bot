#!/usr/bin/env python3
"""bridge 的菜单和快捷对话公开入口：实现已经收进渠道层，这里只保留一行转发。

Input:  菜单事件、卡片按钮事件和 bridge 上的 channels 登记表
Output: menu_handle、members_card 等旧公开名字；签名和返回值不变
Pos:    拆出去的 bridge 模块，经 br. 现取 bridge 的全局名字；按 __all__ 绑回 bridge。菜单进程的收事件在 bridge_perms.event_loop
"""

__all__ = ["menu_handle", "menu_send", "members_card", "projects_card", "todo_card", "tasks_card", "talk_card", "talk_click", "menu_tasks"]


def menu_handle(ev):
    return br.channels.card_ui().menu_handle(ev)


def menu_send(who, card, text):
    return br.channels.card_ui().menu_send(who, card, text)


def members_card():
    return br.channels.card_ui().members_card()


def projects_card():
    return br.channels.card_ui().projects_card()


def todo_card():
    return br.channels.card_ui().todo_card()


def tasks_card(who):
    return br.channels.card_ui().tasks_card(who)


def talk_card(name, until=None, title=""):
    return br.channels.card_ui().talk_card(name, until, title)


def talk_click(v, chat, ev):
    return br.channels.card_ui().talk_click(v, chat, ev)


def menu_tasks(who):
    return br.channels.card_ui().menu_tasks(who)
