from __future__ import annotations
import os
import json
import base64
import hmac
import hashlib
import secrets
import urllib.parse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

import httpx
import logging

from fastapi import FastAPI, Request, Query, Depends, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse, FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.state import (
    TOKENS,               # dict vacío — solo para imports legacy
    save_session,
    get_session,
    delete_session,
    get_access_token,
)
from app.api.gemelo import router as gemelo_router
from app.api.lti_keys import get_jwks
from app.api import lti
from app.api import admin as admin_api
from app.security import SESSION_SECRET, require_debug_enabled
from app.rate_limit import limiter
from app.services.quota import daily_quota
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

# ── Capa Postgres (Fase 3: integración manual, scheduler OFF) ─────────────────
from sqlalchemy import text
from app.db.session import engine
from app.services.brightspace_client import BrightspaceClient, get_brightspace_client
from app.services.sync_service import SyncService
from app.services.gemelo_db_service import build_course_overview_from_db

logger = logging.getLogger("uvicorn.error")

# ──────────────────────────────────────────────────────────────────────────────
# Sentry (error tracking) — opcional: solo se activa si SENTRY_DSN está definido
# en el entorno. Sin DSN la app funciona exactamente igual que antes.
# ──────────────────────────────────────────────────────────────────────────────
_SENTRY_DSN = settings.sentry_dsn.strip()
if _SENTRY_DSN:
    try:
        import sentry_sdk

        sentry_sdk.init(
            dsn=_SENTRY_DSN,
            environment=settings.sentry_environment,
            release=settings.sentry_release or None,
            # Muestreo bajo de performance para no inflar la cuota gratuita
            traces_sample_rate=float(settings.sentry_traces_sample_rate),
            # Nunca enviar PII (emails, cookies, headers de auth) a Sentry
            send_default_pii=False,
        )
        logger.info(
            "Sentry inicializado (environment=%s)",
            settings.sentry_environment,
        )
    except Exception as _sentry_err:  # sdk no instalado o DSN inválido
        logger.warning("Sentry no pudo inicializarse: %s", str(_sentry_err)[:200])

# ──────────────────────────────────────────────────────────────────────────────
# App
# ──────────────────────────────────────────────────────────────────────────────
async def _startup_usage_tables():
    """Verifica que existan las tablas de uso/sesiones (las crea Alembic).
    Best-effort — un fallo aquí no tumba la app."""
    try:
        from app.services.usage_tracking import check_tables
        await asyncio.to_thread(check_tables)
    except Exception as e:
        logger.warning("startup usage tables falló: %s", str(e)[:200])


