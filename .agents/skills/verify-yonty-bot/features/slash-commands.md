# 斜杠命令

> 1.0.0 · 2026-12-06 · 维护：Yonty Bot contributors

## 子功能

- `/help`：全部命令分五组列出（看进度、管任务、权限、聊天、机器人），每行不超过 48 个字符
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

```bash
./ctl doctor --run "$R"                                   # 先体检
./ctl say --run "$R" '/help'   --out .factory/evidence/help.json
./ctl say --run "$R" '/model'  --out .factory/evidence/model.json
./ctl say --run "$R" '/status'
./ctl say --run "$R" '/agents'
./ctl say --run "$R" '/members'
./ctl say --run "$R" '/tasks'
```

看到这些才算好的：

- 每条命令的回执 `messages` 里都有一条 `回消息`，`model_calls_added` 是 0（服务直接答，没调模型）
- `/help` 的回执里有「看进度」「管任务」「权限」「聊天」这些组名，有 `/talk 成员名`、`/back`、`/schedules`；每行不超过 48 个字符（`python3 -c "import json;print(all(len(l)<=48 for m in json.load(open('.factory/evidence/help.json'))['messages'] if m.get('text') for l in m['text'].split(chr(10))))"` 是 True）
- `/model` 的回执里有「主控：claude」和换法（`/model 主控 opus xhigh`）
- `/members` 的回执里有主负责人「负责人」；`/tasks` 在没有任务时说没任务

## 容易看错的地方

- 斜杠命令的回应只有一种 `回消息`；同一轮里可能先有飞书表情回应（`飞书表情回应`，OnIt），那是服务在说「收到了」，不算答案。
- 同事身份发 `/model` 换模型会被拒（「只有小王能用」）；主人但在群里发主人命令会被要求「请在私聊里发」。这两个不算 bug，是设计。
- `/tasks` 在刚启动的实例里也可能列出主负责人的对话轮——那是成员会话不是派出去的活，看 `chat` 字段区分。
