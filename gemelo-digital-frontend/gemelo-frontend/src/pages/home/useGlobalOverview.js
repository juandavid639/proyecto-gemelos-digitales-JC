import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiGet } from "../../utils/api";
import { useCoordinatorSummaries } from "../coordinator/useCoordinatorData";
import { pendingCourseIds } from "./globalOverviewUtils";

// Cursos sin resumen guardado que se calculan solos al abrir la página. Por
// encima de este número (p. ej. superadmin con todo el semestre) se pide
// confirmación con un botón para no lanzar cientos de consultas.
export const AUTO_COMPUTE_MAX = 40;

const SNAPSHOT_PREFIX = "gemelo_home_overview_v1";

function snapshotKey(userKey, semesterId) {
  return `${SNAPSHOT_PREFIX}:${userKey || "anon"}:${semesterId}`;
}

/** KPIs del último global visto en este navegador (para pintar al instante). */
export function readSnapshot(userKey, semesterId) {
  try {
    const raw = localStorage.getItem(snapshotKey(userKey, semesterId));
    const data = raw ? JSON.parse(raw) : null;
    return data && typeof data === "object" && data.kpis ? data : null;
  } catch {
    return null;
  }
}

export function writeSnapshot(userKey, semesterId, kpis) {
  try {
    localStorage.setItem(snapshotKey(userKey, semesterId), JSON.stringify({ kpis, savedAt: new Date().toISOString() }));
  } catch { /* almacenamiento no disponible: solo se pierde el pintado instantáneo */ }
}

/**
 * Global de un semestre para la página principal.
 *
 * 1. GET /gemelo/coordinator/overview: cursos del usuario + último estado
 *    guardado de cada uno (una sola solicitud, sin recalcular en Brightspace).
 * 2. Los cursos sin estado guardado se calculan con el endpoint batch (que
 *    los deja guardados para la próxima visita): solos si son pocos, o con
 *    `computePending()`.
 * 3. `refreshAll()` recalcula todos saltando la caché.
 */
export function useGlobalOverview(semesterId, { autoCompute = true } = {}) {
  const [courses, setCourses] = useState([]);
  const [stored, setStored] = useState({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const live = useCoordinatorSummaries();
  const { load: loadLive, reset: resetLive } = live;
  const runRef = useRef(0);

  const fetchOverview = useCallback(async (refreshList = false) => {
    if (!semesterId) return;
    const run = ++runRef.current;
    setLoading(true);
    setError(null);
    try {
      const qs = `semesterId=${encodeURIComponent(semesterId)}${refreshList ? "&refresh=true" : ""}`;
      const data = await apiGet(`/gemelo/coordinator/overview?${qs}`);
      if (runRef.current !== run) return;
      const items = Array.isArray(data?.items) ? data.items : [];
      const sums = data?.summaries && typeof data.summaries === "object" ? data.summaries : {};
      setCourses(items);
      setStored(sums);
      const pending = pendingCourseIds(items, sums);
      if (autoCompute && pending.length > 0 && pending.length <= AUTO_COMPUTE_MAX) {
        loadLive(pending, { reset: true });
      }
    } catch (e) {
      if (runRef.current !== run) return;
      setCourses([]);
      setStored({});
      setError(e?.status === 401 ? "Sesión expirada" : "No se pudo cargar el resumen del semestre");
    } finally {
      if (runRef.current === run) setLoading(false);
    }
  }, [semesterId, autoCompute, loadLive]);

  useEffect(() => {
    resetLive();
    fetchOverview(false);
    return () => { runRef.current += 1; };
  }, [fetchOverview, resetLive]);

  // Lo calculado en esta visita reemplaza a lo guardado.
  const summaries = useMemo(() => ({ ...stored, ...live.summaries }), [stored, live.summaries]);
  const pendingIds = useMemo(() => pendingCourseIds(courses, summaries), [courses, summaries]);

  const computePending = useCallback(() => {
    if (pendingIds.length) loadLive(pendingIds, { reset: false });
  }, [pendingIds, loadLive]);

  const refreshAll = useCallback(() => {
    const ids = courses.map((c) => String(c.id));
    if (ids.length) loadLive(ids, { refresh: true });
  }, [courses, loadLive]);

  return {
    courses,
    summaries,
    pendingIds,
    loading,
    error,
    progress: live.progress,
    computePending,
    refreshAll,
    reload: () => fetchOverview(true),
  };
}