async def _shutdown_http_client():
    """Cierra el cliente HTTP compartido y vacía la cola de sesiones."""
    from app.services.brightspace_client import close_http_client
    from app.services import session_store_db
    await close_http_client()
    await asyncio.to_thread(session_store_db.flush)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Reemplaza los antiguos @app.on_event("startup"/"shutdown") con el
    mismo orden y semántica: startup → app sirviendo → shutdown."""
    await _startup_usage_tables()
    # Retención diaria de datos (una vez al día entre todas las tareas).
    from app.services.retention import retention_loop
    retention_task = asyncio.create_task(retention_loop())
    yield
    retention_task.cancel()
    await _shutdown_http_client()


app = FastAPI(title="Gemelo Digital - Backend", lifespan=lifespan)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.include_router(lti.router)
app.include_router(gemelo_router)
app.include_router(admin_api.router)

# ──────────────────────────────────────────────────────────────────────────────
# CORS
# ──────────────────────────────────────────────────────────────────────────────
from app.web_security import CsrfOriginMiddleware, allowed_origins

# Orígenes EXACTOS (antes: cualquier *.cesa.edu.co y cualquier localhost con
# credenciales). Ver app/web_security.py.
ALLOWED_ORIGINS = allowed_origins(settings.frontend_base_url, settings.tool_base_url, settings.cors_extra_origins)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    # Solo lo que la API realmente usa (GET/POST/PUT + preflight); antes era "*".
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request as StarletteRequest
from starlette.responses import Response as StarletteResponse

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """
    Añade headers de seguridad y permite que Brightspace embeba la herramienta en iframe.
    """
    async def dispatch(self, request: StarletteRequest, call_next):
        response: StarletteResponse = await call_next(request)
        # Permitir embedding desde Brightspace CESA
        response.headers["Content-Security-Policy"] = (
            "frame-ancestors 'self' https://cesa.brightspace.com https://*.brightspace.com"
        )
        # Quitar X-Frame-Options si lo pone uvicorn/starlette por defecto
        try:
            del response.headers["X-Frame-Options"]
        except KeyError:
            pass
        # Evita filtrar URLs con ?sid= (descargas/avatares) vía header Referer
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

app.add_middleware(SecurityHeadersMiddleware)


app.add_middleware(CsrfOriginMiddleware, allowed=ALLOWED_ORIGINS)


class AccessLogMiddleware(BaseHTTPMiddleware):
    """Registra quién consultó datos de qué curso/estudiante (Ley 1581).
    Solo rutas que sirven datos personales (app/services/access_log.py);
    la escritura es asíncrona y nunca afecta la respuesta."""
    async def dispatch(self, request: StarletteRequest, call_next):
        response = await call_next(request)
        if request.method in ("GET", "POST"):
            from app.services import access_log
            hit = access_log.match(request.url.path)
            if hit:
                try:
                    from app.api.gemelo_admin import _session_from_request
                    sess = _session_from_request(request) or {}
                except Exception:  # noqa: BLE001
                    sess = {}
                action, ou, uid = hit
                access_log.record(
                    user_id=str(sess.get("user_id") or "") or None,
                    user_role=sess.get("role") or None,
                    action=action, org_unit_id=ou, student_id=uid,
                    path=request.url.path, status=response.status_code,
                )
        return response

app.add_middleware(AccessLogMiddleware)


class UserBlockMiddleware(BaseHTTPMiddleware):
    """Usuario bloqueado o suspendido CON la sesión abierta: se cierra su
    sesión en la siguiente petición (401 cuenta_bloqueada; el frontend vuelve
    al inicio de sesión y muestra el aviso)."""
    _SKIP = ("/auth/", "/health", "/lti/", "/.well-known/")

    async def dispatch(self, request: StarletteRequest, call_next):
        path = request.url.path
        if not path.startswith(self._SKIP):
            auth = request.headers.get("authorization", "")
            sid = auth[7:].strip() if auth.startswith("Bearer ") else request.cookies.get("gemelo_session_id")
            if sid:
                import asyncio as _asyncio
                from app.state import delete_session, get_session
                from app.services.user_access import block_status
                sess = await _asyncio.to_thread(get_session, sid)
                uid = str((sess or {}).get("user_id") or "")
                blocked = await _asyncio.to_thread(block_status, uid) if uid else None
                if blocked:
                    await _asyncio.to_thread(delete_session, sid)
                    until = blocked.get("until")
                    from fastapi.responses import JSONResponse as _JSONResponse
                    return _JSONResponse(status_code=401, content={
                        "error": "cuenta_bloqueada",
                        "status": blocked.get("status"),
                        "until": until.isoformat() + "Z" if until else None,
                    })
        return await call_next(request)

app.add_middleware(UserBlockMiddleware)

# Request-id (último add = middleware más externo): cabecera X-Request-ID en
# cada respuesta y prefijo [rid=...] en los logs de la app.
from app.request_id import RequestIdMiddleware, install_log_filter
from app.token_refresh import TokenRefreshMiddleware
# Renueva el access_token de Brightspace antes del handler (sesiones inactivas
# > 1 h ya no obligan a re-loguearse si hay refresh_token).
app.add_middleware(TokenRefreshMiddleware)
app.add_middleware(RequestIdMiddleware)
install_log_filter("uvicorn.error")


# ──────────────────────────────────────────────────────────────────────────────
# Config OAuth/Brightspace compartida y routers extraidos (app/api/)
# ──────────────────────────────────────────────────────────────────────────────
from app.api.deps import (  # noqa: E402
    BRIGHTSPACE_BASE_URL, LP_VERSION, LE_VERSION,
    CLIENT_ID, CLIENT_SECRET, REDIRECT_URI, _get_session_id,
    _require_token_from_request,
)
from app.api.auth_routes import router as auth_router  # noqa: E402
from app.api.brightspace_proxy import router as brightspace_proxy_router  # noqa: E402

app.include_router(auth_router)
app.include_router(brightspace_proxy_router)

# ──────────────────────────────────────────────────────────────────────────────
# Static frontend
# ──────────────────────────────────────────────────────────────────────────────
FRONTEND_DIST = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "frontend_dist")
)
if os.path.isdir(FRONTEND_DIST):
    assets_dir = os.path.join(FRONTEND_DIST, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")


# ──────────────────────────────────────────────────────────────────────────────
# Health / Debug
# ──────────────────────────────────────────────────────────────────────────────
@app.get("/health")
def health():
    # Liveness superficial (lo usa el load balancer). Chequeos profundos en /health/deep
    return {"status": "ok", "ts": datetime.now(timezone.utc).isoformat()}


@app.get("/health/deep")
async def health_deep():
    """
    Readiness profundo: valida conectividad a Postgres y Brightspace.
    No usar como health check del ALB (una caída de Brightspace tumbaría el servicio).
    """
    import time as _t

    checks: dict[str, dict] = {}

    def _db_ping():
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    t0 = _t.monotonic()
    try:
        await asyncio.wait_for(asyncio.to_thread(_db_ping), timeout=5.0)
        checks["postgres"] = {"ok": True, "ms": round((_t.monotonic() - t0) * 1000)}
    except Exception as e:
        logger.warning("health/deep: postgres falló: %s", e)
        checks["postgres"] = {"ok": False, "ms": round((_t.monotonic() - t0) * 1000)}

    t0 = _t.monotonic()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(f"{BRIGHTSPACE_BASE_URL}/d2l/api/versions/")
        checks["brightspace"] = {
            "ok": r.status_code < 500,
            "status": r.status_code,
            "ms": round((_t.monotonic() - t0) * 1000),
        }
    except Exception as e:
        logger.warning("health/deep: brightspace falló: %s", e)
        checks["brightspace"] = {"ok": False, "ms": round((_t.monotonic() - t0) * 1000)}

    all_ok = all(c.get("ok") for c in checks.values())
    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={
            "status": "ok" if all_ok else "degraded",
            "checks": checks,
            "ts": datetime.now(timezone.utc).isoformat(),
        },
    )


@app.get("/debug/runtime", dependencies=[Depends(require_debug_enabled)])
def debug_runtime():
    from app.state import SESSION_STORE
    return {
        "brightspace_base_url": BRIGHTSPACE_BASE_URL,
        "lp_version":  LP_VERSION,
        "le_version":  LE_VERSION,
        "active_sessions": len(SESSION_STORE),
        "has_client_id": bool(CLIENT_ID),
        "has_client_secret": bool(CLIENT_SECRET),
        "redirect_uri": REDIRECT_URI,
    }


@app.get("/debug/tokens", dependencies=[Depends(require_debug_enabled)])
def debug_tokens(request: Request):
    """Solo para debugging — nunca exponer en producción info sensible."""
    sid = _get_session_id(request)
    from app.state import get_session as _gs
    s = _gs(sid) if sid else None
    return {
        "has_session_cookie": bool(sid),
        "session_valid": bool(s),
        "user_id":   s.get("user_id")    if s else None,
        "user_name": s.get("user_name")  if s else None,
        "scope":     s.get("scope")      if s else None,
    }


# ──────────────────────────────────────────────────────────────────────────────
# Postgres: conectividad, sync manual, read-path DB (Fase 3 — scheduler OFF)
# ──────────────────────────────────────────────────────────────────────────────
@app.get("/debug/db", dependencies=[Depends(require_debug_enabled)])
def debug_db():
    """Ping de conectividad a Postgres."""
    with engine.connect() as conn:
        result = conn.execute(text("SELECT 1")).scalar()
    return {"db_ok": result == 1}


@app.post("/debug/sync/classlist/{orgUnitId}", dependencies=[Depends(require_debug_enabled)])
async def debug_sync_classlist(
    orgUnitId: int,
    bs: BrightspaceClient = Depends(get_brightspace_client),
):
    """Sync manual de classlist (estudiantes + enrollments). Requiere sesión activa."""
    svc = SyncService(bs)
    return await svc.sync_classlist(orgUnitId)


@app.post("/debug/sync/master/{orgUnitId}", dependencies=[Depends(require_debug_enabled)])
async def debug_sync_master(
    orgUnitId: int,
    bs: BrightspaceClient = Depends(get_brightspace_client),
):
    """Sync completo del curso. Requiere sesión activa."""
    svc = SyncService(bs)
    return await svc.sync_master(orgUnitId)


@app.post("/debug/sync/student-metrics/{orgUnitId}", dependencies=[Depends(require_debug_enabled)])
async def debug_sync_student_metrics(
    orgUnitId: int,
    bs: BrightspaceClient = Depends(get_brightspace_client),
):
    """Calcula y persiste snapshots de métricas por estudiante. Requiere sesión activa."""
    svc = SyncService(bs)
    return await svc.sync_student_metric_snapshots(orgUnitId)


@app.get("/debug/course/{orgUnitId}/overview-db", dependencies=[Depends(require_debug_enabled)])
async def debug_overview_db(orgUnitId: int):
    """Overview del curso leído directamente de Postgres (L2 read-path DB-first)."""
    return await build_course_overview_from_db(orgUnitId)


# ──────────────────────────────────────────────────────────────────────────────
# JWKS (LTI)
# ──────────────────────────────────────────────────────────────────────────────
@app.get("/.well-known/jwks.json")
def well_known_jwks():
    return get_jwks()


# ──────────────────────────────────────────────────────────────────────────────
# Error handler
# ──────────────────────────────────────────────────────────────────────────────
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    # El detalle va solo al log; al cliente, un mensaje genérico + request-id
    # para poder ubicar el error en CloudWatch/Sentry.
    rid = getattr(request.state, "request_id", None) or "-"
    logger.exception("Unhandled exception: %s", exc)
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "requestId": rid},
        headers={"X-Request-ID": rid},
    )

# ──────────────────────────────────────────────────────────────────────────────
# ElevenLabs Speech Endpoints
# ──────────────────────────────────────────────────────────────────────────────
ELEVENLABS_API_KEY = settings.elevenlabs_api_key
ELEVENLABS_BASE    = "https://api.elevenlabs.io/v1"

# Voz neural en español latinoamericano — Valentina (multilingual)
# Se puede sobreescribir con variable de entorno ELEVENLABS_VOICE_ID
ELEVENLABS_VOICE_ID = settings.elevenlabs_voice_id
ELEVENLABS_MODEL    = settings.elevenlabs_model


@app.post("/speech/tts")
@limiter.limit("30/minute")
async def speech_tts(request: Request, _quota: None = Depends(daily_quota("voz_tts"))):
    """
    Convierte texto a audio usando ElevenLabs TTS.
    Body: { "text": "...", "voice_id": "..." (opcional) }
    Retorna: audio/mpeg (MP3)
    """
    # Solo usuarios autenticados: cada llamada consume créditos de ElevenLabs
    _tok, _autherr = _require_token_from_request(request)
    if _autherr:
        return _autherr
    if not ELEVENLABS_API_KEY:
        return JSONResponse(status_code=503, content={"error": "ElevenLabs no configurado"})

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "Body inválido"})

    text     = (body.get("text") or "").strip()
    # La voz es siempre la configurada: un voice_id del cliente iba directo a
    # la ruta de la URL de ElevenLabs con la key del servidor.
    voice_id = ELEVENLABS_VOICE_ID

    if not text:
        return JSONResponse(status_code=400, content={"error": "Falta el texto"})

    # Límite de caracteres por petición
    text = text[:3000]

    payload = {
        "text":             text,
        "model_id":         ELEVENLABS_MODEL,
        "voice_settings":   {
            "stability":        0.50,
            "similarity_boost": 0.80,
            "style":            0.20,
            "use_speaker_boost": True,
        },
    }

    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{ELEVENLABS_BASE}/text-to-speech/{voice_id}",
            headers={
                "xi-api-key":   ELEVENLABS_API_KEY,
                "Content-Type": "application/json",
                "Accept":       "audio/mpeg",
            },
            json=payload,
        )

    if r.status_code != 200:
        return JSONResponse(
            status_code=r.status_code,
            content={"error": "ElevenLabs TTS error", "detail": r.text[:300]},
        )

    from fastapi.responses import Response as FastResponse
    return FastResponse(
        content=r.content,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/speech/stt")
@limiter.limit("30/minute")
async def speech_stt(request: Request, _quota: None = Depends(daily_quota("voz_stt"))):
    """
    Convierte audio a texto usando ElevenLabs STT.
    Body: multipart/form-data con campo "audio" (WebM/WAV/MP3)
    Retorna: { "text": "..." }
    """
    _tok, _autherr = _require_token_from_request(request)
    if _autherr:
        return _autherr
    if not ELEVENLABS_API_KEY:
        return JSONResponse(status_code=503, content={"error": "ElevenLabs no configurado"})

    # Tope de tamaño antes de leer el audio a memoria.
    STT_MAX_BYTES = 5 * 1024 * 1024
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > STT_MAX_BYTES:
        return JSONResponse(status_code=413, content={"error": "El audio es demasiado grande (máx. 5 MB)"})
    try:
        form   = await request.form()
        audio  = form.get("audio")
        if audio is None:
            return JSONResponse(status_code=400, content={"error": "Falta el campo audio"})
        audio_bytes = await audio.read(STT_MAX_BYTES + 1)
        if len(audio_bytes) > STT_MAX_BYTES:
            return JSONResponse(status_code=413, content={"error": "El audio es demasiado grande (máx. 5 MB)"})
        filename    = getattr(audio, "filename", "audio.webm") or "audio.webm"
    except Exception as e:
        logger.warning("speech/stt: no se pudo leer el audio: %s", e)
        return JSONResponse(status_code=400, content={"error": "No se pudo leer el audio"})

    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            f"{ELEVENLABS_BASE}/speech-to-text",
            headers={"xi-api-key": ELEVENLABS_API_KEY},
            files={"file": (filename, audio_bytes, "audio/webm")},
            data={"model_id": "scribe_v1", "language_code": "es"},
        )

    if r.status_code != 200:
        return JSONResponse(
            status_code=r.status_code,
            content={"error": "ElevenLabs STT error", "detail": r.text[:300]},
        )

    result = r.json()
    text   = result.get("text") or result.get("transcript") or ""
    return JSONResponse({"text": text.strip()})


@app.get("/speech/voices")
async def speech_voices(request: Request):
    """Lista las voces disponibles en ElevenLabs (para selección futura)."""
    _tok, _autherr = _require_token_from_request(request)
    if _autherr:
        return _autherr
    if not ELEVENLABS_API_KEY:
        return JSONResponse(status_code=503, content={"error": "ElevenLabs no configurado"})

    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(
            f"{ELEVENLABS_BASE}/voices",
            headers={"xi-api-key": ELEVENLABS_API_KEY},
        )

    if r.status_code != 200:
        return JSONResponse(status_code=r.status_code, content={"error": r.text[:200]})

    voices = r.json().get("voices") or []
    return {"voices": [{"id": v["voice_id"], "name": v["name"]} for v in voices]}

# ──────────────────────────────────────────────────────────────────────────────
# SPA fallback
# ──────────────────────────────────────────────────────────────────────────────
if os.path.isdir(FRONTEND_DIST):
    @app.get("/")
    def serve_index():
        index = os.path.join(FRONTEND_DIST, "index.html")
        return FileResponse(index) if os.path.exists(index) else JSONResponse({"status": "no index.html"})

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        index = os.path.join(FRONTEND_DIST, "index.html")
        return FileResponse(index) if os.path.exists(index) else JSONResponse({"status": "no index.html"})