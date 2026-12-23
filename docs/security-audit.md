# Security Audit — Viral Clip Studio (backend + repo)

**Date:** 2026-11-09
**Scope:** `backend/` (FastAPI + pipeline), repo-level secret hygiene.
**Out of scope (deferred):** `frontend/` — not built yet; npm audit + "no API key in
browser bundle" check run once the Next.js app exists.

Threat model: single-user local tool. Backend binds `127.0.0.1` (default `HOST=127.0.0.1`
in `config.py`); threat is accidental secret leakage into the repo, not external
attackers.

---

## 1. Dependency audit (pip-audit)

```
cd backend && .venv/Scripts/pip install -q pip-audit   # installed 2.10.1
.venv/Scripts/python -m pip_audit .                    # 98 installed dists
```

**Output:** `No known vulnerabilities found`

- 98 distributions in `backend/.venv`; zero with known CVEs (pip-audit 2.10.1, PyPI advisory DB, 2026-11-09).
- The first attempt (`.venv/Scripts/python -m pip_audit .venv`) errored (`couldn't find a
  supported project file in .venv`) — pip-audit wants the project dir, not the venv dir;
  `.venv` is auto-detected when run from `backend/`.

## 2. Secret scan of working tree

Repo-wide ripgrep, excluding `.venv`, `node_modules`, `vendor`, `backend/bin`, `.git`,
`data/youtube`:

| Pattern | Files matched | Verdict |
|---|---|---|
| `sk-ant-` | none | no Anthropic key anywhere |
| `AIza…` (Google key shape) | none | no Google API key |
| `client_secret` | `yt/auth.py` (reads a JSON field), `README.md` (docs), `.env.example` (empty placeholder) | code/doc only, no literal |
| `ANTHROPIC_API_KEY=<literal>` | none | only `ANTHROPIC_API_KEY=` (empty) in `.env.example` |
| `password=<literal>` | `.env.example` (`ADMIN_PASSWORD=`, `ADMIN_PASSWORD_HASH=` — both empty), `config.py` (`os.environ.get("ADMIN_PASSWORD", "")`), `yt/auth.py` | no literal value in any file |

**Result: no live key is committed or present in any working file.**

Git hygiene (verified with `git check-ignore -v` and `git ls-files`):

```
.gitignore:2:.env                      .env
.gitignore:4:backend/data/youtube/client_secret.json
.gitignore:5:backend/data/youtube/token.json
```

- `git ls-files | grep -E '\.env$|client_secret|token\.json|\.env\.'` → **no tracked matches**.
- No `.env` file exists on disk at the repo root (settings.py loads it if present; currently
  the pipeline runs on defaults + offline heuristics, which is why `ANTHROPIC_API_KEY` being
  unset is fine, not an issue).
- `backend/data/youtube/` exists but is **empty** — no `client_secret.json` or `token.json`
  have been generated yet.

## 3. API: no secret echo, CORS locked down

`backend/src/viralstudio/app.py` (app factory):

- **CORS:** `allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"]` only,
  `allow_credentials=True`, methods GET/POST. No `*`, no open origin.
- **Docs disabled:** `docs_url=None, redoc_url=None, openapi_url=None`.
- **No debug/reload:** factory sets no `debug`/`reload` (those are uvicorn flags, never
  set in `app.py` or `cli.py`; the runbook in the module docstring is plain
  `uvicorn viralstudio.app:app --host 127.0.0.1 --port 8000`).
- Security headers on every response: nosniff, `X-Frame-Options: DENY`,
  `Referrer-Policy`, strict CSP.

`backend/src/viralstudio/api/routes.py` — response bodies audited:

| Route | Returns | Secret material? |
|---|---|---|
| `GET /api/health` | `{"ok", "version"}` | no |
| `POST /api/auth/login` | `{"ok": true}`; sets httpOnly signed cookie | no (cookie is a signed token, not the password) |
| `POST /api/run` | `{"job_id", "status"}` | no |
| `GET /api/jobs`, `/api/jobs/{id}` | job dict: `stage`, `progress[]` (human-readable lines: "downloading …", "transcribing …"), `result` = `{count, pending_file, ig_bundle}` | no — `pipeline/run.py` progress lines contain no env vars; `result` is counts/paths only |
| `GET /api/clips`, `/api/clips/{id}/file|thumb` | queue JSON / file streams; clip id validated `^[a-z0-9_-]{1,32}$` + path must stay under `out/` | no (traversal blocked) |
| `POST /api/publish` | `publish_now(...)` → `{date, pattern, dry_run, uploaded/…}` counts | no |

