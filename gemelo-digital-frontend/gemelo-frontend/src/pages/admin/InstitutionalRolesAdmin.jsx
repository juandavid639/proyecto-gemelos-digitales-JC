import React from "react";
import { apiGet, apiPut, apiDelete } from "../../utils/api";
import Dialog from "../../components/ui/Dialog";
import { fmtRelative } from "../coordinator/coordinatorUtils";
import { thStyle, tdStyle, selectStyle } from "../coordinator/styles";

/**
 * Roles institucionales (solo superadmin): director de programa (panel de
 * coordinación de solo lectura limitado a sus áreas/categorías), vicerrectoría
 * (solo el tablero institucional agregado) y lector de coordinación.
 * API: /gemelo/roles (GET/PUT/DELETE), /gemelo/roles/areas, /gemelo/roles/users.
 */

const ROLE_OPTIONS = [
  { role: "director_programa", label: "Director de programa", help: "Panel de coordinación de solo lectura y tablero institucional, limitados a sus áreas/categorías." },
  { role: "vicerrectoria", label: "Vicerrectoría", help: "Solo el tablero institucional agregado (sin datos individuales de estudiantes)." },
  { role: "lector_coordinacion", label: "Lector de coordinación", help: "Panel de coordinación de solo lectura de todos los cursos guardados." },
];
const ROLE_LABEL = Object.fromEntries(ROLE_OPTIONS.map((r) => [r.role, r.label]));

const card = {
  background: "var(--card)", border: "1px solid var(--border)",
  borderRadius: 14, padding: 18, minWidth: 0,
};
const fieldStyle = {
  width: "100%", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--border)",
  background: "var(--card)", color: "var(--text)", fontSize: 12.5, fontFamily: "var(--font)", boxSizing: "border-box",
};
const labelStyle = { fontSize: 11, fontWeight: 700, color: "var(--muted)", display: "block", marginBottom: 4 };

function scopeSummary(scope) {
  if (!scope) return "Todos los cursos";
  const parts = [];
  if (scope.areas?.length) parts.push(`Áreas: ${scope.areas.join(", ")}`);
  if (scope.categories?.length) parts.push(`Categorías: ${scope.categories.join(", ")}`);
  return parts.join(" · ") || "Sin alcance";
}

const EMPTY_FORM = { user_id: "", display_name: "", role: "director_programa", areas: [], categories: [], editing: false };

function CheckList({ legend, options, selected, onToggle }) {
  return (
    <fieldset style={{ border: "1px solid var(--border)", borderRadius: 10, padding: "8px 12px", margin: 0, minWidth: 0 }}>
      <legend style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)", padding: "0 4px" }}>{legend}</legend>
      {options.length === 0 ? (
        <div style={{ fontSize: 12, color: "var(--muted)" }}>Aún no hay períodos guardados.</div>
      ) : (
        <div style={{ display: "flex", flexWrap: "wrap", gap: "6px 14px", maxHeight: 150, overflowY: "auto" }}>
          {options.map((o) => (
            <label key={o.key} style={{ fontSize: 12, color: "var(--text)", display: "inline-flex", alignItems: "center", gap: 5, cursor: "pointer" }}>
              <input type="checkbox" checked={selected.includes(o.key)} onChange={() => onToggle(o.key)} />
              {o.key} <span style={{ color: "var(--muted)" }}>({o.courses})</span>
            </label>
          ))}
        </div>
      )}
    </fieldset>
  );
}

