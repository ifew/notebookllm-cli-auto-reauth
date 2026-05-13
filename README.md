# notebookllm-cli-auto-reauth

ระบบ keep-alive และ auto cookie rotation สำหรับ [`notebooklm-mcp-cli`](https://github.com/jacob-bd/notebooklm-mcp-cli) — ทำให้ session ของ NotebookLM CLI / MCP server อยู่ได้ระยะยาวโดยไม่ต้อง login ใหม่ทุกชั่วโมง

> **TL;DR (EN):** Patches the `notebooklm-mcp-cli` HTTP client to persist Google-rotated session cookies (SIDCC, etc.) back to disk after every API call, and installs an hourly cron heartbeat. Without this, the on-disk cookie cache goes stale within minutes because the upstream client never writes rotated `Set-Cookie` values back. With it, a single `nlm login --manual -f cookies.json` lasts for weeks.

---

## ปัญหาที่แก้

`notebooklm-mcp-cli` เก็บ Google session cookies ไว้ใน `~/.notebooklm-mcp-cli/auth.json` แต่:

1. **ไม่ persist rotated cookies** — Google จะหมุน `SIDCC`, `__Secure-1PSIDCC`, `__Secure-3PSIDCC` ผ่าน `Set-Cookie` header ในทุกๆ response (ทุกๆ ไม่กี่นาที) เพื่อยืดอายุ session. httpx client ของ nlm รับค่าใหม่ลง in-memory jar แต่**ไม่เคยเขียนกลับลง disk**
2. **ผลที่ตามมา** — ถ้ามีหลาย process ใช้ cookies ร่วมกัน (เช่น MCP server + CLI) จะเกิด race ระหว่าง rotation → cookies ที่ cache ไว้ stale ภายในไม่กี่นาที → ทุก process หลังจากนั้น auth fail
3. **Workaround เดิม** — ต้อง login ใหม่ผ่าน browser ทุกๆ ไม่กี่ชั่วโมง

โปรเจกต์นี้แก้ที่ต้นเหตุ: hook เข้า `_call_rpc` ของ nlm ให้ snapshot httpx cookie jar แล้วบันทึก rotated values กลับลง disk หลังทุก request

ผลลัพธ์: ครั้งหนึ่งที่ login (หรือ import cookies จาก browser) จะอยู่ได้นานหลายสัปดาห์/เดือน ตราบใดที่ Google ไม่บังคับ MFA/password reset

---

## องค์ประกอบของระบบ

```
notebookllm-cli-auto-reauth/
├── install.sh                # One-shot installer (idempotent)
├── uninstall.sh
├── patches/
│   └── apply.py              # Idempotent patcher for the nlm Python sources
└── bin/
    ├── nlm-keepalive         # Cron entrypoint — hourly heartbeat + log
    ├── nlm-rotate-cookies    # Pure-httpx rotator (no Chrome) — backup path
    └── nlm-refresh-cookies   # Headless Chrome extractor — fallback for full re-auth
```

| Component | Role |
|---|---|
| **`patches/apply.py`** | Inject `_persist_rotated_cookies()` method into `notebooklm_tools/core/base.py` and a `--no-sandbox` flag into `utils/cdp.py`. Idempotent — safe to run repeatedly. Auto-detects the uv-tool venv. |
| **`bin/nlm-keepalive`** | Designed for cron. Runs `nlm login --check` (which triggers a real API call → patched client saves rotated cookies). If check fails, falls back to `nlm-refresh-cookies`. Logs one line per run. |
| **`bin/nlm-rotate-cookies`** | Stand-alone Python script using httpx to hit Google endpoints and capture rotated `Set-Cookie` headers. Doesn't depend on nlm internals — useful as a backup or if you'd rather not patch nlm at all. |
| **`bin/nlm-refresh-cookies`** | Drives headless Chrome via `nlm`'s own CDP code to extract a fresh cookie set. Only works if the local `~/.notebooklm-mcp-cli/chrome-profiles/default/` has a usable Google login (see *Limitations*). |

---

## Requirements

- Linux/macOS (tested on Ubuntu 24.04 as root, but should work for any user)
- `notebooklm-mcp-cli` installed via uv:
  ```bash
  uv tool install notebooklm-mcp-cli
  ```
- `crontab` available (for the hourly heartbeat)
- A valid initial cookie set — either:
  - run `nlm login` once on a machine with a browser, OR
  - export cookies from your browser to a JSON file and import with `nlm login --manual -f cookies.json`

---

## ติดตั้ง

```bash
git clone https://github.com/ifew/notebookllm-cli-auto-reauth.git
cd notebookllm-cli-auto-reauth
bash install.sh
```

installer จะ:

1. หา nlm บน PATH และตรวจสอบ uv venv
2. ติดตั้ง patcher ลง `~/.local/share/nlm-patches/`
3. รัน patcher (idempotent — รันกี่ครั้งก็ได้)
4. ติดตั้งสคริปต์ `nlm-keepalive`, `nlm-rotate-cookies`, `nlm-refresh-cookies` ลง `~/.local/bin/`
5. เพิ่ม cron `17 * * * * ~/.local/bin/nlm-keepalive`
6. รัน smoke test (`nlm login --check`)

ปรับปรุง schedule ของ cron ได้:
```bash
CRON_SCHEDULE="*/30 * * * *" bash install.sh   # ทุก 30 นาทีแทน
```

---

## ใช้งาน

### ครั้งแรก — login

ถ้า `nlm login --check` ขึ้น *Authentication Error* ก็ต้องมีของ initial cookies ก่อน:

**ทางที่ง่ายที่สุด** — Export cookies จาก browser ที่ login NotebookLM อยู่ (ใช้ extension เช่น *Cookie-Editor* → Export → JSON) แล้ว:
```bash
nlm login --manual -f notebookllm-cookies.json
```

**หรือ** บนเครื่องที่มี browser:
```bash
nlm login    # opens Chrome, logs in interactively
```

### ตรวจสอบว่าระบบทำงาน

```bash
# Run keepalive manually
~/.local/bin/nlm-keepalive

# Inspect log (one line per hourly tick)
tail -20 ~/.notebooklm-mcp-cli/keepalive.log

# Verify auth.json gets bumped after each API call
stat -c '%y' ~/.notebooklm-mcp-cli/auth.json
nlm login --check
stat -c '%y' ~/.notebooklm-mcp-cli/auth.json
# mtime should have advanced
```

### ดูว่า cookies ตัวไหน rotate

```bash
cp ~/.notebooklm-mcp-cli/auth.json /tmp/a.json
sleep 60
nlm login --check
diff <(jq -r '.cookies' /tmp/a.json) <(jq -r '.cookies' ~/.notebooklm-mcp-cli/auth.json)
```

ปกติจะเห็น `SIDCC`, `__Secure-1PSIDCC`, `__Secure-3PSIDCC` เปลี่ยนค่าเรื่อยๆ

---

## หลัง `uv tool upgrade`

`uv tool upgrade notebooklm-mcp-cli` จะลบ patch ออก ต้อง re-apply:

```bash
~/.local/share/nlm-patches/apply.py
# หรือรัน install.sh อีกครั้ง — เร็วและ idempotent
bash /path/to/repo/install.sh
```

อยากให้ทำอัตโนมัติ → wrap `uv tool upgrade` ใน function ที่ trigger patcher หลัง upgrade เสร็จ

---

## ถอนการติดตั้ง

```bash
bash uninstall.sh
```

ลบ cron, scripts, patcher — แต่**ไม่ลบ** auth state (`~/.notebooklm-mcp-cli/`) และ log
patch ใน venv ก็ยังอยู่ (ไม่มีผลข้างเคียง). ถ้าจะ revert จริงๆ:
```bash
uv tool install --reinstall notebooklm-mcp-cli
```

---

## ข้อจำกัด / Limitations

1. **Patch หาย เมื่อ `uv tool upgrade`** — ต้อง re-apply (ดู section ด้านบน)
2. **Chrome profile portability** — ถ้า cookies expire จนต้อง re-auth ใหม่จริงๆ (เช่น Google บังคับ MFA), `nlm-refresh-cookies` จะใช้ headless Chrome แต่ Chrome encrypt cookies ด้วย key ของ OS — copy profile ข้ามเครื่องจะ decrypt ไม่ได้ ทำให้ headless re-auth ไม่ work บนเครื่องที่ login ผ่าน browser ไม่ได้
3. **MFA / Security challenges** — ระบบ refresh นี้ทำงานบน `SAPISIDHASH` auth (cookie-based) ถ้า Google ตัดสินใจ require re-auth จริงๆ ทาง refresh path จะทำไม่ได้ ต้อง re-export cookies ด้วยมือ
4. **เครื่องที่รัน root + snap chromium** — sandbox patch ใส่ `--no-sandbox` ให้แล้ว แต่ snap chromium ถูก confine ห้าม access dir นอก `$HOME/snap/` — แนะนำ install Google Chrome deb แทน (snap → deb)

---

## วิธีการทำงาน (ลึก)

### Patch ใน `core/base.py`

เพิ่ม method `_persist_rotated_cookies()`:

```python
def _persist_rotated_cookies(self) -> None:
    client = self._client
    if client is None: return
    # snapshot jar → compare to self.cookies → write delta via save_tokens_to_cache
```

เรียกหลัง `response = client.post(...)` ใน `_call_rpc`:
```python
response = client.post(url, content=body)
self._persist_rotated_cookies()   # ← injected
```

ผล: ทุก API call ของ nlm (CLI command, MCP tool, library call) จะ persist rotated cookies → ไฟล์ `auth.json` และ `profiles/default/cookies.json` ตรงกับ in-memory state เสมอ → process ใหม่ที่ load ขึ้นมาก็ได้ค่าล่าสุด

### Patch ใน `utils/cdp.py`

```python
if hasattr(os, "geteuid") and os.geteuid() == 0:
    args.extend(["--no-sandbox", "--disable-dev-shm-usage"])
```

Chrome 60+ refuse to run as root ถ้าไม่มี `--no-sandbox` — ใส่ flag ให้อัตโนมัติเมื่อตรวจพบว่ารัน root

### Cron heartbeat

`17 * * * * nlm-keepalive` รัน `nlm login --check` ทุกชั่วโมง

แม้ MCP server หรือ CLI ไม่ได้ทำอะไรเลย, heartbeat hourly นี้จะยังคงรัน → patched client persist rotated cookies → session ไม่ขาด

---

## License

MIT
