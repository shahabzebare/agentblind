#!/bin/sh
# AgentBlind hook launcher: run guard.py (stdlib only) with whatever Python 3 is here.
#
#   sh run-guard.sh pre|post|prompt      (hook event JSON on stdin)
#
# Claude Code started from the Dock or Start menu often has a short PATH without
# ~/.local/bin, where uv installs. So look for Python 3 and uv in the usual places
# too. If guard.py runs and fails, its exit code passes through and hooks.json's
# onFailure "block" blocks the action (fail closed). If there is no Python at all,
# that is a setup problem, not a broken guard: block a prompt only when it holds an
# obvious key, and otherwise warn instead of locking the user out of Claude Code.

mode="$1"
here=$(dirname "$0")
guard="$here/guard.py"

ok_python() {
    # macOS ships a /usr/bin/python3 stub that pops up an install dialog when the
    # Command Line Tools are missing. Windows ships Store aliases that only print
    # "Python was not found". Skip both, and anything older than 3.8.
    case "$1" in
        /usr/bin/python3)
            if [ "$(uname -s 2>/dev/null)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then
                return 1
            fi ;;
        *WindowsApps*) return 1 ;;
    esac
    "$@" -c 'import sys; sys.exit(sys.version_info < (3, 8))' </dev/null >/dev/null 2>&1
}

find_uv() {
    for c in "$(command -v uv 2>/dev/null)" \
             "${UV_INSTALL_DIR:+$UV_INSTALL_DIR/uv}" \
             "${XDG_BIN_HOME:+$XDG_BIN_HOME/uv}" \
             "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" \
             /opt/homebrew/bin/uv /usr/local/bin/uv /usr/bin/uv \
             "$HOME/.local/bin/uv.exe" "$HOME/.cargo/bin/uv.exe"; do
        if [ -n "$c" ] && [ -x "$c" ]; then
            printf '%s\n' "$c"
            return 0
        fi
    done
    return 1
}

run_with() {
    # Let guard.py find uv even when it is not on PATH (it stores keys and runs the
    # screen guard through uv).
    if uv=$(find_uv); then
        AGENTBLIND_UV="$uv"
        export AGENTBLIND_UV
    fi
    exec "$@" "$guard" "$mode"
}

# 1. A Python 3: AGENTBLIND_PYTHON if set ("none" skips this step), else PATH and the
#    usual places. Fastest.
if [ -n "$AGENTBLIND_PYTHON" ]; then
    candidates="$AGENTBLIND_PYTHON"
else
    candidates="$(command -v python3 2>/dev/null)
/opt/homebrew/bin/python3
/usr/local/bin/python3
/usr/bin/python3
$(command -v python 2>/dev/null)"
fi
if [ "$AGENTBLIND_PYTHON" != none ]; then
    old_ifs=$IFS
    IFS='
'
    for py in $candidates; do
        IFS=$old_ifs
        if [ -n "$py" ] && [ -x "$py" ] && ok_python "$py"; then
            run_with "$py"
        fi
    done
    IFS=$old_ifs
    if [ -z "$AGENTBLIND_PYTHON" ] && command -v py >/dev/null 2>&1 && ok_python py -3; then
        run_with py -3   # Windows Python launcher
    fi
fi

# 2. uv (it finds or downloads a Python itself).
if uv=$(find_uv); then
    AGENTBLIND_UV="$uv"
    export AGENTBLIND_UV
    exec "$uv" run --quiet --script "$guard" "$mode"
fi

# 3. Nothing to run the guard with.
INSTALL='Install uv (https://docs.astral.sh/uv/getting-started/installation/) or Python 3, then restart Claude Code.'
case "$mode" in
    prompt)
        # Still stop the most obvious keys, using only grep.
        if grep -Eq -e 'sk-ant-[A-Za-z0-9_-]{20,}' \
                    -e 'sk-(proj-|svcacct-|admin-)?[A-Za-z0-9_-]{32,}' \
                    -e 'gh[pousr]_[A-Za-z0-9]{36,}' -e 'github_pat_[A-Za-z0-9_]{50,}' \
                    -e '(sk|rk)_(live|test)_[A-Za-z0-9]{16,}' -e 'xox[abposr]-[A-Za-z0-9-]{10,}' \
                    -e 'AIza[0-9A-Za-z_-]{35}' -e '(AKIA|ASIA)[0-9A-Z]{16}' \
                    -e 'hf_[A-Za-z0-9]{30,}' -e 'gsk_[A-Za-z0-9]{40,}' -e 'xai-[A-Za-z0-9]{40,}' \
                    -e 'BEGIN [A-Z ]*PRIVATE KEY'; then
            printf '%s\n' "{\"decision\": \"block\", \"reason\": \"AgentBlind stopped this message because it looks like it contains a key, so it was NOT sent to Claude. AgentBlind can't store it: no Python 3 or uv was found. $INSTALL\", \"hookSpecificOutput\": {\"hookEventName\": \"UserPromptSubmit\", \"suppressOriginalPrompt\": true}}"
        else
            printf '%s\n' "{\"systemMessage\": \"AgentBlind is not protecting this session: no Python 3 or uv was found. $INSTALL\"}"
        fi
        exit 0 ;;
    *)
        cat >/dev/null
        exit 0 ;;
esac
