#!/bin/sh
# AgentBlind installer for Cursor, Codex and Antigravity (macOS and Linux).
#
#   curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- cursor
#   curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- codex
#   curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- antigravity
#
# 1. Finds uv, which runs AgentBlind. If it's missing, offers to install it with Astral's
#    official installer (https://docs.astral.sh/uv/). --yes skips the question.
# 2. Downloads AgentBlind (AGENTBLIND_REF picks a branch or tag; default main), unless this
#    script is run from a checkout.
# 3. Runs scripts/install.py, which does the rest (see that file). Pass --uninstall to remove.
#
# Prints names and paths only, never a secret value.
set -eu

REPO=shahabzebare/agentblind
REF=${AGENTBLIND_REF:-main}

yes=""
for arg in "$@"; do
    case "$arg" in
        -y|--yes) yes=1 ;;
        -h|--help)
            sed -n '2,14p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//' || true
            echo "Usage: install.sh cursor|codex|antigravity [...] [--uninstall] [--yes]"
            exit 0 ;;
    esac
done
if [ $# -eq 0 ]; then
    echo "Usage: install.sh cursor|codex|antigravity [...] [--uninstall] [--yes]" >&2
    echo "Example: curl -LsSf https://raw.githubusercontent.com/$REPO/main/install.sh | sh -s -- cursor" >&2
    exit 2
fi

download() {  # URL -> stdout
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$1"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO- "$1"
    else
        echo "AgentBlind: neither curl nor wget is installed." >&2
        return 1
    fi
}

# Keep in step with lib/find-uv.sh (this script runs before AgentBlind is downloaded).
find_uv() {
    for c in "${AGENTBLIND_UV:-}" "$(command -v uv 2>/dev/null || true)" \
             "${UV_INSTALL_DIR:+$UV_INSTALL_DIR/uv}" \
             "${XDG_BIN_HOME:+$XDG_BIN_HOME/uv}" \
             "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" \
             /opt/homebrew/bin/uv /usr/local/bin/uv /usr/bin/uv; do
        if [ -n "$c" ] && [ -f "$c" ] && [ -x "$c" ]; then
            printf '%s\n' "$c"
            return 0
        fi
    done
    return 1
}

if ! uv=$(find_uv); then
    echo "AgentBlind runs on uv (https://docs.astral.sh/uv/), which isn't installed."
    if [ -z "$yes" ]; then
        if [ -r /dev/tty ] && (: </dev/tty) 2>/dev/null; then
            printf "Install uv now with Astral's official installer? [Y/n] "
            read -r answer </dev/tty || answer=n
            case "$answer" in
                ""|y|Y|yes|YES) ;;
                *) echo "Not installed. Install uv yourself, then run this again."; exit 1 ;;
            esac
        else
            echo "Run this again with --yes to install it, or install uv yourself first." >&2
            exit 1
        fi
    fi
    uv_installer=$(mktemp)
    if ! download https://astral.sh/uv/install.sh >"$uv_installer"; then
        rm -f "$uv_installer"
        echo "AgentBlind: couldn't download uv's installer. Install uv yourself: https://docs.astral.sh/uv/getting-started/installation/" >&2
        exit 1
    fi
    sh "$uv_installer" || { rm -f "$uv_installer"; echo "AgentBlind: uv's installer failed." >&2; exit 1; }
    rm -f "$uv_installer"
    uv=$(find_uv) || { echo "AgentBlind: uv still can't be found after installing it." >&2; exit 1; }
fi

# Run from a checkout? Use it. Otherwise download AgentBlind.
src=""
case "$0" in
    *install.sh)
        here=$(cd "$(dirname "$0")" && pwd)
        if [ -f "$here/scripts/install.py" ] && [ -f "$here/server/agentblind.py" ]; then
            src=$here
        fi ;;
esac
tmp=""
if [ -z "$src" ]; then
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT INT TERM
    echo "Downloading AgentBlind ($REF)..."
    download "https://github.com/$REPO/archive/$REF.tar.gz" | tar -xzf - -C "$tmp"
    for d in "$tmp"/*/; do src=${d%/}; break; done
    [ -f "$src/scripts/install.py" ] || { echo "AgentBlind: the download looks incomplete." >&2; exit 1; }
fi

AGENTBLIND_UV="$uv"
export AGENTBLIND_UV
status=0
"$uv" run --quiet --no-project --script "$src/scripts/install.py" "$@" || status=$?
exit "$status"
