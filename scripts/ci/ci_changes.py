#!/usr/bin/env python3
"""CI 开头判断：改了什么、是不是纯文档、main 的树是不是已经通过全量。

Input: GitHub Actions 的环境变量和事件字段；当前检出的 git 仓库；GitHub API（只读）。
Output: `run_full`、`pages`、`docs_only`、`duplicate` 四个 GitHub output；`GITHUB_STEP_SUMMARY` 里的说明。
Pos: .github/workflows/ci.yml 的 changes 作业用它。查不到差异或查不到历史通过记录时，一律按跑全量处理。
"""
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request

ZERO_SHA = "0" * 40
HEX40 = set("0123456789abcdef")


def valid_sha(s):
    return isinstance(s, str) and len(s) == 40 and s != ZERO_SHA and set(s.lower()) <= HEX40


def is_doc_path(path):
    """只认人读的文档：docs/、仓库根的 Markdown、议题和合并请求模板。拿不准不算。"""
    upper = path.upper()
    if path.startswith("docs/"):
        return True
    if "/" not in path and path.endswith(".md"):
        return True
    if upper in (".GITHUB/ISSUE_TEMPLATE.MD", ".GITHUB/ISSUE_TEMPLATE") or upper.startswith(".GITHUB/ISSUE_TEMPLATE/"):
        return True
    if upper in (".GITHUB/PULL_REQUEST_TEMPLATE.MD", ".GITHUB/PULL_REQUEST_TEMPLATE") or upper.startswith(".GITHUB/PULL_REQUEST_TEMPLATE/"):
        return True
    return False


def docs_only(paths):
    """有一组改动文件时才判断。空列表可能是比不出差异，也可能本来就没有改动；都不算纯文档。"""
    paths = list(paths)
    return bool(paths) and all(is_doc_path(p) for p in paths)


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], capture_output=True)


def git_text(cwd, *args):
    r = git(cwd, *args)
    return r.returncode, r.stdout.decode("utf-8", "surrogateescape").strip()


def merge_base(cwd, head="HEAD", upstream="origin/main"):
    rc, out = git_text(cwd, "merge-base", upstream, head)
    return out if rc == 0 and valid_sha(out) else ""


def select_base(cwd, event_name, ref, before="", pr_base=""):
    """三种触发的对比基准。ci 分支和手动触发按整个分支相对 main 的改动算，不按最后一次推送算。"""
    if event_name == "pull_request":
        return pr_base if valid_sha(pr_base) else ""
    if event_name == "push" and ref == "refs/heads/main":
        return before if valid_sha(before) else ""
    return merge_base(cwd)


def changed_files(cwd, base, head="HEAD"):
    r = git(cwd, "diff", "--name-only", "-z", base, head)
    if r.returncode:
        return None
    return [x.decode("utf-8", "surrogateescape") for x in r.stdout.split(b"\0") if x]


def full_ci_passed(jobs):
    """这次运行是否真的跑过全量。新运行的分片作业叫 tests-1、tests-2……，有一片不是 success 都不算；老运行认 tests/sandbox/hosted。"""
    shards = [j for j in jobs if isinstance(j.get("name"), str) and j["name"].startswith("tests-") and j["name"][6:].isdigit()]
    if shards:
        return all(j.get("conclusion") == "success" for j in shards)
    by_name = {j.get("name"): j.get("conclusion") for j in jobs}
    need = ["tests", "sandbox"] + (["hosted"] if "hosted" in by_name else [])
    return all(by_name.get(n) == "success" for n in need)


def api_fetch(url, token):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + token,
        "User-Agent": "yonty-bot-ci",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def repo_api(repo):
    owner, name = repo.split("/", 1)
    return "https://api.github.com/repos/" + urllib.parse.quote(owner, safe="") + "/" + urllib.parse.quote(name, safe="")


