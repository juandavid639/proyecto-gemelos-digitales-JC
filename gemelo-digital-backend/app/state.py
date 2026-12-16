# app/state.py
"""
Store de sesiones por usuario.
 
Reemplaza el antiguo dict TOKENS global (compartido entre todos los browsers)
por un store keyed por session_id. Cada usuario tiene su propio token de Brightspace.
 
Estructura:
  SESSION_STORE[session_id] = {
      "access_token":  str,
      "refresh_token": str | None,
      "expires_at":    float (epoch),   # calculado al recibir expires_in
      "user_id":       str | None,      # sub del whoami de Brightspace
      "user_name":     str | None,
      "user_email":    str | None,
      "iat":           float,           # timestamp de creación de la sesión
  }
 
Compatibilidad hacia atrás:
  TOKENS sigue exportado para que el código legacy no falle en import.
  Apunta a un dict vacío; el código que lo use recibirá un 401 apropiado.
"""
import json
import os
import time
import threading
from typing import Any, Dict, Optional

from app.config import settings

# ── Por sesión (nuevo) ────────────────────────────────────────────────────────
SESSION_STORE: Dict[str, Dict[str, Any]] = {}
_STORE_LOCK = threading.Lock()

SESSION_TTL = 60 * 60 * 8   # 8 horas — igual que la cookie
# El servicio corre en varias tareas ECS: la memoria de cada una es solo una
# caché de app_sessions. Pasado este tiempo se vuelve a leer la BD, así un
# cierre de sesión o un refresh hecho en otra tarea se ve aquí.
SESSION_REVALIDATE_S = 30.0
_CACHED_AT: Dict[str, float] = {}
CLEANUP_EVERY = 300          # limpiar entradas expiradas cada 5 min
_last_cleanup = 0.0

# ── Persistencia opcional (solo dev local) ────────────────────────────────────
# En dev reiniciamos uvicorn seguido; sin esto cada reinicio borra la sesión en
# memoria y toca volver a loguearse en Brightspace. Con GEMELO_PERSIST_SESSIONS=1
# guardamos el store en un JSON local (gitignored) para sobrevivir reinicios.
# OFF por defecto → producción (ECS) nunca escribe tokens a disco.
_PERSIST = settings.gemelo_persist_sessions == "1"
_PERSIST_PATH = settings.gemelo_session_file or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".session_store.json"
)


def _persist_locked() -> None:
    """Vuelca SESSION_STORE a disco. Llamar con _STORE_LOCK tomado."""
    if not _PERSIST:
        return
    try:
        tmp = _PERSIST_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(SESSION_STORE, fh)
        os.replace(tmp, _PERSIST_PATH)
    except Exception:
        pass


