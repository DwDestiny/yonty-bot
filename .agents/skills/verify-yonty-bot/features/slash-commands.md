# 斜杠命令

> 1.1.0 · 2026-12-06 · 维护：Yonty Bot contributors

## 子功能

- `/help`：首屏按想做的事分七组（派活、看进度、管成员、定时和外部事件、权限、智能体和模型、系统），每组一句话和一个例子，每行不超过 48 个字符；`/help 组名` 展开这一组，`/help all` 看全部
- `/model`：看或换主控、任务的智能体、模型、思考档
- `/status`：要主人处理的、在干的、额度
- `/agents`：各家 Agent 程序的版本
- `/members`：成员名单（飞书里带按钮，假 IM 里看文字）
- `/tasks`：任务列表
- 共同规矩：斜杠命令由服务直接回答，不调模型（不花额度）；多数主人命令只在主人私聊里算数

## 怎么到这里（用户的角度）

- 飞书里打开和 bot 的私聊，输入框敲 `/help` 发出去；其他命令同理
- 同事在群里发 `/help` 也能得到回答（看进度类），但主人专属的命令（/model 换模型、/stop 等）只有主人私聊里能用

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/slash-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/help'   --out _tmp/verify/evidence/help.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/model'  --out _tmp/verify/evidence/model.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/status' --out _tmp/verify/evidence/status-say.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/agents' --out _tmp/verify/evidence/agents.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/members' --out _tmp/verify/evidence/members.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/tasks' --out _tmp/verify/evidence/tasks.json
```

看到这些才算好的：

- 每条命令的回执 `messages` 里都有一条 `回消息`，`model_calls_added` 是 0（服务直接答，没调模型）
- `/help` 的回执里有「派活」「看进度」「管成员」「定时和外部事件」「权限」「智能体和模型」「系统」七个组名，有 `/projects init <仓库路径> [成员名]`、`/tasks`、`/schedules` 这些例子；每行不超过 48 个字符（`python3 -c "import json;print(all(len(l)<=48 for m in json.load(open('_tmp/verify/evidence/help.json'))['messages'] if m.get('text') for l in m['text'].splitlines()))"` 是 True）。`/talk 成员名`、`/back` 在首屏看不到，发 `/help 管成员` 才有
- `/model` 的回执里有「主控：claude」和换法（`/model 主控 opus xhigh`）
- `/status` 的回执里有「服务正常。」；没有待办时写「没有要你处理的事。」
- `/members` 的回执里有主负责人「负责人」；`/tasks` 在没有任务时说没任务

## 容易看错的地方

- 斜杠命令的回应只有一种 `回消息`；同一轮里可能先有飞书表情回应（`飞书表情回应`，OnIt），那是服务在说「收到了」，不算答案。
- 刚启动的实例按第一次上手算：主人的第一句私聊（哪怕是斜杠命令）会先多一条固定欢迎（「已就位」），只此一次，不算命令的答案。要回执干净，先发一句「在吗」把它用掉。
- 同事身份发 `/model` 换模型会被拒（「只有小王能用」）；主人但在群里发主人命令会被要求「请在私聊里发」。这两个不算 bug，是设计。
- `/tasks` 在刚启动的实例里也可能列出主负责人的对话轮——那是成员会话不是派出去的活，看 `chat` 字段区分。
