#!/bin/sh
# Linux 容器矩阵一条的容器内准备和入口：装 quickstart 支持矩阵里的系统包，Node 低于 18 时补 Node 22（LM_STOCK_NODE=1 时故意保留发行版自带 Node），再跑 scripts/ci/linux_matrix.py。
# Input: $1=只读源码检出 /src，$2=可写结果目录 /work；Output: /work/m/result.json；Pos: scripts/ci/ 的容器矩阵入口
set -eu
SRC=${1:-/src}
WORK=${2:-/work}
mkdir -p "$WORK"

if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq python3 git bubblewrap systemd tzdata ca-certificates curl xz-utils nodejs npm >/dev/null
elif command -v dnf >/dev/null 2>&1; then
    pkgs="python3 git bubblewrap systemd tzdata ca-certificates xz nodejs npm"
    command -v curl >/dev/null 2>&1 || pkgs="$pkgs curl"
    # Rocky 9 镜像自带 curl-minimal，直接点名 curl 会冲突；有 curl 可用就够了。
    dnf install -y -q $pkgs >/dev/null
else
    echo "unsupported container image: no apt-get or dnf" >&2
    exit 2
fi

major=0
if command -v node >/dev/null 2>&1; then
    major=$(node --version 2>/dev/null | sed 's/^v//' | cut -d. -f1 || echo 0)
fi
case "$major" in ''|*[!0-9]*) major=0;; esac
if [ "${LM_STOCK_NODE:-0}" != 1 ] && [ "$major" -lt 18 ]; then
    arch=$(uname -m)
    case "$arch" in
        x86_64|amd64) narch=x64 ;;
        aarch64|arm64) narch=arm64 ;;
        *) echo "unsupported node arch: $arch" >&2; exit 2 ;;
    esac
    ver=v22.11.0
    dir="/opt/node-$ver-linux-$narch"
    if [ ! -x "$dir/bin/node" ]; then
        curl -fsSL "https://nodejs.org/dist/$ver/node-$ver-linux-$narch.tar.xz" -o /tmp/node.tar.xz
        mkdir -p /opt
        tar -C /opt -xJf /tmp/node.tar.xz
        rm -f /tmp/node.tar.xz
    fi
    ln -sf "$dir/bin/node" /usr/local/bin/node
    ln -sf "$dir/bin/npm" /usr/local/bin/npm
    ln -sf "$dir/bin/npx" /usr/local/bin/npx
fi

exec python3 "$SRC/scripts/ci/linux_matrix.py" "$SRC" "$WORK/m"
