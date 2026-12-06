#!/bin/sh
# Input: $1 Python 解释器，$2 agents.py 的路径，$3 总时限秒（省略时 45）；标准输入是 agy 给的 PreToolUse 事件
# Output: 标准输出恰好一行 JSON 决定。监管程序没起来、死了、没输出，外壳用 /bin/sh 内建 printf 回“拒绝”
# Pos: agy 钩子的最外层。只用绝对路径的 Python 和 sh 内建命令，不从 PATH 找 timeout/python3/sleep
no='{"decision":"deny","reason":"护栏没跑成，按拦下处理。"}'
case $0 in
  */*) sup=${0%/*}/hook_supervisor.py ;;
  *) sup=./hook_supervisor.py ;;
esac
limit=${3:-45}
out=$("$1" "$sup" agy "$limit" "$1" "$2" 2>/dev/null)
rc=$?
nl='
'
if [ "$rc" -eq 0 ] && [ -n "$out" ]; then
  case $out in
    *"$nl"*) ;;
    '{'*'}') printf '%s\n' "$out"; exit 0 ;;
  esac
fi
printf '%s\n' "$no"
