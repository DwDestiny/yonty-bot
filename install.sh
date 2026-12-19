#!/usr/bin/env bash
# One-click Yonty Bot installer: check prerequisites, clone/update the repository, then run setup or demo.
# Usage: ./install.sh [--dir PATH] [--repo URL] [--ref REF] [--dry-run] [--demo] [--no-setup]
# Environment: YONTY_BOT_DIR, YONTY_BOT_REPO, YONTY_BOT_REF (YB_DIR / YB_REPO / YB_REF also accepted)
set -euo pipefail

DEFAULT_HOME="${HOME:-}"
INSTALL_DIR="${YONTY_BOT_DIR:-${YB_DIR:-$DEFAULT_HOME/yonty-bot}}"
REPO_URL="${YONTY_BOT_REPO:-${YB_REPO:-https://github.com/DwDestiny/yonty-bot.git}}"
REF="${YONTY_BOT_REF:-${YB_REF:-main}}"
DRY_RUN=0
RUN_DEMO=0
NO_SETUP=0
MIN_PYTHON_MAJOR=3
MIN_PYTHON_MINOR=9
MIN_NODE_MAJOR=18
AGENT_CLIS="claude agy devin pi zcode"

usage() {
    cat <<'EOF'
Usage: ./install.sh [options]

Options:
  --dir PATH        Install directory (default: $HOME/yonty-bot)
  --repo URL        Git repository URL (default: https://github.com/DwDestiny/yonty-bot.git)
  --ref REF         Branch or tag to install (default: main)
  --dry-run         Check local dependencies and print planned steps; no network, no disk writes
  --demo            After install/update, run the 30-second interactive demo
  --no-setup        Only install/update the repository; do not start the setup wizard
  --help            Show this help

Environment variables: YONTY_BOT_DIR, YONTY_BOT_REPO, YONTY_BOT_REF
EOF
}

fail() {
    printf 'error: %s\n' "$1" >&2
    exit 1
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --dir)
            [ "$#" -ge 2 ] || fail "--dir needs a path"
            INSTALL_DIR=$2
            shift 2
            ;;
        --dir=*)
            INSTALL_DIR=${1#*=}
            shift
            ;;
        --repo)
            [ "$#" -ge 2 ] || fail "--repo needs a URL"
            REPO_URL=$2
            shift 2
            ;;
        --repo=*)
            REPO_URL=${1#*=}
            shift
            ;;
        --ref)
            [ "$#" -ge 2 ] || fail "--ref needs a branch or tag"
            REF=$2
            shift 2
            ;;
        --ref=*)
            REF=${1#*=}
            shift
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --demo)
            RUN_DEMO=1
            shift
            ;;
        --no-setup)
            NO_SETUP=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            printf 'error: unknown option: %s\n' "$1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

[ -n "$INSTALL_DIR" ] || fail "--dir must not be empty"
[ -n "$REPO_URL" ] || fail "--repo must not be empty"
[ -n "$REF" ] || fail "--ref must not be empty"

have_cmd() {
    command -v "$1" >/dev/null 2>&1
}

PYTHON=$(command -v python3 2>/dev/null || true)
PY_OK=0
PY_VERSION=""
if [ -n "$PYTHON" ]; then
    PY_VERSION=$("$PYTHON" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null || true)
    if "$PYTHON" -c "import sys; sys.exit(0 if sys.version_info >= ($MIN_PYTHON_MAJOR, $MIN_PYTHON_MINOR) else 1)" 2>/dev/null; then
        PY_OK=1
    fi
fi

GIT=$(command -v git 2>/dev/null || true)
GIT_OK=0
GIT_VERSION=""
if [ -n "$GIT" ]; then
    GIT_OK=1
    GIT_VERSION=$("$GIT" --version 2>/dev/null || true)
fi

NODE=$(command -v node 2>/dev/null || true)
NODE_MAJOR=0
NODE_VERSION=""
if [ -n "$NODE" ]; then
    NODE_VERSION=$("$NODE" --version 2>/dev/null || true)
    stripped=${NODE_VERSION#v}
    NODE_MAJOR=${stripped%%.*}
    case "$NODE_MAJOR" in
        ''|*[!0-9]*) NODE_MAJOR=0 ;;
    esac
fi

printf '== Yonty Bot installer checks ==\n'
if [ "$PY_OK" -eq 1 ]; then
    printf '[OK] python3 %s (>= %d.%d)\n' "$PY_VERSION" "$MIN_PYTHON_MAJOR" "$MIN_PYTHON_MINOR"
else
    if [ -n "$PYTHON" ]; then
        printf '[MISSING] python3 >= %d.%d (found %s)\n' "$MIN_PYTHON_MAJOR" "$MIN_PYTHON_MINOR" "${PY_VERSION:-unknown}"
    else
        printf '[MISSING] python3 >= %d.%d (not found)\n' "$MIN_PYTHON_MAJOR" "$MIN_PYTHON_MINOR"
    fi
    cat <<'EOF'
  Python install hints (3.9+ required):
    macOS (Homebrew):          brew install python
    Ubuntu 22.04+/Debian 12+:  sudo apt update && sudo apt install python3 python3-venv
    Other Linux:               install Python 3.9+ (python.org or distro packages); then rerun
