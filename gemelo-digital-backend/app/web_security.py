"""Orígenes permitidos (CORS) y protección CSRF por origen.

La cookie de sesión es SameSite=None (necesario para el iframe de
Brightspace), así que otra web podía hacer POST/PUT con ella: el navegador no
pide preflight si el body no lleva Content-Type. Las peticiones que cambian
datos y se autentican SOLO con la cookie (sin Bearer, que otra web no puede
poner) deben venir de un origen permitido.
"""
from __future__ import annotations

import logging
from typing import Iterable, List, Optional
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

logger = logging.getLogger("uvicorn.error")

SESSION_COOKIE = "gemelo_session_id"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# El lanzamiento LTI es un POST desde Brightspace (otro origen) y no usa la
# cookie de sesión para autorizar.
CSRF_EXEMPT_PREFIXES = ("/lti/",)


def origin_of(url: Optional[str]) -> str:
    """"https://gemelo.cesa.edu.co/ruta" → "https://gemelo.cesa.edu.co"."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return ""
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme and parts.netloc else ""


def allowed_origins(frontend_base_url: Optional[str], tool_base_url: Optional[str], extra: str = "") -> List[str]:
    """Orígenes EXACTOS: el frontend publicado, la propia API (SPA servida por
    el backend) y los extra (coma). En local FRONTEND_BASE_URL es
    http://localhost:5173."""
    candidates: Iterable[str] = (
        origin_of(frontend_base_url),
        origin_of(tool_base_url),
        *(origin_of(x) for x in (extra or "").split(",")),
    )
    return sorted({o for o in candidates if o})


class CsrfOriginMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, allowed: Iterable[str]):
        super().__init__(app)
        self.allowed = frozenset(allowed)

    async def dispatch(self, request: Request, call_next):
        if (
            request.method in UNSAFE_METHODS
            and not request.url.path.startswith(CSRF_EXEMPT_PREFIXES)
            and not request.headers.get("authorization", "").startswith("Bearer ")
            and request.cookies.get(SESSION_COOKIE)
        ):
            origin = origin_of(request.headers.get("origin")) or origin_of(request.headers.get("referer"))
            if origin not in self.allowed:
                logger.warning("CSRF: %s %s rechazado (origen=%r)", request.method, request.url.path, origin)
                return JSONResponse(status_code=403, content={"error": "Origen no permitido"})
        return await call_next(request)
