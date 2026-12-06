#!/bin/sh
# Input: $1 Python 解释器，$2 agents.py 的路径，$3 总时限秒（省略时 45）；标准输入是 agy 给的 PreToolUse 事件
# Output: 标准输出恰好一行 JSON 决定。只认监管进程的固定标记和退出码 10/11；其余一律回“拒绝”
# Pos: agy 钩子的最外层。只用绝对路径的 Python 和 sh 内建命令，不从 PATH 找 timeout/python3/sleep
no='{"decision":"deny","reason":"护栏没跑成，按拦下处理。"}'
mark='YB-HOOK-RESULT-V1'
case $0 in
  */*) sup=${0%/*}/hook_supervisor.py ;;
  *) sup=./hook_supervisor.py ;;
esac
limit=${3:-45}
out=$("$1" "$sup" agy "$limit" "$1" "$2" 2>/dev/null)
rc=$?
nl='
'
payload=
case $out in
  *"$nl"*) ;;
  "$mark "*) payload=${out#"$mark "} ;;
esac
if [ -n "$payload" ] && { [ "$rc" -eq 10 ] || [ "$rc" -eq 11 ]; }; then
  case $payload in
    '{"decision":"allow"'*'}'|'{"decision":"deny"'*'}') printf '%s\n' "$payload"; exit 0 ;;
  esac
fi
printf '%s\n' "$no"