EOF
fi
if [ "$GIT_OK" -eq 1 ]; then
    printf '[OK] %s\n' "$GIT_VERSION"
else
    printf '[MISSING] git\n'
    cat <<'EOF'
  git install hints:
    macOS (Homebrew):          brew install git
    Ubuntu/Debian:             sudo apt update && sudo apt install git
EOF
fi
if [ -n "$NODE" ]; then
    if [ "$NODE_MAJOR" -ge "$MIN_NODE_MAJOR" ]; then
        printf '[OK] node %s (optional, >= %d)\n' "$NODE_VERSION" "$MIN_NODE_MAJOR"
    else
        printf '[WARN] node %s is older than %d (optional; Feishu/WeCom shared gateway needs Node 18+)\n' "${NODE_VERSION:-unknown}" "$MIN_NODE_MAJOR"
    fi
else
    printf '[WARN] node not found (optional; install Node.js 20 LTS for the Feishu/WeCom shared gateway)\n'
fi

printf '\nCoding-agent CLI detection:\n'
for cli in $AGENT_CLIS; do
    if have_cmd "$cli"; then
        printf '  %s: installed\n' "$cli"
    else
        printf '  %s: not found\n' "$cli"
    fi
done

if [ "$DRY_RUN" -eq 1 ]; then
    printf '\nDry run: no network access, no files written.\n'
    printf 'Planned steps:\n'
    if [ -d "$INSTALL_DIR/.git" ]; then
        printf '  1. Update existing checkout: %s (ref: %s) from %s\n' "$INSTALL_DIR" "$REF" "$REPO_URL"
    elif [ -e "$INSTALL_DIR" ]; then
        printf '  1. FAIL: target exists and is not a git checkout: %s\n' "$INSTALL_DIR"
    else
        printf '  1. Clone %s (ref: %s) into %s\n' "$REPO_URL" "$REF" "$INSTALL_DIR"
    fi
    if [ "$RUN_DEMO" -eq 1 ]; then
        printf '  2. Run the 30-second interactive demo: python3 %s/scripts/cli.py demo\n' "$INSTALL_DIR"
    elif [ "$NO_SETUP" -eq 1 ]; then
        printf '  2. Skip the setup wizard (--no-setup)\n'
    else
        printf '  2. Run the interactive setup wizard: python3 %s/scripts/setup.py\n' "$INSTALL_DIR"
    fi
    exit 0
fi

if [ "$PY_OK" -ne 1 ]; then
    fail "python3 >= ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR} is required; see the install hints above"
fi
if [ "$GIT_OK" -ne 1 ]; then
    fail "git is required; see the install hints above"
fi

printf '\n== Installing Yonty Bot ==\n'
if [ -e "$INSTALL_DIR" ]; then
    [ -d "$INSTALL_DIR/.git" ] || fail "target exists and is not a git checkout: $INSTALL_DIR"
    printf 'Updating existing checkout in %s (ref: %s)\n' "$INSTALL_DIR" "$REF"
    "$GIT" -C "$INSTALL_DIR" fetch --depth 1 origin "$REF"
    "$GIT" -C "$INSTALL_DIR" checkout --detach FETCH_HEAD
else
    parent_dir=$(dirname "$INSTALL_DIR")
    mkdir -p "$parent_dir"
    printf 'Cloning %s (ref: %s) into %s\n' "$REPO_URL" "$REF" "$INSTALL_DIR"
    "$GIT" clone --depth 1 --branch "$REF" "$REPO_URL" "$INSTALL_DIR"
fi

if [ "$RUN_DEMO" -eq 1 ]; then
    printf '\n== Running the 30-second demo ==\n'
    "$PYTHON" "$INSTALL_DIR/scripts/cli.py" demo
elif [ "$NO_SETUP" -eq 0 ]; then
    if [ -t 0 ]; then
        printf '\n== Starting the setup wizard ==\n'
        (
            cd "$INSTALL_DIR"
            "$PYTHON" scripts/setup.py
        )
    elif ( : < /dev/tty ) 2>/dev/null; then
        printf '\n== Starting the setup wizard ==\n'
        (
            cd "$INSTALL_DIR"
            "$PYTHON" scripts/setup.py < /dev/tty
        )
    else
        printf '\nNon-interactive stdin (no /dev/tty); skipped setup wizard.\n'
        printf 'Next: cd "%s" && python3 scripts/setup.py\n' "$INSTALL_DIR"
    fi
else
    printf '\nInstalled at %s. Next: cd "%s" && python3 scripts/setup.py\n' "$INSTALL_DIR" "$INSTALL_DIR"
fi
