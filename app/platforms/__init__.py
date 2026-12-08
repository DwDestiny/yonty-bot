"""代码平台登记表：一个平台一行；对外的模块级入口。

Input:  git origin 的远端地址、平台名、实例配置
Output: get / detect / of_repo / ref / caps；平台对象和 RepoRef
Pos:    代码平台层入口。加一个平台是加 PLATFORMS 一行和一个 app/platforms/<名字>.py；登记表里没有的名字抛 KeyError，
        没注册的 host 返回 None 或报带 host 名的错误，不悄悄按 GitHub 处理
"""

import re

from .base import Caps, MergeRequest, Platform, RepoRef, ReviewEvent, tr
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


def detect(repo):
    """按 origin URL 认出平台，只解析字符串，不发请求。返回平台对象，身上带本次解析出的 RepoRef 字段。"""
    for cls in PLATFORMS.values():
        platform = cls()
        ref = platform.parse_remote(repo)
        if ref is not None: return _with_ref(platform, ref)
    return None


def remote_host(repo):
    """远端地址里的 host；认不出返回空串。只看写法，不联网。"""
    text = str(repo or "").strip()
    m = re.match(r"^(?:[a-z][a-z0-9+.-]*://)?(?:[^/@]+@)?([^/:]+)[/:]", text, re.I)
    return m.group(1).lower() if m else ""


def of_repo(repo, required=True):
    """远端地址 → 平台对象。required=False 时未知 host 返回 None；否则抛带 host 名的 ValueError。"""
    found = detect(repo)
    if found is not None: return found
    if not required: return None
    host = remote_host(repo) or str(repo or "")
    raise ValueError(tr("zh", "platform.unsupported_host", host=host))


def ref(repo):
    """远端地址 → RepoRef；未注册 host 返回 None。"""
    for cls in PLATFORMS.values():
        got = cls().parse_remote(repo)
        if got is not None: return got
    return None


def caps(name):
    return get(name).caps


__all__ = ["PLATFORMS", "Caps", "MergeRequest", "Platform", "RepoRef", "ReviewEvent",
           "get", "detect", "of_repo", "ref", "caps", "remote_host"]
