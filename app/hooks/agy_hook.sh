#!/bin/sh
# Input: $1 Python 解释器，$2 agents.py 的路径，$3 总时限秒（省略时 45）；标准输入是 agy 给的 PreToolUse 事件
# Output: 标准输出一行 JSON 决定。wire_check.py 按原始字节核对监管协议、长度、严格 JSON 和 10/11 退出码；它没跑成一律回“拒绝”
# Pos: agy 钩子的最外层。只用绝对路径的 Python 和 sh 内建命令，不从 PATH 找程序
no='{"decision":"deny","reason":"护栏没跑成，按拦下处理。"}'
case $0 in
  */*) dir=${0%/*} ;;
  *) dir=. ;;
esac
limit=${3:-45}
out=$("$1" "$dir/wire_check.py" agy "$1" "$dir/hook_supervisor.py" "$limit" "$2" 2>/dev/null)
rc=$?
if [ "$rc" -eq 0 ] && [ -n "$out" ]; then
  printf '%s\n' "$out"; exit 0
fi
printf '%s\n' "$no"
exit 0