export default function InstitutionalRolesAdmin() {
  const [items, setItems] = React.useState([]);
  const [status, setStatus] = React.useState({ state: "loading" });
  const [areas, setAreas] = React.useState({ areas: [], categories: [] });
  const [form, setForm] = React.useState(null); // null = cerrado
  const [query, setQuery] = React.useState("");
  const [results, setResults] = React.useState([]);
  const [saving, setSaving] = React.useState(false);
  const [formError, setFormError] = React.useState(null);
  const [toRemove, setToRemove] = React.useState(null);
  const [notice, setNotice] = React.useState(null);

  const load = React.useCallback(async () => {
    try {
      const d = await apiGet("/gemelo/roles");
      setItems(Array.isArray(d?.items) ? d.items : []);
      setStatus({ state: "ok" });
    } catch (e) {
      setStatus({ state: "error", message: e?.body?.detail || "No se pudieron cargar los roles." });
    }
  }, []);

  React.useEffect(() => {
    load();
    apiGet("/gemelo/roles/areas")
      .then((d) => setAreas({ areas: d?.areas || [], categories: d?.categories || [] }))
      .catch(() => setAreas({ areas: [], categories: [] }));
  }, [load]);

  // Búsqueda de usuarios conocidos (debounce 300 ms, mínimo 2 caracteres).
  React.useEffect(() => {
    if (!form || form.editing || query.trim().length < 2) {
      setResults([]);
      return undefined;
    }
    let alive = true;
    const t = setTimeout(() => {
      apiGet(`/gemelo/roles/users?q=${encodeURIComponent(query.trim())}`)
        .then((d) => { if (alive) setResults(Array.isArray(d?.items) ? d.items : []); })
        .catch(() => { if (alive) setResults([]); });
    }, 300);
    return () => { alive = false; clearTimeout(t); };
  }, [query, form]);

  const openNew = () => {
    setForm({ ...EMPTY_FORM });
    setQuery("");
    setFormError(null);
    setNotice(null);
  };
  const openEdit = (it) => {
    setForm({
      user_id: it.user_id, display_name: it.display_name || "", role: it.role,
      areas: it.scope?.areas || [], categories: it.scope?.categories || [], editing: true,
    });
    setFormError(null);
    setNotice(null);
  };
  const toggleIn = (field, key) => setForm((f) => ({
    ...f,
    [field]: f[field].includes(key) ? f[field].filter((x) => x !== key) : [...f[field], key],
  }));

  const save = async (e) => {
    e.preventDefault();
    if (!/^\d+$/.test(String(form.user_id).trim())) {
      setFormError("Elige un usuario o escribe su Id numérico de Brightspace.");
      return;
    }
    if (form.role === "director_programa" && !form.areas.length && !form.categories.length) {
      setFormError("Elige al menos un área o una categoría para el director de programa.");
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      await apiPut("/gemelo/roles", {
        user_id: String(form.user_id).trim(),
        role: form.role,
        display_name: form.display_name.trim() || null,
        scope: form.role === "director_programa" ? { areas: form.areas, categories: form.categories } : null,
      });
      setForm(null);
      setNotice("Rol guardado. Se aplica en el siguiente minuto (o al volver a entrar).");
      await load();
    } catch (err) {
      setFormError(err?.body?.detail || "No se pudo guardar el rol.");
    } finally {
      setSaving(false);
    }
  };

  const confirmRemove = async () => {
    const it = toRemove;
    setToRemove(null);
    try {
      await apiDelete(`/gemelo/roles/${encodeURIComponent(it.user_id)}/${encodeURIComponent(it.role)}`);
      setNotice(`Se quitó el rol ${ROLE_LABEL[it.role] || it.role} a ${it.display_name || it.user_id}.`);
      await load();
    } catch (err) {
      setNotice(err?.body?.detail || "No se pudo quitar el rol.");
    }
  };

  const roleHelp = form ? ROLE_OPTIONS.find((r) => r.role === form.role)?.help : null;

  return (
    <section style={{ ...card, marginTop: 22 }} aria-labelledby="inst-roles-title">
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 6 }}>
        <h2 id="inst-roles-title" style={{ fontSize: 14, fontWeight: 800, color: "var(--text)", flex: 1, margin: 0 }}>
          Roles institucionales
        </h2>
        {!form && (
          <button type="button" className="btn btn-primary" onClick={openNew} style={{ padding: "7px 12px", fontSize: 12 }}>
            Agregar rol
          </button>
        )}
      </div>
      <p style={{ fontSize: 12, color: "var(--muted)", margin: "0 0 12px", lineHeight: 1.5 }}>
        Directores de programa, vicerrectoría y lectores de coordinación. Todos ven solo datos guardados; la vicerrectoría
        ve únicamente agregados, sin estudiantes individuales.
      </p>

      {notice && (
        <div role="status" style={{ fontSize: 12.5, padding: "8px 12px", borderRadius: 8, marginBottom: 12, background: "var(--info-bg)", border: "1px solid var(--info-border)", color: "var(--text)" }}>
          {notice}
        </div>
      )}

      {form && (
        <form onSubmit={save} aria-label={form.editing ? "Editar rol" : "Nuevo rol"} style={{ border: "1px solid var(--border)", borderRadius: 12, padding: 14, marginBottom: 14, display: "grid", gap: 12 }}>
          {form.editing ? (
            <div style={{ fontSize: 13, color: "var(--text)" }}>
              <strong>{form.display_name || `Usuario ${form.user_id}`}</strong>{" "}
              <span style={{ color: "var(--muted)" }}>#{form.user_id}</span>
            </div>
          ) : (
            <div style={{ display: "grid", gap: 8, gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))" }}>
              <div>
                <label htmlFor="role-user-search" style={labelStyle}>Buscar usuario (nombre, correo o Id)</label>
                <input
                  id="role-user-search"
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Mín. 2 caracteres"
                  style={fieldStyle}
                  autoComplete="off"
                />
                {results.length > 0 && (
                  <ul aria-label="Usuarios encontrados" style={{ listStyle: "none", padding: 0, margin: "6px 0 0", border: "1px solid var(--border)", borderRadius: 8, maxHeight: 180, overflowY: "auto" }}>
                    {results.map((u) => (
                      <li key={u.user_id}>
                        <button
                          type="button"
                          onClick={() => {
                            setForm((f) => ({ ...f, user_id: u.user_id, display_name: u.name || f.display_name }));
                            setResults([]);
                            setQuery("");
                          }}
                          style={{ width: "100%", textAlign: "left", background: "none", border: "none", borderBottom: "1px solid var(--border)", padding: "7px 10px", cursor: "pointer", fontFamily: "var(--font)", fontSize: 12, color: "var(--text)" }}
                        >
                          <strong>{u.name || `Usuario ${u.user_id}`}</strong>{" "}
                          <span style={{ color: "var(--muted)" }}>#{u.user_id}{u.email ? ` · ${u.email}` : ""}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div>
                <label htmlFor="role-user-id" style={labelStyle}>Id de Brightspace</label>
                <input
                  id="role-user-id"
                  value={form.user_id}
                  onChange={(e) => setForm((f) => ({ ...f, user_id: e.target.value.replace(/\D/g, "") }))}
                  inputMode="numeric"
                  style={fieldStyle}
                />
              </div>
              <div>
                <label htmlFor="role-display-name" style={labelStyle}>Nombre para mostrar</label>
                <input
                  id="role-display-name"
                  value={form.display_name}
                  onChange={(e) => setForm((f) => ({ ...f, display_name: e.target.value }))}
                  maxLength={200}
                  style={fieldStyle}
                />
              </div>
            </div>
          )}

          <div>
            <label htmlFor="role-select" style={labelStyle}>Rol</label>
            <select
              id="role-select"
              value={form.role}
              onChange={(e) => setForm((f) => ({ ...f, role: e.target.value }))}
              disabled={form.editing}
              style={selectStyle}
            >
              {ROLE_OPTIONS.map((r) => <option key={r.role} value={r.role}>{r.label}</option>)}
            </select>
            {roleHelp && <div style={{ fontSize: 11.5, color: "var(--muted)", marginTop: 4 }}>{roleHelp}</div>}
          </div>

          {form.role === "director_programa" && (
            <div style={{ display: "grid", gap: 10, gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))" }}>
              <CheckList legend="Áreas" options={areas.areas} selected={form.areas} onToggle={(k) => toggleIn("areas", k)} />
              <CheckList legend="Categorías" options={areas.categories} selected={form.categories} onToggle={(k) => toggleIn("categories", k)} />
            </div>
          )}

          {formError && <div role="alert" style={{ fontSize: 12.5, color: "var(--critical-fg)" }}>{formError}</div>}

          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setForm(null)} style={{ padding: "7px 12px", fontSize: 12 }}>
              Cancelar
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving} style={{ padding: "7px 12px", fontSize: 12 }}>
              {saving ? "Guardando…" : "Guardar rol"}
            </button>
          </div>
        </form>
      )}

      {status.state === "loading" ? (
        <div style={{ fontSize: 12.5, color: "var(--muted)" }}>Cargando roles…</div>
      ) : status.state === "error" ? (
        <div role="alert" style={{ fontSize: 12.5, color: "var(--critical-fg)" }}>{status.message}</div>
      ) : items.length === 0 ? (
        <div style={{ fontSize: 12.5, color: "var(--muted)" }}>No hay roles institucionales asignados.</div>
      ) : (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead>
              <tr>
                <th scope="col" style={thStyle}>Usuario</th>
                <th scope="col" style={thStyle}>Rol</th>
                <th scope="col" style={thStyle}>Alcance</th>
                <th scope="col" style={thStyle}>Actualizado</th>
                <th scope="col" style={thStyle}>Acciones</th>
              </tr>
            </thead>
            <tbody>
              {items.map((it) => (
                <tr key={`${it.user_id}-${it.role}`} style={{ borderTop: "1px solid var(--border)" }}>
                  <td style={tdStyle}>
                    <strong>{it.display_name || `Usuario ${it.user_id}`}</strong>
                    <div style={{ color: "var(--muted)", fontSize: 11 }}>#{it.user_id}</div>
                  </td>
                  <td style={tdStyle}>{ROLE_LABEL[it.role] || it.role}</td>
                  <td style={tdStyle}>{it.role === "director_programa" ? scopeSummary(it.scope) : (it.role === "vicerrectoria" ? "Solo agregados" : "Todos los cursos")}</td>
                  <td style={tdStyle}>{fmtRelative(it.updated_at)}</td>
                  <td style={{ ...tdStyle, whiteSpace: "nowrap", textAlign: "right" }}>
                    <button type="button" className="btn" onClick={() => openEdit(it)} style={{ padding: "5px 10px", fontSize: 11.5, marginRight: 6 }}
                      aria-label={`Editar rol de ${it.display_name || it.user_id}`}>
                      Editar
                    </button>
                    <button type="button" className="btn" onClick={() => setToRemove(it)} style={{ padding: "5px 10px", fontSize: 11.5, color: "var(--critical-fg)" }}
                      aria-label={`Quitar rol de ${it.display_name || it.user_id}`}>
                      Quitar
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <Dialog open={!!toRemove} onClose={() => setToRemove(null)} ariaLabelledBy="remove-role-title" width="min(440px, 100%)">
        {toRemove && (
          <div style={{ padding: 20 }}>
            <h3 id="remove-role-title" style={{ fontSize: 15, fontWeight: 800, color: "var(--text)", margin: "0 0 8px" }}>
              ¿Quitar este rol?
            </h3>
            <p style={{ fontSize: 13, color: "var(--muted)", margin: "0 0 16px", lineHeight: 1.5 }}>
              {toRemove.display_name || `Usuario ${toRemove.user_id}`} dejará de tener el rol{" "}
              <strong>{ROLE_LABEL[toRemove.role] || toRemove.role}</strong>. Puedes volver a asignarlo después.
            </p>
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button type="button" className="btn" onClick={() => setToRemove(null)} style={{ padding: "7px 12px", fontSize: 12 }}>
                Cancelar
              </button>
              <button type="button" className="btn btn-primary" onClick={confirmRemove} style={{ padding: "7px 12px", fontSize: 12 }}>
                Sí, quitar rol
              </button>
            </div>
          </div>
        )}
      </Dialog>
    </section>
  );
}
