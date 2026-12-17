// Etiqueta del estado de acceso de un usuario (control del administrador).
export function accessLabel(item) {
  if (!item || item.status === "active") return { text: "Activo", tone: "ok" };
  if (item.status === "blocked") return { text: "Bloqueado", tone: "critical" };
  if (item.status === "suspended") {
    const until = item.until ? new Date(item.until).toLocaleDateString("es-CO", { day: "2-digit", month: "short", year: "numeric" }) : "";
    return { text: until ? `Suspendido hasta ${until}` : "Suspendido", tone: "watch" };
  }
  return { text: item.status, tone: "muted" };
}
