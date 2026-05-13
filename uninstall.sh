#!/usr/bin/env bash
# Reverse what install.sh did. Does NOT delete logs or auth state.

set -euo pipefail

BIN_DIR="${BIN_DIR:-${HOME}/.local/bin}"
PATCH_DIR="${PATCH_DIR:-${HOME}/.local/share/nlm-patches}"

say() { printf '\033[1;36m▶\033[0m %s\n' "$*"; }

say "Removing cron entry…"
crontab -l 2>/dev/null | grep -v 'nlm-keepalive' | crontab - || true

say "Removing scripts…"
rm -f "${BIN_DIR}/nlm-keepalive" \
      "${BIN_DIR}/nlm-refresh-cookies" \
      "${BIN_DIR}/nlm-rotate-cookies"

say "Removing patcher…"
rm -rf "${PATCH_DIR}"

cat <<EOF

\033[1;32m✓ Uninstalled scripts and cron.\033[0m

The nlm source patches in the venv are NOT reverted (they're harmless once
present). To fully revert, reinstall nlm:
    uv tool install --reinstall notebooklm-mcp-cli

Auth state (~/.notebooklm-mcp-cli/) and the keepalive log are untouched.
EOF
