# 服务入口：bridge.py 的命令行

> 1.0.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: bridge-cli, cli-args, single-instance, ident-socket -->

## 子功能

- 直接运行 `python3 bridge.py` 不带参数才是起常驻服务；`--help`、`-h` 只往标准输出打印一行用法，退出码 0
- 带错参数不启动服务：不认识的参数、`--cache-check` 后面多给的或不是正整数的参数，都是往标准错误先写一行「不认识的参数：…」、再写一行用法，退出码 2。以前多给的参数被忽略，照样起服务
- 同一实例的服务已经在跑（`state/ident.sock` 能连上）时，再跑一份 `python3 bridge.py` 在动任何东西之前就退出：标准错误一句「这个实例的服务已经在跑（state/ident.sock 能连上），这次没启动，也没有动那个套接字；要重启先停旧服务。」，退出码 1；在跑的那份和它的套接字原样不动。以前第二份会先删掉在跑服务的身份套接字
- `--cache-check [次数]` 照旧是缓存检查（开新会话，不常驻），本条不验它

## 怎么到这里（用户的角度）

- 主人在实例目录的终端手敲 `python3 bridge.py --start`、`python3 bridge.py --cache-check 3 --verbose` 这类：当场看到用法和退出码 2，不会再悄悄多起一份服务抢同一个实例
- 服务由 systemd 起着，主人又在终端跑了一次 `python3 bridge.py`：收到一句「已经在跑」，原服务照常（日志、任务都不受影响）

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例。`cli` 用回执里的 `fake_bin` 和实例目录拼出和实例里起子进程同一套环境（假命令排在 PATH 最前、HOME 在运行目录里），再直接跑实例的 `bridge.py`。在仓库根目录逐字照抄：

```bash
START=$(./.agents/skills/verify-yonty-bot/ctl start --name cli --out _tmp/verify/evidence/cli-0-start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
INST=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['instance'])")
FB=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['fake_bin'])")
HOME1=$(dirname "$(dirname "$INST")")
cli() { env HOME="$HOME1" PATH="$FB:$PATH" TMPDIR="$R/tmp" python3 "$INST/bridge.py" "$@"; }
cli --bogus; echo "exit=$?"                       # 标准错误两行：不认识的参数、用法；exit=2
cli --cache-check 3 --extra; echo "exit=$?"       # 同上，exit=2
cli --cache-check x; echo "exit=$?"               # 同上，exit=2
cli --help; echo "exit=$?"                        # 标准输出一行用法；exit=0
```

再验「同实例已有服务在跑时拒绝再起一份」。ctl 假模式的实例目录很深，`state/ident.sock` 超过 AF_UNIX 的 108 字符上限，套接字开不出来（real 模式因此把实例放在系统临时目录下的短路径）；所以把实例拷到短路径，用实例自己的 `ident_start()`（`main()` 起服务时开的就是它）开一份身份套接字顶替「在跑的服务」，再真的起第二份：

```bash
SHORT=$PWD/_tmp/verify/e/inst
rm -rf "$SHORT"; cp -r "$INST" "$SHORT"
env HOME="$HOME1" PATH="$FB:$PATH" TMPDIR="$R/tmp" python3 - "$SHORT" > _tmp/verify/e/cli-3-standby.out 2>&1 <<'EOF2' &
import importlib.util, sys, time
spec = importlib.util.spec_from_file_location('bridge', sys.argv[1] + '/bridge.py')
m = importlib.util.module_from_spec(spec); sys.modules['bridge'] = m; spec.loader.exec_module(m)
m.ident_start(); print('ident.sock listening', flush=True); time.sleep(600)
EOF2
STANDBY=$!
until grep -q 'ident.sock listening' _tmp/verify/e/cli-3-standby.out 2>/dev/null; do sleep 0.2; done
ls -i "$SHORT/state/ident.sock"                   # 记下 inode
env HOME="$HOME1" PATH="$FB:$PATH" TMPDIR="$R/tmp" python3 "$SHORT/bridge.py"; echo "exit=$?"
env HOME="$HOME1" PATH="$FB:$PATH" TMPDIR="$R/tmp" python3 "$SHORT/bridge.py" 2>&1 | head -1 > _tmp/verify/evidence/cli-5-second.txt
ls -i "$SHORT/state/ident.sock"                   # inode 没变：第二份没动套接字
kill "$STANDBY"; wait "$STANDBY" 2>/dev/null; rm -rf "$SHORT"
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/cli-6-doctor.json
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/cli-9-stop.json
```

看到这些才算好的：

- `cli --bogus`、`--cache-check 3 --extra`、`--cache-check x`：标准错误是「不认识的参数：…」加一行「用法：python3 bridge.py（常驻服务）；python3 bridge.py --cache-check [次数]（缓存检查，默认 3 个会话）」，三次都是 `exit=2`
- `cli --help`：同一行用法在标准输出，`exit=0`
- 第二份不带参数的那次：标准错误只有一句「这个实例的服务已经在跑（state/ident.sock 能连上），这次没启动，也没有动那个套接字；要重启先停旧服务。」，`exit=1`；`cli-5-second.txt` 里就是这一句
- 两次 `ls -i` 的 inode 相同；`kill` 之后短路径下的套接字文件还在（顶替进程被停，没走收尾），所以最后 `rm -rf "$SHORT"`
- `cli-6-doctor.json` 里 `ok: true`，「进程在」还是 `start` 回执里的 pid；`cli-9-stop.json` 里 `pid_exited`、`instance_dir_deleted`、`run_dir_deleted` 都是 `true`

real 模式的实例（`ctl start --agents real`）服务自己开了身份套接字，不用顶替：起好以后直接跑 `env HOME="$HOME1" PATH="$FB:$PATH" python3 "$INST/bridge.py"; echo "exit=$?"` 就是同一条。沙箱里没有真智能体，这条没跑过。

## 容易看错的地方

- 用法和「不认识的参数」走标准错误，`--help` 走标准输出：别把 `exit=2` 时标准输出是空的当成没打印。
- 假模式实例在原路径上验不了「拒绝第二份」：不是功能没生效，是套接字路径太长。在原路径上直接跑不带参数的 `bridge.py` 会真的起第二份服务，别试。
- 判断「拒绝了」看三样：退出码 1、那一句原话、套接字 inode 没变。只看退出码不够——`config.json` 读不到等启动失败也是非零退出，但话不一样。
