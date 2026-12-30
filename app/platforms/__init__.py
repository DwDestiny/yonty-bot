"""代码平台登记表：一个平台一行；对外的模块级入口。

Input:  git origin 的远端地址、平台名、实例配置
Output: get / detect / of_repo / ref / network_ref / caps / legacy_cloud_host；平台对象、RepoRef 和合并请求的模型、异常（MRInfo、MrLookupError、MrMergeError）
Pos:    代码平台层入口。加一个平台是加 PLATFORMS 一行和一个 app/platforms/<名字>.py；登记表里没有的名字抛 KeyError，
        没注册的 host 返回 None 或报带 host 名的错误，不悄悄按 GitHub 处理。
        已知边界：本地仓库只按字面读 .git/config 里 [remote "origin"] 的 url；段头带注释的写法认不出，
        url.<base>.insteadOf 改写不展开，所以 detect 反映配置里写的地址，不等同 git remote get-url 展开后的有效地址
"""

import os
import re

from .base import LOOKUP_WHY, MERGE_WHY, Caps, MRInfo, MRLink, MergeRequest, MrLookupError, MrMergeError, Platform, RepoRef, ReviewEvent, is_local, tr
from .github import GitHubPlatform
from .codeup import CodeupPlatform

PLATFORMS = {"github": GitHubPlatform, "codeup": CodeupPlatform}   # 加一个代码平台就是加一行

_OBJECTS = {}
_REF_FIELDS = ("platform", "host", "path", "slug", "web_url", "clone_url")


def get(name):
    """按登记表取平台对象；没有这个名字抛 KeyError。"""
    if name not in PLATFORMS: raise KeyError(name)
    if name not in _OBJECTS: _OBJECTS[name] = PLATFORMS[name]()
    return _OBJECTS[name]


def _with_ref(platform, ref):
    """detect 的返回值仍是平台对象，同时带这次解析出的地址字段（验收句子里的 platform/slug）。"""
    platform.ref = ref
    for key in _REF_FIELDS: setattr(platform, key, getattr(ref, key))
    return platform


def _looks_remote(text):
    return "://" in text or bool(re.match(r"^[^/@\s]+@[^:/\s]+:", text))


def _git_config_path(path):
    """本地仓库的 git 配置路径；支持普通仓库、裸仓库和 git worktree 的 .git 指针。"""
    dot = os.path.join(path, ".git")
    if os.path.isfile(os.path.join(path, "config")) and os.path.exists(os.path.join(path, "HEAD")): return os.path.join(path, "config")
    if os.path.isdir(dot): return os.path.join(dot, "config")
    if not os.path.isfile(dot): return ""
    gitdir = ""
    with open(dot, encoding="utf-8") as f:
        for line in f:
            if line.startswith("gitdir:"): gitdir = line.split(":", 1)[1].strip(); break
    if not gitdir: return ""
    if not os.path.isabs(gitdir): gitdir = os.path.normpath(os.path.join(path, gitdir))
    common = os.path.join(gitdir, "commondir")
    if os.path.isfile(common):
        with open(common, encoding="utf-8") as f: base = f.read().strip()
        gitdir = base if os.path.isabs(base) else os.path.normpath(os.path.join(gitdir, base))
    return os.path.join(gitdir, "config")


def origin_url(repo):
    """repo 本身是远端 URL 就原样返回；是本地仓库路径就只读 .git/config 里的 origin，不起 git、不发请求。"""
    text = str(repo or "").strip()
    if not text or _looks_remote(text): return text
    path = os.path.abspath(os.path.expanduser(text))
    cfg = _git_config_path(path)
    if not cfg or not os.path.isfile(cfg): return text
    inside = False
    with open(cfg, encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if stripped.startswith("["):
                inside = stripped.lower() in ('[remote "origin"]', "[remote 'origin']")
                continue
            if inside:
                m = re.match(r"url\s*=\s*(\S+)", stripped, re.I)
                if m: return m.group(1).strip('"')
    return text


def detect(repo):
    """按 origin URL 认出平台；repo 可以是远端 URL 或本地仓库路径。只解析字符串/配置，不发请求。"""
    url = origin_url(repo)
    for cls in PLATFORMS.values():
        platform = cls()
        ref = platform.parse_remote(url)
        if ref is not None: return _with_ref(platform, ref)
    return None


def remote_host(repo):
    """远端地址里的 host；认不出返回空串。只看写法/配置，不联网；https 的用户名、令牌和端口都不是 host。"""
    text = origin_url(repo)
    m = re.match(r"^[a-z][a-z0-9+.-]*://([^/\s?#]*)", text, re.I)
    if m:
        authority = m.group(1).rsplit("@", 1)[-1]
        if authority.startswith("["):
            end = authority.find("]")
            return (authority[1:end] if end != -1 else authority).lower()
        return authority.split(":", 1)[0].lower()
    m = re.match(r"^([^/:]+)[:/]", text)
    return m.group(1).rsplit("@", 1)[-1].lower() if m else ""


def _without_userinfo(text):
    """报错要用的地址字面：scheme://user:token@host 里的 user:token 去掉，host 和路径留下。"""
    text = str(text or "")
    m = re.match(r"^([a-z][a-z0-9+.-]*://)[^/@\s]+@", text, re.I)
    return m.group(1) + text[m.end():] if m else text


def of_repo(repo, required=True):
    """远端地址 → 平台对象。required=False 时未知 host 返回 None；否则抛带 host 名的 ValueError，错误里不带用户名或令牌。"""
    found = detect(repo)
    if found is not None: return found
    if not required: return None
    host = remote_host(repo) or _without_userinfo(repo)
    raise ValueError(tr("zh", "platform.unsupported_host", host=host))


def ref(repo):
    """远端地址或本地仓库路径 → RepoRef；未注册 host 返回 None。"""
    url = origin_url(repo)
    for cls in PLATFORMS.values():
        got = cls().parse_remote(url)
        if got is not None: return got
    return None


def network_ref(repo):
    """远端地址或本地仓库路径 → RepoRef，只认网络地址（https://、ssh://、git@host:）；本地路径不认，目录叫 …/github.com/<o>/<r> 的裸仓库替身
    和 file:// 写法也一样，返回 None。评审和云端克隆只用这一种：云端拿不到本机的仓库，评审的合并请求也只在网上有。"""
    url = origin_url(repo)
    if is_local(url): return None
    for cls in PLATFORMS.values():
        got = cls().parse_remote(url)
        if got is not None: return got
    return None


def caps(name):
    return get(name).caps


def legacy_cloud_host():
    """升级前的任务状态里，云端任务的字典只存了 slug、没存 host（那时能云端克隆的只有一家）：仓库地址的 host 取这一家的。
    仓库现在的远端认不出平台时用它，调用处不用自己写 host 字面量。"""
    return next((cls.host for cls in PLATFORMS.values() if cls.caps.cloud_clone), "")


__all__ = ["PLATFORMS", "Caps", "MergeRequest", "MRInfo", "MrLookupError", "MrMergeError", "LOOKUP_WHY", "MERGE_WHY", "Platform", "RepoRef", "ReviewEvent",
           "get", "detect", "of_repo", "ref", "network_ref", "caps", "legacy_cloud_host", "remote_host", "origin_url"]
