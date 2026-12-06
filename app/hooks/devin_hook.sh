#!/bin/sh
# Input: $1 Python 解释器，$2 agents.py 的路径，$3 总时限秒（省略时 45）；标准输入是 Devin 给的 PreToolUse 事件
# Output: 退出码 0 放行、2 拦下。监管程序没起来、死了、输出不对，外壳用 /bin/sh 内建 printf 和 exit 回“拦下”
# Pos: Devin 钩子的最外层。只用绝对路径的 Python 和 sh 内建命令，不从 PATH 找程序
block='{"decision":"block","reason":"护栏没跑成，按拦下处理。"}'
case $0 in
  */*) sup=${0%/*}/hook_supervisor.py ;;
  *) sup=./hook_supervisor.py ;;
esac
limit=${3:-45}
out=$("$1" "$sup" devin "$limit" "$1" "$2" 2>/dev/null)
rc=$?
nl='
'
if [ "$rc" -eq 0 ] && [ -z "$out" ]; then
  exit 0
fi
if { [ "$rc" -eq 0 ] || [ "$rc" -eq 2 ]; } && [ -n "$out" ]; then
  case $out in
    *"$nl"*) ;;
    '{'*'}') printf '%s\n' "$out"; exit "$rc" ;;
  esac
fi
printf '%s\n' "$block"
exit 2
