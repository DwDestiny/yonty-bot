#!/bin/sh
# Input: $1 Python 解释器，$2 agents.py 的路径，$3 总时限秒（省略时 45）；标准输入是 Devin 给的 PreToolUse 事件
# Output: 退出码 0 放行、2 拦下。wire_check.py 按原始字节核对监管协议、长度、严格 JSON 和 10/11 退出码；它没跑成一律拦下
# Pos: Devin 钩子的最外层。只用绝对路径的 Python 和 sh 内建命令，不从 PATH 找程序
block='{"decision":"block","reason":"护栏没跑成，按拦下处理。"}'
case $0 in
  */*) dir=${0%/*} ;;
  *) dir=. ;;
esac
limit=${3:-45}
out=$("$1" "$dir/wire_check.py" devin "$1" "$dir/hook_supervisor.py" "$limit" "$2" 2>/dev/null)
rc=$?
if [ "$rc" -eq 0 ]; then
  if [ -n "$out" ]; then printf '%s\n' "$out"; fi
  exit 0
fi
if [ "$rc" -eq 2 ] && [ -n "$out" ]; then
  printf '%s\n' "$out"; exit 2
fi
printf '%s\n' "$block"
exit 2
