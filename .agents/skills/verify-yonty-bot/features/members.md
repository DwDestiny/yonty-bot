# 成员和线

> 1.0.0 · 2026-12-12 · 维护：Yonty Bot contributors

## 子功能

- `tasks.py member --do add`：建成员，写名字、介绍、行为目标、项目、Agent、模型、权限和上级
- `tasks.py member --do set`：改成员档案和权限；普通成员只能收窄自己的，主控这条链能清空一类权限
- agy 走 ACP 的成员：换工作树不续会话（新开，档案记一笔）；护栏放行在 ACP 下译成 `force_ask`，工具调用都回到 `session/request_permission` 由服务当场判，同一调用号下通知和权限请求的参数不一致（顶替）不自动放行，开工前把会话模式钉回 default；带范围又有 shell 建不成、改范围加上 shell 也当场拒（去掉 Bash 或把 `tasks.agents.agy.transport` 配成 `stream-json` 才行；改完重启服务才生效）
- 范围-工具写 `Bash(git:*)` 这类带限定的 shell：五家都真能只给 git（Claude Code 原生认这条规则；agy、ZCode、Devin、Pi 由实例护栏按命令前缀逐段拦，`ls -la`、`git status && ls -la` 都拦下并说明是哪条限定）；不能执行的家建成员、改范围当场拒（“<家> 不支持只给部分命令；要么给整个 Bash，要么不给”），已存档案派活当没给 shell、回报里说一句
- 范围-工具的安全边界：非 shell 的工具限定（`Read(路径)` 这类）执行不了，建成员、改范围当场拒并说明只支持 shell 限定，不静默放宽；带限定的 shell 下 git 借 `-c` 危险键、`--exec-path`、`--config-env` 执行任意命令的写法一律拦，`PATH=` 前缀、`env` 包装、带路径的 git 叫法都不认得成 git；heredoc 正文按 `wfpath.cut_heredocs` 剥掉再判，`EOF` 之后的命令逐条照判，剥不动整条不放；home 下凭据（`.ssh`、`.aws`、`.netrc`、`.git-credentials` 等，唯一清单 `wfpath.CREDENTIAL_HOME_NAMES`）所有护栏同一份判法，不带范围的任务也读不到
- 权限工具名写进档案前规范化：大小写不敏感，各家的 shell 别名（`bash`、`shell`、`run_command`）都归一成 `Bash`，写 `read write bash` 落盘是 `Read Write Bash`；带空格的 `Bash(git:*)` 限定算一个工具名，认不出的整条拒。升级前档案里的旧写法读取时从严：读档案、派活定范围都按原样严格翻译（只许等价或更窄，大小写和别名不归一，拿不准就不给），改范围不涉及工具时不顺手把旧写法改写落盘
- `tasks.py member --do retire`：让成员退场；手头有活的先降成普通成员，活完自动退
- `tasks.py member --do list`：列成员
- `tasks.py member --do show`：看一个成员的档案、权限、线和触发器
- `tasks.py member --do templates`：看建成员可用的角色模板
- `tasks.py line --do open`：开一条线，交给一个成员从头负责
- `tasks.py line --do close`：收线，负责的成员跟着退场（主负责人不退）
- `tasks.py line --do assign`：把线交给另一个成员
- `tasks.py line --do list`：列线
- `/members` 和 `/member` rename 是主人看名单、改名字的斜杠入口；成员名、线和任务归属要在改名后跟着走
- `/member alias 成员名 别名` 和 `/member unalias 成员名 别名`：主人给在岗成员加、删别名；叫名字或别名都认到它，别名跟在岗成员名字、别的别名、项目名撞了当场说清；私聊里以名字或别名开头的话按直达送它（见 [talk.md](talk.md)），主控每轮的花名册里带别名

## 怎么到这里（用户的角度）

- 主人说「加一个人专门看邮件」「这条线交给小张」「这个人不用了」；主控或项目主负责人照权限建、改、退成员和线
- 主人发 `/members` 看名单，发 `/talk 成员名` 直接找成员

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/members-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/members' --out _tmp/verify/evidence/members-1-list.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/talk 负责人' --out _tmp/verify/evidence/members-2-talk.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/back' --out _tmp/verify/evidence/members-3-back.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/member alias 负责人 小马' --out _tmp/verify/evidence/members-4-alias.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/members' --out _tmp/verify/evidence/members-5-alias-listed.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/member unalias 负责人 小马' --out _tmp/verify/evidence/members-6-unalias.json
```

看到这些才算好的：

- `/members` 是服务直接答，初始实例有主负责人「负责人」；`/talk` / `/back` 的来回见 [talk.md](talk.md)
- `/member alias` / `/member unalias` 也是服务直接答（`model_calls_added` 是 0）：加完别名 `/members` 里列得出，删掉后不再列；撞名、成员不在岗的当场说清，完整行为在 tests/test_members.py 的别名用例
- 建、改、退成员和开线由智能体在那一轮真跑 `tasks.py member`、`tasks.py line`；ctl 的假模型不执行 Bash，完整链用 tests/test_members.py、tests/test_team.py 核
- 权限收回要看下一次定时或触发器运行不再带这项，不只看回执



### 用户可改的配置键

以下键在 `config.json` 里用户可改，属本文件功能的调参；改它们影响上面链路的期待（超时、重试、上限）。说明照 [docs/config.md](../../../../docs/config.md)：

- `identity`：lark-cli 身份策略
- `owner_name`：主人的名字
- `owner_union_id`：主人的跨应用身份，多机器人时用来换各应用下的 open_id；没写就用主应用按 `owner_open_id` 查一次并缓存
- `owner_user_id`：主人的跨应用身份，多机器人时用来换各应用下的 open_id；没写就用主应用按 `owner_open_id` 查一次并缓存
- `tasks.members.max_depth`：团队最多几层，项目主负责人是第 1 层
- `tasks.members.max_subs`：一个成员名下在岗的下级最多几个（临时成员建的时候算，退场后不占）
- `tasks.members.max_total`：整个实例在岗的成员最多几个
- `style`：`veteran` / `tsundere` / `warm` / `minimal`，对应 `assets/templates/rules/style-*.md`

## 容易看错的地方

- 成员名是给人叫的，档案键不随改名变；改名后老名字不该再出现在 `/team` 和已批权限里。
- 临时成员是服务为小活补的干活壳，不等同于正式成员；收线、退场时不要把它当成主负责人。
