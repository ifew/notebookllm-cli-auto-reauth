#!/usr/bin/env bash
# Install the nlm auto-reauth toolkit.
#
# What this does:
#   1. Verifies `nlm` (notebooklm-mcp-cli) is installed and on PATH
#   2. Applies the patches to the local nlm install (idempotent)
#   3. Installs the bin/* scripts to ~/.local/bin
#   4. Adds a cron entry to run nlm-keepalive every hour at :17
#
# Re-run safely at any time; nothing is destructive.

set -euo pipefail

BIN_DIR="${BIN_DIR:-${HOME}/.local/bin}"
PATCH_DIR="${PATCH_DIR:-${HOME}/.local/share/nlm-patches}"
CRON_SCHEDULE="${CRON_SCHEDULE:-17 * * * *}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

say() { printf '\033[1;36m▶\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# 1. Locate nlm install
# ---------------------------------------------------------------------------
say "Locating nlm install…"
NLM_BIN="$(command -v nlm || true)"
if [ -z "${NLM_BIN}" ]; then
    die "nlm not found on PATH. Install first:  uv tool install notebooklm-mcp-cli"
fi

NLM_REAL="$(readlink -f "${NLM_BIN}")"
NLM_VENV="$(dirname "$(dirname "${NLM_REAL}")")"
VENV_PY="${NLM_VENV}/bin/python3"
NLM_SITE="$(echo "${NLM_VENV}"/lib/python*/site-packages | awk '{print $1}')"

[ -x "${VENV_PY}" ] || die "venv python missing at ${VENV_PY}"
[ -d "${NLM_SITE}/notebooklm_tools" ] || die "notebooklm_tools not under ${NLM_SITE}"

echo "    nlm:       ${NLM_BIN}"
echo "    venv:      ${NLM_VENV}"
echo "    site:      ${NLM_SITE}"

# ---------------------------------------------------------------------------
# 2. Apply patches
# ---------------------------------------------------------------------------
say "Installing patcher to ${PATCH_DIR}…"
mkdir -p "${PATCH_DIR}"
install -m 755 "${REPO_ROOT}/patches/apply.py" "${PATCH_DIR}/apply.py"

say "Applying patches…"
"${VENV_PY}" "${PATCH_DIR}/apply.py"

# ---------------------------------------------------------------------------
# 3. Install bin scripts (substituting venv-python shebang & site path)
# ---------------------------------------------------------------------------
say "Installing scripts to ${BIN_DIR}…"
mkdir -p "${BIN_DIR}"

install_with_substitution() {
    local src="$1" dst="$2"
    sed -e "s|__VENV_PYTHON__|${VENV_PY}|g" \
        -e "s|__NLM_SITE_PACKAGES__|${NLM_SITE}|g" \
        "${src}" > "${dst}"
    chmod +x "${dst}"
}

install_with_substitution "${REPO_ROOT}/bin/nlm-keepalive"        "${BIN_DIR}/nlm-keepalive"
install_with_substitution "${REPO_ROOT}/bin/nlm-refresh-cookies"  "${BIN_DIR}/nlm-refresh-cookies"
install_with_substitution "${REPO_ROOT}/bin/nlm-rotate-cookies"   "${BIN_DIR}/nlm-rotate-cookies"

# ---------------------------------------------------------------------------
# 4. Cron entry
# ---------------------------------------------------------------------------
say "Installing cron entry (${CRON_SCHEDULE})…"
CRON_LINE="${CRON_SCHEDULE} ${BIN_DIR}/nlm-keepalive"
(crontab -l 2>/dev/null | grep -v 'nlm-keepalive' || true; echo "${CRON_LINE}") | crontab -

# ---------------------------------------------------------------------------
# 5. Smoke test
# ---------------------------------------------------------------------------
say "Smoke test: running nlm login --check…"
if "${NLM_BIN}" login --check >/dev/null 2>&1; then
    echo "    ✓ auth currently valid — patch will keep it that way"
else
    warn "auth not currently valid. Run one of:"
    warn "  nlm login                              (browser-based)"
    warn "  nlm login --manual -f cookies.json     (import exported cookies)"
fi

cat <<EOF

\033[1;32m✓ Installed.\033[0m

  scripts:  ${BIN_DIR}/nlm-{keepalive,refresh-cookies,rotate-cookies}
  patcher:  ${PATCH_DIR}/apply.py
  cron:     ${CRON_LINE}
  log:      ${HOME}/.notebooklm-mcp-cli/keepalive.log

After every \`uv tool upgrade notebooklm-mcp-cli\`, re-run:
  ${VENV_PY} ${PATCH_DIR}/apply.py
(or simply re-run this installer).
EOF