def _load_persisted() -> None:
    if not _PERSIST:
        return
    try:
        with open(_PERSIST_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            now = time.time()
            with _STORE_LOCK:
                for sid, s in data.items():
                    if isinstance(s, dict) and now < float(s.get("expires_at", 0)):
                        SESSION_STORE[sid] = s
    except FileNotFoundError:
        pass
    except Exception:
        pass

 
def _maybe_cleanup() -> None:
    global _last_cleanup
    now = time.time()
    if now - _last_cleanup < CLEANUP_EVERY:
        return
    _last_cleanup = now
    with _STORE_LOCK:
        dead = [sid for sid, s in SESSION_STORE.items()
                if now - float(s.get("iat", 0)) > SESSION_TTL]
        for sid in dead:
            SESSION_STORE.pop(sid, None)
    # Purge de filas viejas en Postgres (best-effort, hilo de fondo)
    try:
        from app.services import session_store_db
        session_store_db.purge_expired_async()
    except Exception:
        pass


def _db_upsert(session_id: str, entry: Dict[str, Any], *, wait: bool = False) -> None:
    """Write-through a Postgres (best-effort, no lanza). Con wait espera a que
    quede escrita (login y refresh: otras tareas ECS deben verla ya)."""
    try:
        from app.services import session_store_db
        if wait:
            session_store_db.upsert_wait(session_id, entry, SESSION_TTL)
        else:
            session_store_db.upsert_async(session_id, entry, SESSION_TTL)
    except Exception:
        pass
 
 
def save_session(session_id: str, token_data: Dict[str, Any]) -> None:
    """
    Guarda o actualiza el token de un usuario.
    token_data debe contener al menos 'access_token'.
    """
    _maybe_cleanup()
    now = time.time()
    expires_in = int(token_data.get("expires_in") or 3600)
    entry = {
        "access_token":  token_data.get("access_token", ""),
        "refresh_token": token_data.get("refresh_token"),
        "token_type":    token_data.get("token_type", "Bearer"),
        "scope":         token_data.get("scope", ""),
        "expires_at":    now + expires_in,
        "user_id":       token_data.get("user_id"),
        "user_name":     token_data.get("user_name"),
        "user_email":    token_data.get("user_email"),
        # Rol de sistema detectado en el callback OAuth (Super Administrator /
        # Administrator). CRÍTICO: sin esto _require_super_admin nunca ve el rol
        # y los Administrator (no super) reciben 403 aunque el rol se detecte.
        "role":          token_data.get("role"),
        "all_roles":     token_data.get("all_roles") or [],
        "iat":           now,
    }
    with _STORE_LOCK:
        SESSION_STORE[session_id] = entry
        _CACHED_AT[session_id] = now
        _persist_locked()
    # Se espera la escritura: la siguiente petición (/auth/me) puede caer en
    # otra tarea y debe encontrar la sesión.
    _db_upsert(session_id, entry, wait=True)


def _cached_or_db(session_id: str, *, force: bool = False) -> Optional[Dict[str, Any]]:
    """Sesión desde la memoria si se leyó hace < SESSION_REVALIDATE_S; si no
    (o con force), desde Postgres. Si la BD dice que ya no existe (cerrada o
    expirada en otra tarea) se descarta; si la BD no responde se usa la
    memoria para no tumbar a nadie."""
    if not session_id:
        return None
    now = time.time()
    with _STORE_LOCK:
        s = SESSION_STORE.get(session_id)
        fresh = s is not None and (now - _CACHED_AT.get(session_id, 0.0)) < SESSION_REVALIDATE_S
    if fresh and not force:
        return s
    try:
        from app.services import session_store_db
        db_s, status = session_store_db.fetch_status(session_id)
    except Exception:
        db_s, status = None, "error"
    if status == "ok":
        with _STORE_LOCK:
            SESSION_STORE[session_id] = db_s
            _CACHED_AT[session_id] = now
        return db_s
    if status == "missing":
        with _STORE_LOCK:
            SESSION_STORE.pop(session_id, None)
            _CACHED_AT.pop(session_id, None)
        return None
    return s  # BD no disponible: lo que haya en memoria


def get_session(session_id: str) -> Optional[Dict[str, Any]]:
    """Retorna la sesión si existe y no expiró, o None.

    Memoria como caché corta de Postgres (app_sessions): sobrevive a
    reinicios/deploys y ve los cierres de sesión y refresh de otras tareas.
    """
    _maybe_cleanup()
    s = _cached_or_db(session_id)
    if not s:
        return None
    now = time.time()
    # expires_at se renueva con cada refresh del token; iat + SESSION_TTL es
    # el techo absoluto de la sesión (igual que la cookie).
    past_cap = now > float(s.get("iat") or now) + SESSION_TTL
    if past_cap or now > float(s.get("expires_at", 0)):
        # Un token vencido con refresh_token (y dentro del techo) se conserva:
        # get_refreshable_session() / el middleware de refresh lo renuevan.
        if past_cap or not s.get("refresh_token"):
            with _STORE_LOCK:
                SESSION_STORE.pop(session_id, None)
        return None
    return s


def get_refreshable_session(session_id: str, *, force: bool = False) -> Optional[Dict[str, Any]]:
    """Como get_session pero también devuelve sesiones cuyo access_token ya
    venció, si tienen refresh_token y no superaron el techo absoluto
    (iat + SESSION_TTL). Lo usa el refresh de tokens: sin esto, un usuario
    inactivo más de 1 h perdía la sesión aunque pudiera renovarse."""
    if not session_id:
        return None
    s = _cached_or_db(session_id, force=force)
    if not s:
        return None
    now = time.time()
    if now > float(s.get("iat") or now) + SESSION_TTL:
        return None
    if now > float(s.get("expires_at", 0)) and not s.get("refresh_token"):
        return None
    return s


def delete_session(session_id: str) -> None:
    with _STORE_LOCK:
        SESSION_STORE.pop(session_id, None)
        _CACHED_AT.pop(session_id, None)
        _persist_locked()
    try:
        from app.services import session_store_db
        # Se espera el borrado: las demás tareas lo ven en su próxima revalidación.
        session_store_db.delete_wait(session_id)
    except Exception:
        pass
 
 
def get_access_token(session_id: str) -> Optional[str]:
    """Atajo: devuelve solo el access_token de la sesión, o None."""
    s = get_session(session_id)
    return s.get("access_token") if s else None


#|---------- Refresh-token: actualizar tokens en sesion existente ----------|
def update_session_tokens(
    session_id: str,
    new_token_data: Dict[str, Any],
) -> bool:
    """
    Actualiza el access_token / refresh_token / expires_at de una sesion
    EXISTENTE tras una mintada exitosa via refresh_token.

    Se invoca desde brightspace_client.py cuando detecta que el
    access_token actual esta por expirar y llamo a
    mint_access_token_from_refresh() (en app/services/brightspace_auth.py).

    No crea sesiones nuevas — solo actualiza si ya existe. Preserva
    user_id / user_name / user_email / iat (lo identificativo del
    usuario) intactos.

    Args:
        session_id: el id de sesion a actualizar.
        new_token_data: dict con al menos `access_token`. Otros campos
                        opcionales: `refresh_token` (si Brightspace lo
                        roto), `expires_in`, `expires_at`, `scope`,
                        `token_type`.

    Returns:
        True si la sesion existia y se actualizo.
        False si no existia (expirada o nunca creada) o si el dict
        venia sin access_token.
    """
    if not session_id or not isinstance(new_token_data, dict):
        return False
    if not new_token_data.get("access_token"):
        return False

    with _STORE_LOCK:
        s = SESSION_STORE.get(session_id)
        if not s:
            return False

        #|-------- Solo tocamos los campos relacionados a tokens ----------|
        s["access_token"] = new_token_data["access_token"]

        # Brightspace puede rotar el refresh_token: si vino uno nuevo,
        # lo guardamos. Si no vino, conservamos el viejo (sigue valido).
        if new_token_data.get("refresh_token"):
            s["refresh_token"] = new_token_data["refresh_token"]

        # expires_at puede venir calculado por brightspace_auth (preferido)
        # o derivable de expires_in.
        if "expires_at" in new_token_data:
            s["expires_at"] = float(new_token_data["expires_at"])
        elif "expires_in" in new_token_data:
            s["expires_at"] = time.time() + int(new_token_data["expires_in"])

        # Campos cosmeticos que pueden venir en la respuesta
        if new_token_data.get("token_type"):
            s["token_type"] = new_token_data["token_type"]
        if new_token_data.get("scope"):
            s["scope"] = new_token_data["scope"]

        SESSION_STORE[session_id] = s
        _CACHED_AT[session_id] = time.time()
        _persist_locked()
        updated = dict(s)
    # Se espera la escritura: si Brightspace rotó el refresh_token, las demás
    # tareas deben leer el nuevo (con el viejo su refresh fallaría).
    _db_upsert(session_id, updated, wait=True)
    return True


# ── Compatibilidad hacia atrás ────────────────────────────────────────────────
# El dict global ya no se usa para autenticación real.
# Se mantiene vacío para que los imports legacy no rompan.
TOKENS: Dict[str, Any] = {}

# Rehidratar sesiones persistidas (solo si GEMELO_PERSIST_SESSIONS=1).
_load_persisted()