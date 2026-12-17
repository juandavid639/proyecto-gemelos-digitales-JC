// Aviso de cuenta bloqueada o suspendida por el administrador.
// Se guarda en localStorage (compartido con la ventana emergente del login)
// para que la pantalla de inicio de sesión explique por qué no puede entrar.
export const BLOCK_KEY = "gemelo_blocked";

export function markBlocked({ status, until } = {}) {
  try {
    localStorage.setItem(BLOCK_KEY, JSON.stringify({
      status: status || (until ? "suspended" : "blocked"),
      until: until || null,
      at: Date.now(),
    }));
  } catch { /* almacenamiento bloqueado: sin aviso */ }
}

export function clearBlocked() {
  try { localStorage.removeItem(BLOCK_KEY); } catch { /* noop */ }
}

/** {status, until} vigente o null (el aviso vence a las 24 h o al pasar la suspensión). */
export function readBlocked(now = Date.now()) {
  try {
    const info = JSON.parse(localStorage.getItem(BLOCK_KEY) || "null");
    if (!info) return null;
    if (now - Number(info.at || 0) > 86400000) return null;
    if (info.until && new Date(info.until).getTime() <= now) return null;
    return info;
  } catch {
    return null;
  }
}

export function blockMessage(info) {
  if (!info) return "";
  if (info.status === "suspended" && info.until) {
    const d = new Date(info.until).toLocaleDateString("es-CO", { day: "2-digit", month: "long", year: "numeric" });
    return `Tu acceso a la plataforma está suspendido hasta el ${d}.`;
  }
  return "Tu acceso a la plataforma está bloqueado por el administrador.";
}
