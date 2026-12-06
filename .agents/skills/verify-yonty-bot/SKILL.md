---
name: verify-yonty-bot
description: Yonty Bot（飞书 IM 机器人）的验证 skill：起一个一次性临时实例（假 Claude、假 IM，不连任何真服务），像用户一样在 IM 里发文字或斜杠命令，看 bot 回了什么，留下证据。改 app/ 下任何代码后用它自证主链路；功能地图在 features/ 下。
---

> 1.0.0 · 2026-12-06 · 维护：Yonty Bot contributors

# verify-yonty-bot

Yonty Bot 是住在飞书里的 IM 机器人：用户在飞书私聊或群里发文字和斜杠命令，bot 回消息。验证它不需要真飞书——仓库 tests/ 的夹具能在临时目录搭一个实例，Claude、systemd、lark-cli、wecom-cli 全是假的，bot 发出去的消息全部拦下。本 skill 的 `ctl` 把这套夹具包成一个随手能用的命令行。

企业微信是第二种界面，走的代码大部分相同；本工具只模拟飞书（主要界面），企微通道在实例配置里关着。

## 启动

在仓库根目录跑（`--out` 按你 shell 的当前目录算，下面都按仓库根写）：

```bash
./.agents/skills/verify-yonty-bot/ctl start --out .factory/evidence/start.json
```

下面把所有 `./.agents/skills/verify-yonty-bot/ctl` 简写成 `./ctl`；在 skill 目录里跑时 `./ctl` 就是它自己，路径写法一样。

输出 JSON 里有 `run`（这次运行的目录，后面每条命令都要带）和 `instance`（实例目录）。实例在 `_tmp/verify/` 下的临时目录里，从空的数据目录 scaffold 生成，带一个测试项目 `proj`（真 git 仓库，本机 bare 远端）和它的主负责人成员「负责人」。

**能用了的判断**（不是进程起来就算）：`./ctl doctor --run 运行目录` 全部 `ok: true`。

**怎么关**：`./ctl stop --run 运行目录`。不连任何真服务，不用 systemctl、不用杀进程名。

## 体检

```bash
./ctl doctor --run 运行目录
```

只读。回答「这一份值不值得操作」：进程在不在、端口应不应答、实例目录在不在、假命令有没有排在 PATH 最前（不在就会去调真 claude）、wecom/ambient 是否关闭（不连真服务）、版本号。任何一项 `ok: false` 就不要操作它，重新 `start` 一个。实例跑飞、回包奇怪时也先跑它。

## 操作

所有命令的输出都是 JSON，都能加 `--out 文件路径` 原样存成证据。`--run` 用 start 输出的运行目录。

```bash
# 以主人身份在私聊发话（斜杠命令原样写）。回包的 messages 是 bot 这次发回的全部消息，
# model_calls_added 是这一轮主控模型被调了几次（斜杠命令是 0，服务直接答）
./ctl say --run R '/help'
./ctl say --run R '帮我写一页文档'
./ctl say --run R --as mate '你好'                        # 同事身份
./ctl say --run R --chat oc_g --chat-type group '大家好'  # 群里

./ctl out --run R          # bot 从启动到现在发回的全部消息（--since N 只看第 N 条之后）
./ctl state --run R        # 任务、定时任务、权限请求、对话中、消息总数（副作用在这核）
./ctl tasks --run R        # 全部任务和收件箱
./ctl tick --run R         # 推一拍后台节拍：任务收尾、投递、定时任务、权限超时，和真实服务每拍一样
./ctl run-task --run R --task proj#2    # 真的跑一个任务（假成员会干活并交回）
```

模型是假的，要它说什么得先排好（这是操作的一部分，不是内部接口——真服务里这些话是模型想的）：

```bash
./ctl script --run R --text '[转交] proj 做'     # 主控下一轮要回的话；{repo} 会换成临时仓库路径
./ctl lead --run R --file 回复.txt               # 项目主负责人下一轮交的话（[派活] 块写这里）
```

抓手是稳定的：斜杠命令按字面发，成员按名字（如 `/talk 负责人`），任务按短名（`proj#2`），权限请求按编号（`/allow p1`）。没有坐标、没有序号位置。

## 证据

留什么：`--out` 存每一次 say 的回执 JSON（动作）和 `out`/`state` 的全量（结果）。放 `.factory/evidence/` 下，按功能起名，如 `help-reply.json`。

标准：

- 走真实用户路径：`say` 就是用户在 IM 发话，`tick`/`run-task` 是后台节拍和任务进程本来就会发生的事。不用 ctl 里没有的内部函数。
- 既留动作也留结果：say 的回执（动作）之外，用 `out` 或 `state` 核对副作用（任务状态、收件箱、投递出去的消息）。
- 看得见的和副作用都核：bot 回了什么话要看，`state` 里任务状态、权限请求状态也要看。
- 假的只有生产里本来就隔开的外部系统：飞书/企微（lark-cli、wecom-cli）、模型 CLI、systemd。git、任务状态机、投递、权限全是真代码。

## 收尾

```bash
./ctl stop --run 运行目录
```

只关自己 start 出来的这一个实例（按运行目录里的 pid，绝不按进程名杀）。实例临时目录由夹具清理。收尾不删证据：`.factory/evidence/` 下的文件还在原处，用 `ls` 确认。每次失败后也要收尾。

## 小工具

`ctl` 在本目录下，可执行。`./ctl --help` 和 `./ctl 子命令 --help` 写全了参数。报错里带下一步该做什么（hint 字段）。常用序列：

```bash
R=$(./ctl start | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
./ctl doctor --run "$R"
./ctl say --run "$R" '/help' --out .factory/evidence/help.json
./ctl stop --run "$R"
```

注意：`--out` 的路径按你当前的 shell 目录算，不写死在运行目录里；上面的写法假设 cwd 是仓库根。同时跑多份可以：每份端口、数据目录都分开（端口随机分配），但各用各的运行目录，不要两个成员操作同一份。

功能地图在 [features/README.md](features/README.md)，全面回归时从上到下走。
