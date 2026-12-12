#!/usr/bin/env python3
"""把实例 state 录下的渠道事件形状去重导出成 jsonl。

Input:  一个或多个 event-shapes.jsonl；--output 目标 jsonl
Output: 去重后的录制形状；发现像真 ID、邮箱、手机号、URL 的字符串一律拒绝，不报原值
Pos:    scripts/ 下的离线导出工具，不连网；回放 fixtures 进仓库前再过这里的一道扫描
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import replay  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="导出渠道事件形状 / export channel event shapes")
    ap.add_argument("inputs", nargs="+", help="state/event-shapes.jsonl 路径")
    ap.add_argument("--output", "-o", required=True, help="要写出的 jsonl")
    args = ap.parse_args(argv)
    rows, bad = replay.export_rows(args.inputs)
    if bad:
        print("拒绝导出：发现疑似真实值或坏行 / export rejected: possible real values or bad rows", file=sys.stderr)
        for x in bad: print(x, file=sys.stderr)
        return 1
    body = "".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in rows)
    tmp = args.output + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write(body)
    os.replace(tmp, args.output)
    print(f"导出 {len(rows)} 条形状 / exported {len(rows)} shapes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
