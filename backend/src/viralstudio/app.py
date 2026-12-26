"""FastAPI application factory.

Run with:
    cd backend
    .venv/Scripts/uvicorn viralstudio.app:app --host 127.0.0.1 --port 8000

Hardening (local single-user tool):
  * CORS locked to the local Next.js origin (localhost:3000 / 127.0.0.1:3000).
  * Security headers on every response (nosniff, frame-deny, referrer, CSP).
  * slowapi rate limiting (limits declared per-route in api/routes.py via the
    shared limiter in api/limiter.py).
  * Swagger docs disabled - the API is only for our own UI.
  * No debug mode: no reload, no exception tracebacks leaking internals.
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi import Request
from fastapi.responses import Response

from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from .api.limiter import limiter
from .api import routes
from .manga.routes import router as manga_router
from .voice.routes import router as voice_router
from .voice.hf_login import router as hf_login_router
from .image_gen.routes import router as image_gen_router


def create_app() -> FastAPI:
    app = FastAPI(
        title="Viral Clip Studio",
        docs_url=None, redoc_url=None, openapi_url=None,  # docs off
    )
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    # --- CORS: local Next.js origin + the deployed Vercel panel.
    # Browsers treat http://127.0.0.1 as "potentially trustworthy", so the
    # https Vercel site can reach the loopback backend without mixed-
    # content blocking - but ONLY on the machine where the backend runs.
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=(
            r"https?://(localhost|127\.0\.0\.1):3000"
            r"|https://[a-z0-9-]+\.vercel\.app"
        ),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
        # The deployed panel is public; this server is private (loopback).
        # Chrome's Private Network Access needs the CORS layer itself to
        # answer PNA preflights, otherwise they 400.
        allow_private_network=True,
    )

    # --- Security headers on every response ---
    class SecurityHeaders(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            resp: Response = await call_next(request)
            resp.headers.setdefault("X-Content-Type-Options", "nosniff")
            resp.headers.setdefault("X-Frame-Options", "DENY")
            resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            resp.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data: blob:; "
                "media-src 'self' blob:; frame-ancestors 'none'",
            )
            return resp

    app.add_middleware(SecurityHeaders)

    # --- Private Network Access (PNA).
    # The deployed Vercel panel is a *public* origin (https://...vercel.app);
    # this server lives on the *private* loopback. Chrome blocks public->local
    # fetches unless the server declares it reachable: the PNA preflight
    # (OPTIONS carrying Access-Control-Request-Private-Network: true) must
    # be answered with Access-Control-Allow-Private-Network: true, and the
    # same header rides every CORS response. Plain local<->local requests
    # never see it - this is harmless to add everywhere.
    class PrivateNetworkAccess(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            resp: Response = await call_next(request)
            resp.headers.setdefault(
                "Access-Control-Allow-Private-Network", "true")
            return resp

    app.add_middleware(PrivateNetworkAccess)

    # --- CSRF guard: reject cross-origin state-changing requests ---
    # The session cookie is SameSite=Lax, which still rides cross-site
    # top-level form POSTs. An external page auto-submitting to
    # 127.0.0.1:8000/api/publish would carry the operator's cookie.
    # Any POST/PUT/DELETE from an Origin that is not the local Next.js
    # UI or the deployed Vercel panel is rejected. Requests with no
    # Origin header (curl, the scheduler) are local tooling and pass
    # through.
    import re as _re
    _ORIGIN_OK = _re.compile(
        r"^https?://(localhost|127\.0\.0\.1):3000"
        r"|^https?://(localhost|127\.0\.0\.1):8000$"
        r"|^https://[a-z0-9-]+\.vercel\.app$"
    )

    class CsrfGuard(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            if request.method in ("POST", "PUT", "DELETE", "PATCH"):
                origin = request.headers.get("Origin", "")
                if origin and not _ORIGIN_OK.match(origin):
                    return Response(
                        status_code=403,
                        content="Forbidden: cross-origin request rejected",
                    )
            return await call_next(request)

    app.add_middleware(CsrfGuard)

    # --- Routes ---
    app.include_router(routes.router)
    app.include_router(manga_router)
    app.include_router(voice_router)
    app.include_router(hf_login_router)
    app.include_router(image_gen_router)

    return app


app = create_app()