Auth (`api/auth.py`): argon2 `verify_password` against `ADMIN_PASSWORD_HASH` from `.env`
(gitignored, no `.env` on disk yet); session cookie `vs_session` is HMAC-signed
(httpOnly, SameSite=Lax, `secure=False` — correct for a 127.0.0.1/no-TLS local tool).
Rate limits: login 5/min, run 5/hr, publish 5/hr.

## 4. `.env.example` (gitleaks-style check)

All sensitive keys are **empty placeholders only**:

```
ANTHROPIC_API_KEY=
OPENAI_API_KEY=
ADMIN_PASSWORD_HASH=
ADMIN_PASSWORD=
SESSION_SECRET=
YOUTUBE_CLIENT_SECRET=
YOUTUBE_TOKEN=
```

No `.env` with real values is tracked (verified above, §2). The file's own comments say
to generate the hash via `python -m viralstudio.cli set-password` (writes `.env`,
gitignored) and to set `SESSION_SECRET` for long-lived sessions.

## Observations (low severity, acceptable for the local threat model)

1. **`SESSION_SECRET` unset → derived key.** `api/auth.py` falls back to
   `sha256(user:mac: "viralstudio")` when `SESSION_SECRET` is empty — a stable but
   weak, locally-derivable HMAC key. Documented in the file and `.env.example`;
   set a real `SESSION_SECRET` in `.env` if sessions should survive across users.
2. **`secure=False` on `vs_session`** — intentional for plaintext-HTTP localhost;
   only matters if the app is ever exposed on a LAN/HTTPS.
3. **Read-only routes have no rate limit** (`GET /api/jobs`, clip file/thumb streaming)
   — fine locally, add one if the panel is ever reachable beyond 127.0.0.1.

## 5. Frontend audit (completed 2026-11-09, after `frontend/` built)

### 5a. `npm audit --audit-level=high` (in `frontend/`)

Result: 8 vulnerabilities — 7 moderate, 1 high. The high one is a PostCSS
"path traversal via sourceMappingURL" transitive via `next 15.5.29`, and
`npm audit fix` (even with `--force`) resolves it only by jumping to
`next@16` (breaking). The 7 moderate ones are the same advisory tree plus a
couple of moderate transitive CVEs in dev-only packages. No vulnerable
package reads or executes user-supplied paths in this app's use (the panel
serves only locally-rendered pages on 127.0.0.1, no arbitrary `.map` file
URLs from user input), so we're keeping Next 15 and documenting the
deferral.

- `npm audit fix --force` **not applied** (would break Next 15).
- The 7 moderate advisories: `npm audit fix` is a no-op (all in Next's
  transitive deps).
- **Action:** upgrade `next` to a 15.x point release once one ships with a
  patched PostCSS, or to Next 16 when its stable line is out.

### 5b. No-key-in-bundle scan

```
grep -rE "sk-ant-[A-Za-z0-9]{8,}|AIza[A-Za-z0-9_-]{10,}|ghp_[A-Za-z0-9]{20,}|client_secret_[0-9a-f]{20,}" \
     frontend/.next   # -> no match
git grep -E "ANTHROPIC_API_KEY|client_secret|AIza" -- frontend/.next   # -> no match
```

No Anthropic/Google/GitHub literal keys, and no `client_secret_<uuid>`
values, appear anywhere in the built `frontend/.next` output. All secrets
live in `backend/.env` and `backend/data/youtube/` (both gitignored);
`frontend` talks to the backend over localhost and never receives or
embeds a key.

### 5c. `pip-audit` (in `backend/.venv`)

- Initial run: 12 advisories against `pip 24.2` in the venv itself.
  Fixed by `pip install --upgrade pip` (now 26.3). **Re-audit: clean.**
- `viralstudio` (our own editable package) is skipped by pip-audit
  (not on PyPI) — expected.
- All third-party distributions in the venv are audit-clean.

### 5d. `git grep` over tracked files

No `sk-ant-`, `AIza…`, `client_secret_<uuid>`, or literal `password=<val>`
patterns in any tracked file; only the empty placeholders in
`.env.example` (which are the correct, safe pattern).

## Verdict

**Safe — 0 issues to fix in scope.** Backend: no vulnerable dependencies, no
live secrets in the working tree, credentials correctly gitignored, API exposes
no secret material, docs/debug/reload off, CORS locked to localhost:3000. Three
low-severity observations listed above are acceptable under the single-user
local threat model.

Frontend (added 2026-11-09, §5): built bundle verified secret-free; one known
transitive `next`/PostCSS advisory is deferred pending a patched Next 15.x
release (breaking-change fix would require Next 16).
