#!/usr/bin/env python3
"""Idempotently re-apply nlm patches after `uv tool upgrade notebooklm-mcp-cli`.

Patches:
  1. core/base.py — adds `_persist_rotated_cookies` method that captures
     Set-Cookie values from httpx jar after each RPC and writes them to
     auth.json + profile cookies.json. Called from `_call_rpc` right after
     `response = client.post(...)`.
  2. utils/cdp.py — adds `--no-sandbox --disable-dev-shm-usage` to Chromium
     launch when running as root (snap/deb Chrome refuse to start as root
     otherwise).

Auto-detects the uv-installed notebooklm-mcp-cli location by following the
`nlm` binary symlink. Override with the env var ``NLM_SITE`` if needed.

Run after every `uv tool upgrade notebooklm-mcp-cli`:
    python3 patches/apply.py
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def _detect_site() -> Path:
    """Find the notebooklm_tools site-packages directory."""
    override = os.environ.get("NLM_SITE")
    if override:
        return Path(override)

    nlm = shutil.which("nlm")
    if not nlm:
        raise SystemExit(
            "Cannot find 'nlm' on PATH. Install with: "
            "uv tool install notebooklm-mcp-cli"
        )
    venv_root = Path(nlm).resolve().parent.parent  # bin/nlm -> venv
    candidates = list(venv_root.glob("lib/python*/site-packages/notebooklm_tools"))
    if not candidates:
        raise SystemExit(f"notebooklm_tools not found under {venv_root}")
    return candidates[0]


SITE = _detect_site()
BASE_PY = SITE / "core" / "base.py"
CDP_PY = SITE / "utils" / "cdp.py"


PERSIST_METHOD = '''    def _persist_rotated_cookies(self) -> None:
        """Capture cookies Google rotated via Set-Cookie and write to disk.

        httpx auto-updates ``client.cookies`` jar from every response's
        Set-Cookie headers. Without this, the rotated values are kept only in
        memory and the on-disk cache (auth.json + profile cookies.json) drifts
        stale within minutes, causing other processes that re-load from disk
        to be rejected by Google.
        """
        try:
            client = self._client
            if client is None:
                return

            # Pick latest value per cookie name from the jar.
            # Prefer .google.com over duplicates we set for .googleusercontent.com.
            current: dict[str, str] = {}
            for c in client.cookies.jar:
                domain = (c.domain or "").lstrip(".")
                if c.name not in current or domain == "google.com":
                    current[c.name] = c.value

            # Compute changes vs in-memory self.cookies.
            if isinstance(self.cookies, list):
                old = {
                    c["name"]: c.get("value", "")
                    for c in self.cookies
                    if c.get("name")
                }
            elif isinstance(self.cookies, dict):
                old = dict(self.cookies)
            else:
                old = {}

            changed = {
                k: v for k, v in current.items() if old.get(k) != v
            }
            if not changed:
                return

            # Merge changes into self.cookies, preserving its container type.
            with self._state_lock:
                if isinstance(self.cookies, list):
                    seen: set = set()
                    new_list: list = []
                    for c in self.cookies:
                        name = c.get("name")
                        if name and name in changed:
                            c = {**c, "value": changed[name]}
                        seen.add(name)
                        new_list.append(c)
                    for name, value in changed.items():
                        if name not in seen:
                            new_list.append(
                                {"name": name, "value": value, "domain": ".google.com"}
                            )
                    self.cookies = new_list
                    cookies_for_save = {
                        c["name"]: c["value"] for c in new_list if c.get("name")
                    }
                else:
                    merged = {**old, **changed}
                    self.cookies = merged
                    cookies_for_save = merged

            import time as _time

            from .auth import AuthTokens, save_tokens_to_cache

            tokens = AuthTokens(
                cookies=cookies_for_save,
                csrf_token=self.csrf_token,
                session_id=self._session_id,
                build_label=self._bl or "",
                extracted_at=_time.time(),
            )
            save_tokens_to_cache(tokens, silent=True)
        except Exception as e:
            logger.debug(f"_persist_rotated_cookies failed: {e}")

    def _update_cached_tokens(self) -> None:'''


def patch_base() -> bool:
    text = BASE_PY.read_text()
    changed = False

    if "_persist_rotated_cookies" not in text:
        # Inject method right before _update_cached_tokens definition.
        anchor = "    def _update_cached_tokens(self) -> None:"
        if anchor not in text:
            raise SystemExit("base.py: anchor for method injection not found")
        text = text.replace(anchor, PERSIST_METHOD, 1)
        changed = True

    call_marker = "self._persist_rotated_cookies()"
    if call_marker not in text:
        # Inject call right after the POST in _call_rpc.
        old = (
            "            if timeout:\n"
            "                response = client.post(url, content=body, timeout=timeout)\n"
            "            else:\n"
            "                response = client.post(url, content=body)\n"
            "\n"
            "            # Log response before raise_for_status"
        )
        new = (
            "            if timeout:\n"
            "                response = client.post(url, content=body, timeout=timeout)\n"
            "            else:\n"
            "                response = client.post(url, content=body)\n"
            "\n"
            "            # Persist any cookies Google rotated on the response so other\n"
            "            # consumers (CLI, MCP server, keepalive cron) read fresh values.\n"
            "            self._persist_rotated_cookies()\n"
            "\n"
            "            # Log response before raise_for_status"
        )
        if old not in text:
            raise SystemExit("base.py: anchor for call injection not found")
        text = text.replace(old, new, 1)
        changed = True

    if changed:
        BASE_PY.write_text(text)
    return changed


def patch_cdp() -> bool:
    text = CDP_PY.read_text()
    changed = False

    if "\nimport os\n" not in text:
        # Ensure os is imported at the top.
        text = text.replace("import json\n", "import json\nimport os\n", 1)
        changed = True

    sandbox_marker = '"--no-sandbox"'
    if sandbox_marker not in text:
        old = (
            "    if headless:\n"
            "        args.append(\"--headless=new\")"
        )
        new = (
            "    if hasattr(os, \"geteuid\") and os.geteuid() == 0:\n"
            "        args.extend([\"--no-sandbox\", \"--disable-dev-shm-usage\"])\n"
            "\n"
            "    if headless:\n"
            "        args.append(\"--headless=new\")"
        )
        if old not in text:
            raise SystemExit("cdp.py: anchor for sandbox flag not found")
        text = text.replace(old, new, 1)
        changed = True

    if changed:
        CDP_PY.write_text(text)
    return changed


def main() -> int:
    if not BASE_PY.exists() or not CDP_PY.exists():
        print(f"nlm install not found at {SITE}", file=sys.stderr)
        return 2

    print(f"target: {SITE}")
    base_changed = patch_base()
    cdp_changed = patch_cdp()

    print(f"base.py: {'patched' if base_changed else 'already patched'}")
    print(f"cdp.py:  {'patched' if cdp_changed else 'already patched'}")

    # Verify Python can import the patched modules.
    import importlib

    sys.path.insert(0, str(SITE.parent))
    importlib.invalidate_caches()
    for mod in ("notebooklm_tools.core.base", "notebooklm_tools.utils.cdp"):
        try:
            importlib.import_module(mod)
        except Exception as e:
            print(f"import {mod} failed: {e}", file=sys.stderr)
            return 1
    print("import check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
