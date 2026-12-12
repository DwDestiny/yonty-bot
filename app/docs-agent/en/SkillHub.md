# SkillHub

> Register and mount project skills

SkillHub keeps the skills a project needs, the real files, in one place in the instance directory, `skillhub/<name>/`. Once mounted on a project, new task worktrees in that project get a `.claude/skills/<name>` symlink, and the task prompt also lists the name, the summary and the absolute path of `SKILL.md`. Every agent adapter sees the same copy; nothing is copied into the repository.

## Commands
- Register: `tasks.py skillhub --do register --name <name> --from <directory>`. The directory must contain `SKILL.md`; the same name with different content is overwritten only with `--replace`.
- View: `tasks.py skillhub --do list`. Member and task sessions can view it too.
- Mount: `tasks.py skillhub --do mount --name <name> --project <project>`; to unmount, replace `mount` with `unmount`.
- Delete: `tasks.py skillhub --do delete --name <name>`. While still mounted on a project it is refused, and the projects are listed.

Registering and write operations can only be done by the coordinator on the owner's direct-message chain. Names use lowercase letters, digits and hyphens, 1 to 40 characters. The source directory must not be inside the instance directory, private directories, credential directories or system directories; the directory may only contain ordinary files and ordinary directories, each file at most 256KB, at most 200 in total.

## What it looks like once mounted
- `.claude/skills/<name>` in the worktree points to the absolute path of `skillhub/<name>` in the instance; the service writes exactly this entry into this worktree's git exclude, so `git status` stays clean.
- If something of the project's own is already at that location (a file, a directory or another link), or `.claude` or `.claude/skills` is itself a symlink, the service leaves it alone; the task runs as usual and the prompt list still includes this skill.
- `unmount` deletes only the symlink that really points to the Hub. Running tasks are not affected; worktrees created afterwards no longer get the link or the prompt.
- In sandboxed tasks the Hub is read-only. When the Hub content no longer matches the registration hash, new tasks do not mount it, `list` shows `intact:false`, and the service reminds the owner; after confirming the change, register again with `register --replace`.