def tree_already_passed(tree, repo, token, fetch=None, limit=30):
    """最近的 successful 运行里，有没有同 tree 且全量作业都真跑过。任何查询缺口都不给肯定答案。"""
    if not valid_sha(tree):
        return False, "当前 tree 哈希算不出来"
    if not token:
        return False, "没有可用的 GITHUB_TOKEN"
    if "/" not in (repo or ""):
        return False, "仓库名不完整"
    fetch = fetch or (lambda url: api_fetch(url, token))
    api = repo_api(repo)
    errors = []
    try:
        runs = fetch(f"{api}/actions/workflows/ci.yml/runs?status=success&per_page={limit}").get("workflow_runs", [])
    except Exception as e:
        return False, "查询历史运行失败：" + e.__class__.__name__
    for run in runs:
        rid, sha = run.get("id"), run.get("head_sha")
        if not rid or not valid_sha(sha or ""):
            continue
        rtree = run.get("head_commit", {}).get("tree_id", "")
        if not valid_sha(rtree):
            try:
                commit = fetch(f"{api}/commits/{sha}")
                rtree = commit.get("commit", {}).get("tree", {}).get("sha", "")
            except Exception as e:
                errors.append(str(rid) + " 的提交：" + e.__class__.__name__)
                continue
        if rtree != tree:
            continue
        try:
            jobs = fetch(f"{api}/actions/runs/{rid}/jobs?per_page=100").get("jobs", [])
        except Exception as e:
            errors.append(str(rid) + " 的作业：" + e.__class__.__name__)
            continue
        if full_ci_passed(jobs):
            where = run.get("html_url") or ("运行 " + str(rid))
            return True, f"同一份代码已在 {where} 里通过"
    note = "没有找到同 tree 的全量通过记录"
    if errors:
        note += "；部分历史查询失败，按没找到处理"
    return False, note


def scan_dir(cwd, env):
    event, ref = env.get("GITHUB_EVENT_NAME", ""), env.get("GITHUB_REF", "")
    force = env.get("INPUT_FULL", "").lower() in ("1", "true", "yes")
    rc, tree = git_text(cwd, "rev-parse", "HEAD^{tree}")
    tree = tree if rc == 0 else ""
    base = select_base(cwd, event, ref, env.get("EVENT_BEFORE", ""), env.get("PR_BASE", ""))
    files = changed_files(cwd, base) if base else None
    certain = files is not None
    files = files or []
    doc = docs_only(files) if certain else False
    pages = "1" if not certain or any(p.startswith("docs/assets/") for p in files) else "0"

    duplicate, duplicate_note = False, "不是 main 推送，不查重复"
    if force:
        duplicate_note = "手动要求跑全量，不查重复"
    elif doc:
        duplicate_note = "纯文档改动，不再查重复"
    elif event == "push" and ref == "refs/heads/main":
        duplicate, duplicate_note = tree_already_passed(tree, env.get("GITHUB_REPOSITORY", ""), env.get("CI_TOKEN", ""))

    skip = doc or duplicate
    run_full = force or not skip
    return {
        "run_full": "1" if run_full else "0",
        "pages": pages,
        "docs_only": "1" if doc else "0",
        "duplicate": "1" if duplicate else "0",
        "_event": event, "_ref": ref, "_base": base, "_tree": tree, "_files": files, "_certain": certain,
        "_force": force, "_duplicate_note": duplicate_note,
    }


def write_output(result, path):
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        for k in ("run_full", "pages", "docs_only", "duplicate"):
            f.write(f"{k}={result[k]}\n")


def write_summary(result, path):
    if not path:
        return
    files = result["_files"]
    if not result["_certain"]:
        changed = "比不出差异，按不是纯文档处理"
    elif files:
        changed = f"{len(files)} 个文件：" + "、".join(files[:30]) + ("……" if len(files) > 30 else "")
    else:
        changed = "没有改动文件；手动重跑不算纯文档"
    lines = [
        "## CI 全量判断",
        "",
        f"- 触发：`{result['_event']}`，引用：`{result['_ref']}`",
        f"- 对比基准：`{result['_base'] or '算不出来'}`",
        f"- 改动：{changed}",
        f"- 纯文档：{'是' if result['docs_only'] == '1' else '否'}",
        f"- main 重复：{'是' if result['duplicate'] == '1' else '否'}（{result['_duplicate_note']}）",
        f"- 结论：{'跑全量' if result['run_full'] == '1' else '跳过全量，只跑文档检查和隐私扫描'}",
        f"- tree：`{result['_tree'] or '算不出来'}`",
        "",
    ]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main(argv):
    if argv != ["scan"]:
        print("用法：ci_changes.py scan", file=sys.stderr)
        return 2
    result = scan_dir(os.getcwd(), os.environ)
    write_output(result, os.environ.get("GITHUB_OUTPUT", ""))
    write_summary(result, os.environ.get("GITHUB_STEP_SUMMARY", ""))
    print(f"run_full={result['run_full']} pages={result['pages']} docs_only={result['docs_only']} duplicate={result['duplicate']}")
    print("基准：" + (result["_base"] or "算不出来") + "；改动 " + str(len(result["_files"])) + " 个文件")
    print(result["_duplicate_note"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
