#!/bin/sh
# Input: $1 Python 解释器，$2 agents.py 的路径，$3 总时限秒（省略时 45）；标准输入是 Devin 给的 PreToolUse 事件
# Output: 退出码 0 放行、2 拦下。只认监管进程的固定标记和退出码 10/11；其余一律拦下
# Pos: Devin 钩子的最外层。只用绝对路径的 Python 和 sh 内建命令，不从 PATH 找程序
block='{"decision":"block","reason":"护栏没跑成，按拦下处理。"}'
mark='YB-HOOK-RESULT-V1'
case $0 in
  */*) sup=${0%/*}/hook_supervisor.py ;;
  *) sup=./hook_supervisor.py ;;
esac
limit=${3:-45}
out=$("$1" "$sup" devin "$limit" "$1" "$2" 2>/dev/null)
rc=$?
nl='
'
payload=
exact=no
case $out in
  *"$nl"*) ;;
  "$mark") exact=yes ;;
  "$mark "*) payload=${out#"$mark "} ;;
esac
if [ "$rc" -eq 10 ]; then
  if [ "$exact" = yes ] && [ -z "$payload" ]; then
    exit 0
  fi
  case $payload in
    '{"hookSpecificOutput":'*'}') printf '%s\n' "$payload"; exit 0 ;;
  esac
fi
if [ "$rc" -eq 11 ] && [ -n "$payload" ]; then
  case $payload in
    '{"decision":"block"'*'}') printf '%s\n' "$payload"; exit 2 ;;
  esac
fi
printf '%s\n' "$block"
exit 2
