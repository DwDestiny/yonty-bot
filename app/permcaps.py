#!/usr/bin/env python3
"""成员权限的中立能力词表。

Input:  权限范围里的 caps 和 caps_catalog；人写新配置时用的能力别名
Output: CAPS_V1、CAP_INPUT_ALIASES、CAPS_CATALOGS；catalog_caps/expand_caps/expand_input_caps
Pos:    P1b 权限中立化的纯数据地基。词表字符串进状态文件后只能新增不能改名；本模块不做权限判定，也不读实例状态
"""

CATALOG_V1 = "v1"

# v1 的 14 个原子能力。顺序就是设计契约里的顺序；存储和展示都按它，别名组名不在其中。
CAPS_V1 = (
    "fs.read.file",
    "fs.read.notebook",
    "fs.search.content",
    "fs.search.path",
    "fs.search.list",
    "fs.write.file",
    "fs.edit.file",
    "fs.edit.file_multi",
    "fs.edit.notebook",
    "shell.exec",
    "web.fetch",
    "web.search",
    "agent.spawn",
    "mcp.use",
)

# 人写新配置时可用的组名。它们只是输入别名：存进权限范围前必须展开成原子能力，旧 tools 翻译不经过这里。
CAP_INPUT_ALIASES = {
    "fs.read": ("fs.read.file", "fs.read.notebook"),
    "fs.search": ("fs.search.content", "fs.search.path", "fs.search.list"),
    "fs.edit": ("fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook"),
}

CAPS_CATALOGS = {CATALOG_V1: CAPS_V1}


def catalog_caps(catalog=CATALOG_V1):
    """一个冻结词表版本的原子能力，按词表顺序返回新列表；版本未登记时报错。"""
    key = str(catalog or "")
    if key not in CAPS_CATALOGS:
        raise ValueError(f"unknown caps catalog: {catalog!r}")
    return list(CAPS_CATALOGS[key])


def _expand_atoms(values, known):
    out = []
    for cap in values:
        if not isinstance(cap, str) or cap not in known:
            raise ValueError(f"unknown capability in catalog: {cap!r}")
        if cap not in out: out.append(cap)
    return out


def expand_caps(caps, catalog=CATALOG_V1):
    """权限范围里的 caps 展开成原子能力列表。`*` 只展开到指定冻结词表；数组按原顺序去重，别名和未登记能力都报错。"""
    known = catalog_caps(catalog)
    if caps == "*": return list(known)
    if isinstance(caps, str) or caps is None:
        raise ValueError("caps must be '*' or a sequence of atomic capabilities")
    try: values = list(caps)
    except TypeError:
        raise ValueError("caps must be '*' or a sequence of atomic capabilities") from None
    return _expand_atoms(values, known)


def expand_input_caps(values, catalog=CATALOG_V1):
    """人写新配置的能力或组名展开成原子能力。这个入口只用于新输入；旧 Claude tools 的兼容翻译另有入口。"""
    known = catalog_caps(catalog)
    if isinstance(values, str) or values is None:
        raise ValueError("capability input must be a sequence")
    try: items = list(values)
    except TypeError:
        raise ValueError("capability input must be a sequence") from None
    atoms = []
    for item in items:
        atoms += CAP_INPUT_ALIASES.get(item, (item,))
    return _expand_atoms(atoms, known)


__all__ = ["CATALOG_V1", "CAPS_V1", "CAP_INPUT_ALIASES", "CAPS_CATALOGS", "catalog_caps", "expand_caps", "expand_input_caps"]
