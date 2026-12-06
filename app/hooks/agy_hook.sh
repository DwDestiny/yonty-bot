#!/bin/sh
# Input: $1 Python 解释器，$2 agents.py 的路径；标准输入是 agy 给的 PreToolUse 事件
# Output: 标准输出一行 JSON 决定。护栏没起来、中途死掉、超时、没输出，都明确输出“拒绝”
# Pos: agy 钩子的最外层。agy 1.5.25 起钩子出错按放行处理，所以出错时不能靠 agy 拦，要自己把“拒绝”说出来
no='{"decision":"deny","reason":"护栏没跑成，按拦下处理。"}'
if command -v timeout >/dev/null 2>&1; then out=$(timeout 50 "$1" "$2" agy-hook); rc=$?
else out=$("$1" "$2" agy-hook); rc=$?; fi
case "$out" in
  '{'*'"decision"'*'}') [ "$rc" -eq 0 ] && { printf '%s\n' "$out"; exit 0; } ;;
  '{}') [ "$rc" -eq 0 ] && { printf '{}\n'; exit 0; } ;;
esac
printf '%s\n' "$no"
