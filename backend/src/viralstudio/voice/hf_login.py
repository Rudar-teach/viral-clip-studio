"""Loopback-only browser page for saving a Hugging Face Read token.

The token is validated against Hugging Face, confirmed to have access to the
gated `ai4bharat/indic-parler-tts` model, and written only to the local
Hugging Face token cache. It is never logged, returned, or sent to Vercel.
"""
from __future__ import annotations

import os
import stat
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

LOGIN_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Connect Hugging Face · Viral Clip Studio</title>
  <style>
    :root { color-scheme: dark; }
    body { margin: 0; min-height: 100vh; display: grid; place-items: center;
      background: #0C0E13; color: #EDF0F5; font: 15px/1.5 system-ui, sans-serif; }
    main { width: min(520px, calc(100vw - 32px)); padding: 28px; border: 1px solid #2A3140;
      border-radius: 8px; background: #141821; }
    h1 { margin: 0 0 8px; font-size: 22px; }
    p { color: #98A1B1; }
    label { display: block; margin: 18px 0 6px; font-weight: 600; }
    input { width: 100%; box-sizing: border-box; padding: 10px 12px; border: 1px solid #2A3140;
      border-radius: 4px; background: #0C0E13; color: #EDF0F5; font: inherit; }
    button { margin-top: 16px; width: 100%; padding: 10px 14px; border: 1px solid #FF6A2B;
      border-radius: 4px; background: #FF6A2B22; color: #EDF0F5; font: inherit; font-weight: 600;
      cursor: pointer; }
    button:disabled { opacity: .5; cursor: default; }
    pre { white-space: pre-wrap; word-break: break-word; padding: 12px; border-radius: 4px;
      background: #0C0E13; border: 1px solid #2A3140; font-size: 13px; }
    .ok { color: #33D17A; }
    .err { color: #FF5C57; }
    code { color: #35D5E8; }
    a { color: #35D5E8; }
  </style>
</head>
<body>
  <main>
    <h1>Connect Hugging Face</h1>
    <p>This loopback page saves your Hugging Face <strong>Read</strong> token on this computer only, so the local voice worker can download <code>ai4bharat/indic-parler-tts</code>. Nothing is sent to Vercel or any third party.</p>
    <p>1. <a href="https://huggingface.co/ai4bharat/indic-parler-tts" target="_blank" rel="noopener">Accept the model terms</a> &nbsp; 2. <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noopener">Create a Read token</a></p>
    <form id="form">
      <label for="token">Hugging Face Read token</label>
      <input id="token" type="password" autocomplete="off" spellcheck="false" placeholder="hf_..." required>
      <button id="submit" type="submit">Verify and save locally</button>
    </form>
    <pre id="result" hidden></pre>
  </main>
  <script>
    const form = document.getElementById('form');
    const result = document.getElementById('result');
    const submit = document.getElementById('submit');
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      submit.disabled = true;
      result.hidden = false;
      result.className = '';
      result.textContent = 'Verifying token with Hugging Face...';
      try {
        const res = await fetch('/hf-login', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({token: document.getElementById('token').value.trim()}),
        });
        const body = await res.json();
        result.className = res.ok ? 'ok' : 'err';
        result.textContent = res.ok
          ? `Connected as ${body.user}. Model access verified. You can now close this page and return to Viral Clip Studio.`
          : (body.detail || 'Could not verify that token.');
        if (res.ok) document.getElementById('token').value = '';
      } catch (err) {
        result.className = 'err';
        result.textContent = String(err);
      } finally {
        submit.disabled = false;
      }
    });
  </script>
</body>
</html>
"""

router = APIRouter()
_token_lock = threading.Lock()
MODEL_ID = 'ai4bharat/indic-parler-tts'


def _token_path() -> Path:
    from huggingface_hub import constants
    return Path(constants.HF_TOKEN_PATH)


def _client_host(request: Request) -> str:
    return (request.client.host if request.client else '') or ''


def _is_loopback(request: Request) -> bool:
    return _client_host(request) in ('127.0.0.1', '::1', 'localhost')


@router.get('/hf-login', response_class=HTMLResponse)
def page(request: Request) -> HTMLResponse:
    if not _is_loopback(request):
        raise HTTPException(403, 'This page is available only on this computer')
    return HTMLResponse(LOGIN_PAGE)


@router.post('/hf-login')
def save_token(request: Request, body: dict | None = None) -> dict:
    """Validate a Read token and save it to this PC's Hugging Face cache."""
    if not _is_loopback(request):
        raise HTTPException(403, 'This page is available only on this computer')
    token = str((body or {}).get('token') or '').strip()
    if not token or len(token) > 500:
        raise HTTPException(400, 'Enter a valid Hugging Face Read token')
    try:
        from huggingface_hub import HfApi, hf_hub_download
    except ImportError as exc:
        raise HTTPException(500, f'Hugging Face client is not installed: {exc}') from exc
    try:
        api = HfApi(token=token)
        user = api.whoami().get('name') or 'Hugging Face user'
        # Confirm that the token itself can actually read gated model files.
        hf_hub_download(MODEL_ID, 'config.json', token=token)
    except Exception as exc:
        message = str(exc)
        if '401' in message or 'Invalid' in message or 'Unauthorized' in message:
            raise HTTPException(400, 'Hugging Face rejected this token. Create a new Read token and try again.') from exc
        if 'gated' in message.lower() or '403' in message:
            raise HTTPException(400, 'Accept the model terms at https://huggingface.co/ai4bharat/indic-parler-tts first.') from exc
        raise HTTPException(400, f'Could not verify Hugging Face access: {message[:300]}') from exc
    with _token_lock:
        path = _token_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f'.token.{os.getpid()}.tmp')
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, token.encode('utf-8'))
        finally:
            os.close(fd)
        if os.name == 'nt':
            os.chmod(tmp, stat.S_IREAD | stat.S_IWRITE)
        os.replace(tmp, path)
    return {'ok': True, 'user': user, 'model': MODEL_ID}
