# 申请读文件和分页读

> 1.0.0 · 2026-12-12 · 维护：Yonty Bot contributors
<!-- covers: grants, grep-timeout, grant-revoke, grant-pagination, grant-safe-review -->

## 子功能

- 智能体读被拦的路径时申请读权限，主人在私聊里批；批了不是只给文件尾巴，而是在批准有效期内想读哪段读哪段
- `tasks.py grant --do read`：批准后分页读；不写 `--file` 列清单，`--offset/--limit` 翻页，`--grep` 查命中行，`--since` 按时间过滤，`--view 对话` 把会话记录压成谁何时说了什么
- `--grep` 的正则编译和匹配在带内存上限、10 秒时限的独立子进程里做，超时或同时太多慢匹配会回人话，不卡住服务和其他任务
- 每页有上限，回执写清第几行到第几行、一共多少、下一页照抄的完整命令；长行按字符续读，不能有读不到的地方
- `/approve` 和 `/reject` 仍认 gN 老编号；批了以后主人再 `/reject gN` 是收回授权
- 每次读都重核申请人、会话或任务、realpath、软链接、never 名单和有效期，并写一条不含内容的审计；过期、收回、别的会话、伪造投递都读不到
- 小内容批准时照旧直接附；大内容只附清单和分页读法，不把几十万字塞进一轮提示

## 怎么到这里（用户的角度）

- 主人让主控读一份仓库外文档；主控说需要授权，主人收到申请后批准；主控接着自己一页页读完，不用主人再复制内容

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/grants-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/approve g1' --out _tmp/verify/evidence/grants-1-missing.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/reject g1' --out _tmp/verify/evidence/grants-2-missing.json
```

看到这些才算好的：

- 没有 g1 时两条命令也由服务直接答（`model_calls_added` 是 0），不会把编号交给模型猜
- 完整链需要智能体那一轮真跑 `tasks.py grant`；ctl 的假模型不执行 Bash，所以申请、批准、分页、越权、重启补送用 tests/test_grant.py 的行为测试核
- 服务重启后补送的批准叫醒轮也要能读；做不到时必须当场告诉主人再说一句，不许静默读不到

## 容易看错的地方

- 批准的是一段时间里读这些路径，不是批准服务把全文塞进下一轮。看到只给清单不是截断，下一步应按回执里的分页命令读。
- 目录清单里的“目录/字节”和权限卡片、回执都按实例语言显示；英文实例不应混中文。
- `/reject gN` 在批准前是不批，在批准后是收回；同一个编号过期后要重新申请。
