# SkillHub

> 项目的 skill 登记一份，挂载后任务工作树用软链接读同一份

SkillHub 把项目要用的 skill 真身集中放在实例目录 `skillhub/<名字>/`。挂载到项目以后，这个项目新建的任务工作树里会有 `.claude/skills/<名字>` 软链接，任务提示里也会列出名字、摘要和 `SKILL.md` 的绝对路径。所有智能体适配器看到的是同一份，不拷贝进仓库。

## 命令

- 登记：`tasks.py skillhub --do register --name <名字> --from <目录>`。目录里要有 `SKILL.md`；同名不同内容加 `--replace` 才覆盖。
- 看：`tasks.py skillhub --do list`。成员和任务会话也能看。
- 挂载：`tasks.py skillhub --do mount --name <名字> --project <项目短名>`；卸载把 `mount` 换成 `unmount`。
- 删除：`tasks.py skillhub --do delete --name <名字>`。还挂在项目上时会拒绝并列出项目。

登记和写操作只在主人私聊这条链上的主控能办。名字用小写字母、数字、短横线，1 到 40 字。来源目录不能在实例目录、私密目录、凭据目录或系统目录里；目录里只放普通文件和普通目录，单个文件不超过 256KB，总数不超过 200 个。

## 挂载后的样子

- 工作树里的 `.claude/skills/<名字>` 指向实例 `skillhub/<名字>` 的绝对路径；服务把这一条精确写进这个工作树的 git exclude，`git status` 保持干净。
- 如果这个位置已经有个项目自己的文件、目录或别的链接，或者 `.claude`、`.claude/skills` 本身是软链接，服务不动它；任务照常跑，提示清单仍列出这个 skill。
- `unmount` 只删确实指向 Hub 的那个软链接。已经在跑的任务不受影响；之后新建的工作树不再有链接和提示。
- 带沙箱的任务里 Hub 只读。Hub 内容跟登记哈希对不上时，新任务不挂它，`list` 显示 `intact:false`，服务提醒主人；确认改动后用 `register --replace` 重新登记。
