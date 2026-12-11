# 默认分工 · Default division of labor

> 给新项目建一套可修改的最小班底；主控仍由主人现有 `/model` 设置决定。

## 中文
- 用户会这么说：“按默认分工给我搭个班底。”
- 先问清：用在哪个仓库、成员名字前缀、执行优先用谁、文案优先用谁；默认前缀“主力”，执行 devin，文案 agy，独立验收 claude。
- 动手前先跑 `python3 tasks.py agents --do list` 看本机接了哪几家。没接的那家换成 claude（去掉它的 `--model`），一次换好再建；别建到一半才被拒，留下半个班底。同时记下这个仓库现在的主负责人是谁，反悔时要换回去。
- 推荐：主控照用户现有 `/model`；方案和设计 claude；项目负责人 claude；执行 devin 优先、claude 兜底；文案 agy 优先、claude 兜底。没有对应已接入智能体就直说，不装、不建账号、不登录。
- 先报要建哪几名成员、谁是主负责人；用户说行再办。名字和智能体可按用户回答替换。
```bash-setup-1
python3 tasks.py member --do add --name <负责人> --repo <仓库> --template 执行 --agent claude --model sonnet --effort medium --session 接着 --line 照看项目 --kind 常驻 --goal 照看项目目标和交付 --intro 项目主负责人：定方向、拆活、收证据 --objective 把主人交来的事拆成可验收的小任务，派给合适成员；只交有证据的结果 --to 主人
python3 tasks.py project --do set --project <仓库> --member <负责人>
python3 tasks.py member --do add --name <执行> --repo <仓库> --parent <负责人> --template 执行 --agent devin --model swe-2-1-max --effort medium --session 接着 --line 实现 --kind 常驻 --goal 实现项目任务 --intro 执行成员：写实现和自测 --objective 按任务书实现，跑验证，交证据；不写方案、不合并、不发版 --to 上级
python3 tasks.py member --do add --name <文案> --repo <仓库> --parent <负责人> --template 执行 --agent agy --model gemini-4-neon --effort medium --session 接着 --line 文案 --kind 常驻 --goal 写项目文案 --intro 文案成员：写清楚、准确的话 --objective 按负责人要求写文案，给备选和理由；不对外发送 --to 上级
python3 tasks.py member --do add --name <验收> --repo <仓库> --parent <负责人> --template 评审 --agent claude --model sonnet --effort medium --session 新开 --line 验收 --kind 常驻 --goal 独立验收 --intro 独立验收成员：只按验收标准查 --objective 独立写验收检查，不看负责人的上下文；不改实现 --to 上级
```
- 收掉：先跑下面三条退三个成员。主负责人要换了人才能退：原来有主负责人的，`project --do set` 换回去，再 `member --do retire` 退这个；原来没有的，问主人是留着这个负责人、还是把项目整个撤掉（撤掉用 `project --do withdraw`，先不带 `--confirm` 给主人看清单）。
```bash-cleanup
python3 tasks.py member --do retire --name <验收> --why 主人不要这套分工了
python3 tasks.py member --do retire --name <文案> --why 主人不要这套分工了
python3 tasks.py member --do retire --name <执行> --why 主人不要这套分工了
```
- 绝不做：不合并、不发版、不对外发消息；负责人不自己写实现；不换主控模型；不改实例配置。

## English
- The owner may say: “Set up the default division of labor.”
- Ask first: repository, member-name prefix, preferred implementation agent and copywriting agent. Defaults: prefix 主力, implementation devin, copywriting agy, independent acceptance claude.
- Recommendation: keep the owner's existing `/model` control; claude for solution/design and project lead; devin first for implementation with claude fallback; agy first for copywriting with claude fallback. If an agent is not connected, say so; never install, create accounts or log in.
- Before acting, run `python3 tasks.py agents --do list`; replace any agent that is not connected with claude (drop its `--model`). Note the current project lead so it can be restored.
- Explain the bench and the project lead first. After agreement, run `bash-setup-1`, substituting the chosen names and agents.
- To remove the bench, run the `bash-cleanup` commands, then restore the previous lead with `project --do set` and retire this one; if there was no previous lead, ask the owner whether to keep it or withdraw the project. If the lead still has active work or subordinates, settle or reassign them first.
- Never merge, release, message externally, change the control model, or change instance configuration; the lead does not write implementation code itself.
