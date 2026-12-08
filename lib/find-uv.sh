# Shared by hooks/run-guard.sh and server/run-server (POSIX sh, sourced).
# Claude Code started from the Dock or Start menu often has a PATH without
# ~/.local/bin, where uv installs, so look in the usual places too.
# Keep this list in step with find_uv() in agentblind_common.py.

UV_HELP='Install uv (https://docs.astral.sh/uv/getting-started/installation/), then restart Claude Code.'

find_uv() {
    for c in "${AGENTBLIND_UV:-}" "$(command -v uv 2>/dev/null)" \
             "${UV_INSTALL_DIR:+$UV_INSTALL_DIR/uv}" \
             "${XDG_BIN_HOME:+$XDG_BIN_HOME/uv}" \
             "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" \
             /opt/homebrew/bin/uv /usr/local/bin/uv /usr/bin/uv \
             "$HOME/.local/bin/uv.exe" "$HOME/.cargo/bin/uv.exe"; do
        if [ -n "$c" ] && [ -f "$c" ] && [ -x "$c" ]; then
            printf '%s\n' "$c"
            return 0
        fi
    done
    return 1
}
