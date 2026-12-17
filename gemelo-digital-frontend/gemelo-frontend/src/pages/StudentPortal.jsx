import React, { useEffect, useState, useMemo, useId, lazy, Suspense } from "react";
import { useNavigate } from "react-router-dom";
import CesaLoader from "../components/ui/CesaLoader";

const StudentOverviewPanel = lazy(() => import("./StudentOverviewPanel"));
const MySemesterPanel = lazy(() => import("./student/MySemesterPanel"));
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  ReferenceLine,
} from "recharts";
import { useAuth } from "../context/useAuth";
import { useTheme } from "../context/useTheme";
import SchemeGradeChip from "../components/ui/SchemeGradeChip";
import useGradeScheme from "../hooks/useGradeScheme";
import { apiGet, apiGetCached, apiPost } from "../utils/api";
import { COLORS, STATUS_CONFIG, colorForPct, withAlpha } from "../utils/colors";
import useDialogA11y from "../hooks/useDialogA11y";
import {
  fmtPct,
  fmtGrade10FromPct,
  normStatus,
  computeRiskFromPct,
  suggestRouteForStudent,
  DEFAULT_THRESHOLDS,
} from "../utils/helpers";
import { isStudentRole } from "../utils/roles";
import { injectStyles } from "../styles/global";
import useMediaQuery from "../hooks/useMediaQuery";
import DueDateCalendar from "../components/dashboard/DueDateCalendar";
import { APP_VERSION } from "../version";
import StudentAssistant from "../components/ai/StudentAssistant";
import PassPlanCard from "./student/PassPlanCard";

/* ── Helpers ── */

function formatDueDate(iso) {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleDateString("es-CO", { year: "numeric", month: "short", day: "2-digit" });
  } catch {
    return "—";
  }
}

/* ── Inline micro-components (keep portal self-contained) ── */

const CircularRing = React.memo(function CircularRing({ pct, size = 80, stroke = 8, color, label, sublabel, fontSize }) {
  const r = (size - stroke) / 2;
  const circ = 2 * Math.PI * r;
  const pctClamped = Math.max(0, Math.min(100, Number(pct) || 0));
  const offset = circ - (circ * pctClamped) / 100;
  const ringColor = color || "var(--brand)";
  const textSize = fontSize || Math.round(size * 0.22);
  return (
    <div
      style={{ position: "relative", width: size, height: size, flexShrink: 0 }}
      role="progressbar"
      aria-valuenow={Math.round(pctClamped)}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={sublabel ? `${sublabel}: ${Math.round(pctClamped)}%` : `Progreso ${Math.round(pctClamped)}%`}
    >
      <svg width={size} height={size} style={{ transform: "rotate(-90deg)" }} aria-hidden="true">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--border)" strokeWidth={stroke} />
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={ringColor} strokeWidth={stroke}
          strokeLinecap="round" strokeDasharray={circ} strokeDashoffset={offset}
          style={{ transition: "stroke-dashoffset 0.7s cubic-bezier(.4,0,.2,1)" }} />
      </svg>
      <div style={{ position: "absolute", inset: 0, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center" }}>
        <span style={{ fontSize: textSize, fontWeight: 900, fontFamily: "var(--font-mono)", color: ringColor, lineHeight: 1 }}>{label ?? `${Math.round(pctClamped)}%`}</span>
        {sublabel && <span style={{ fontSize: Math.round(textSize * 0.55), fontWeight: 700, color: "var(--muted)", marginTop: 1 }}>{sublabel}</span>}
      </div>
    </div>
  );
});

function StatusBadge({ status }) {
  const s = normStatus(status);
  const cfg = STATUS_CONFIG[s] || { bg: "var(--pending-bg)", fg: "var(--muted)", dot: COLORS.pending, label: status || "—" };
  return (
    <span className="badge" style={{ background: cfg.bg, color: cfg.fg, border: `1px solid ${cfg.dot}22`, fontWeight: 700, letterSpacing: "0.03em", padding: "4px 10px", fontSize: 11, borderRadius: 999 }}>
      <span className="pulse-dot" style={{ background: cfg.dot, width: 5, height: 5, borderRadius: "50%", display: "inline-block", flexShrink: 0 }} />
      {cfg.label}
    </span>
  );
}

function Card({ title, right, children, accent, style = {} }) {
  return (
    <div className="kpi-card" style={{ ...style, borderRadius: "var(--radius-lg)", boxShadow: "var(--shadow)", border: "1px solid var(--border)", position: "relative", overflow: "hidden" }}>
      {accent && <div style={{ position: "absolute", top: 0, left: 0, right: 0, height: 3, background: `var(--${accent})`, borderRadius: "var(--radius-lg) var(--radius-lg) 0 0", zIndex: 1 }} />}
      {(title || right) && (
        <div
          style={{
            // Banda de encabezado tipo dashboard (igual que la vista docente)
            display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12,
            background: "var(--bg)",
            margin: "-20px -20px 14px",
            padding: accent ? "13px 16px 10px" : "10px 16px",
            borderBottom: "1px solid var(--border)",
          }}
        >
          <div style={{ fontSize: 13, fontWeight: 800, color: "var(--text)", letterSpacing: "-0.01em", lineHeight: 1.3, flex: 1, textAlign: "center" }}>{title}</div>
          {right != null && <div style={{ flexShrink: 0 }}>{right}</div>}
        </div>
      )}
      {children}
    </div>
  );
}

function ProgressBar({ value, color, animate = true }) {
  const pct = Math.max(0, Math.min(100, Number(value ?? 0)));
  return (
    <div style={{ height: 8, borderRadius: 999, background: withAlpha("var(--pending)", 15), border: "1px solid var(--border)", overflow: "hidden" }}>
      <div style={{ width: `${pct}%`, height: "100%", background: color || COLORS.brand, borderRadius: 999, transition: animate ? "width 0.7s cubic-bezier(.4,0,.2,1)" : "none" }} />
    </div>
  );
}

/* ── Novedades / anuncios del administrador (in-app, sin correo) ── */

const ANN_TAG_COLORS = {
  "Nuevo": "var(--success-fg)",
  "Anuncio": "var(--brand)",
  "Actualización": "var(--info-fg)",
  "Mejorado": "var(--brand)",
  "Importante": "var(--danger-fg)",
  "SuperAdmin": "var(--accent-fg)",
};

function fmtAnnDate(ts) {
  try {
    return new Date(ts).toLocaleString("es-CO", {
      day: "2-digit", month: "short", year: "numeric",
      hour: "2-digit", minute: "2-digit",
    });
  } catch { return ""; }
}

function StudentAnnouncements({ onClose }) {
  // Accesibilidad del modal: foco inicial, trampa de Tab, Esc y bloqueo de scroll
  const dialogRef = useDialogA11y({ onClose });
  const titleId = useId();
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const data = await apiGet("/gemelo/announcements?limit=50");
        if (alive) setItems(Array.isArray(data?.items) ? data.items : []);
      } catch {
        if (alive) { setItems([]); setError("No se pudieron cargar las novedades."); }
      }
    })();
    return () => { alive = false; };
  }, []);

  return (
    <div style={{
      position: "fixed", inset: 0, zIndex: 9999,
      background: "var(--overlay)",
      display: "flex", alignItems: "center", justifyContent: "center",
      fontFamily: "var(--font)", padding: 20, backdropFilter: "blur(4px)",
    }}>
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        style={{
          outline: "none",
          background: "var(--card)", borderRadius: 20,
          padding: "28px 30px", maxWidth: 540, width: "100%",
          maxHeight: "82vh", display: "flex", flexDirection: "column",
          boxShadow: "0 24px 80px rgba(0,0,0,0.3)", position: "relative",
        }}
      >
        <button
          onClick={onClose} aria-label="Cerrar"
          style={{ position: "absolute", top: 14, right: 14, background: "none", border: "none", fontSize: 18, cursor: "pointer", color: "var(--muted)", padding: 4, lineHeight: 1 }}
        >✕</button>

        <div style={{ textAlign: "center", marginBottom: 18 }}>
          <span id={titleId} style={{ fontSize: 11, fontWeight: 800, color: "var(--brand)", textTransform: "uppercase", letterSpacing: "0.1em" }}>
            🔔 Novedades · Visor de desempeño estudiantil
          </span>
        </div>

        <div style={{ overflowY: "auto", flex: 1, display: "flex", flexDirection: "column", gap: 12 }}>
          {items === null && (
            <div style={{ textAlign: "center", color: "var(--muted)", fontSize: 13, padding: "40px 0" }}>
              Cargando novedades…
            </div>
          )}
          {items !== null && items.length === 0 && (
            <div style={{ textAlign: "center", color: "var(--muted)", fontSize: 13, padding: "40px 20px" }}>
              <div style={{ fontSize: 40, marginBottom: 10 }}>📭</div>
              {error || "No hay novedades por ahora. Aquí verás los anuncios y actualizaciones del administrador."}
            </div>
          )}
          {items !== null && items.map((a) => {
            const color = ANN_TAG_COLORS[a.tag] || "var(--brand)";
            return (
              <div key={a.id} style={{ border: "1px solid var(--border)", borderRadius: 12, padding: "14px 16px", background: "var(--bg)" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6, flexWrap: "wrap" }}>
                  <span style={{
                    fontSize: 10, fontWeight: 800, textTransform: "uppercase", letterSpacing: "0.06em",
                    padding: "3px 9px", borderRadius: 99,
                    background: withAlpha(color, 10), color, border: "1px solid " + withAlpha(color, 25),
                  }}>
                    {a.tag || "Anuncio"}
                  </span>
                  <span style={{ fontSize: 11, color: "var(--muted)", marginLeft: "auto" }}>
                    {fmtAnnDate(a.ts)}
                  </span>
                </div>
                <h3 style={{ fontSize: 15, fontWeight: 900, color: "var(--text)", margin: "0 0 6px", letterSpacing: "-0.01em" }}>
                  {a.subject}
                </h3>
                <p style={{ fontSize: 13.5, color: "var(--muted)", lineHeight: 1.6, margin: 0, whiteSpace: "pre-wrap" }}>
                  {a.message}
                </p>
                {a.author && (
                  <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 8, fontWeight: 600 }}>— {a.author}</div>
                )}
              </div>
            );
          })}
        </div>

        <button
          onClick={onClose}
          style={{ marginTop: 18, padding: "11px 0", borderRadius: 10, border: "none", background: "var(--brand)", color: "var(--on-brand)", fontSize: 13, fontWeight: 800, cursor: "pointer", boxShadow: "0 4px 14px rgba(11,95,255,0.3)" }}
        >
          Entendido ✓
        </button>
      </div>
    </div>
  );
}

/* ── Student Portal Page ── */

// Umbrales del portal: los del curso que trae el gemelo (`thresholds`) y, si
// no vienen, DEFAULT_THRESHOLDS (constante de módulo, identidad estable).

export default function StudentPortal({ orgUnitIdOverride, userIdOverride, allowOverviewPanel = true }) {
  useEffect(() => { injectStyles(); }, []);

  const { authUser, logout, initialOrgUnitId, isDualRole } = useAuth();
  const navigate = useNavigate();
  const isMobile = useMediaQuery("(max-width: 640px)");
  // Tema global (ThemeContext): respeta y persiste la preferencia del usuario.
  // Antes era un estado local que arrancaba en claro y pisaba el tema global.
  const { darkMode, setDarkMode } = useTheme();
  const [showOverviewPanel, setShowOverviewPanel] = useState(false);
  // "Mi semestre": todos mis cursos del periodo (solo en la vista propia)
  const [showSemester, setShowSemester] = useState(false);
  const [showCoursePanel, setShowCoursePanel] = useState(false);
  // Drawer "Mis cursos": comportamiento de diálogo accesible (hook antes de cualquier return)
  const coursePanelRef = useDialogA11y({ open: showCoursePanel, onClose: () => setShowCoursePanel(false) });
  const coursePanelTitleId = useId();
  const [studentCourses, setStudentCourses] = useState([]);
  const [loadingCourses, setLoadingCourses] = useState(false);

  // Novedades / anuncios del administrador (in-app; el estudiante no recibe correo).
  const [showAnnouncements, setShowAnnouncements] = useState(false);
  const [annUnread, setAnnUnread] = useState(0);

  // Marca a este usuario como "student" para excluirlo del correo (solo in-app).
  useEffect(() => {
    apiPost("/gemelo/audience", { audience: "student" }).catch(() => {});
  }, []);

  // Carga novedades y calcula cuántas no se han visto (badge en la campana).
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const data = await apiGet("/gemelo/announcements?limit=50");
        const list = Array.isArray(data?.items) ? data.items : [];
        if (!alive) return;
        const lastSeen = Number(localStorage.getItem("gemelo_ann_last_seen") || 0);
        setAnnUnread(list.filter((a) => Number(a.id) > lastSeen).length);
      } catch { /* silencioso */ }
    })();
    return () => { alive = false; };
  }, []);

  const openAnnouncements = React.useCallback(async () => {
    setShowAnnouncements(true);
    setAnnUnread(0);
    try {
      const data = await apiGet("/gemelo/announcements?limit=1");
      const newest = Array.isArray(data?.items) && data.items[0] ? Number(data.items[0].id) : 0;
      if (newest) localStorage.setItem("gemelo_ann_last_seen", String(newest));
    } catch { /* silencioso */ }
  }, []);

  // Course selection (students typically come from LTI with orgUnitId)
  // Override props allow SuperAdmin to view this portal for any user/course.
  const [orgUnitId, setOrgUnitId] = useState(() => {
    if (orgUnitIdOverride) return Number(orgUnitIdOverride);
    if (initialOrgUnitId) return initialOrgUnitId;
    const saved = sessionStorage.getItem("gemelo_pending_org");
    if (saved && Number(saved) > 0) return Number(saved);
    return 0;
  });
  // Esquema de calificación del curso (Brightspace) para mostrar la nota en su escala.
  const gradeScheme = useGradeScheme(orgUnitId);

  // Load the list of student courses once
  useEffect(() => {
    let alive = true;
    (async () => {
      setLoadingCourses(true);
      try {
        const data = await apiGet("/brightspace/courses/enrolled?active_only=false&limit=200");
        if (!alive) return;
        const items = Array.isArray(data?.items) ? data.items : [];
        const myStudentCourses = items.filter(c => isStudentRole(c.roleName));
        myStudentCourses.sort((a, b) => {
          if (a.isActive !== b.isActive) return a.isActive ? -1 : 1;
          return String(a.name || "").localeCompare(String(b.name || ""), "es", { sensitivity: "base" });
        });
        setStudentCourses(myStudentCourses);
      } catch {
        // silent
      } finally {
        if (alive) setLoadingCourses(false);
      }
    })();
    return () => { alive = false; };
  }, []);

  const handleSelectCourse = (courseId) => {
    setShowCoursePanel(false);
    sessionStorage.setItem("gemelo_pending_org", String(courseId));
    setOrgUnitId(Number(courseId));
  };

  // If AuthContext provides initialOrgUnitId AFTER this component mounts
  // (e.g. during a slow auth check on page reload), apply it as soon as
  // it's available.
  useEffect(() => {
    if (initialOrgUnitId && Number(initialOrgUnitId) > 0 && !orgUnitId) {
      setOrgUnitId(Number(initialOrgUnitId));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialOrgUnitId]);

  // If we still don't have an orgUnitId after auth has finished loading and
  // there's nothing in sessionStorage, send the user to the course picker
  // instead of showing the empty "accede desde Brightspace" state.
  useEffect(() => {
    if (authUser && !orgUnitId && !initialOrgUnitId) {
      const saved = sessionStorage.getItem("gemelo_pending_org");
      if (!saved || Number(saved) <= 0) {
        // Small delay so we don't fight the initial mount race
        const t = setTimeout(() => navigate("/", { replace: true }), 80);
        return () => clearTimeout(t);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authUser, orgUnitId, initialOrgUnitId]);

  const handleGoHome = () => {
    if (isDualRole) {
      navigate("/");
    } else {
      setShowCoursePanel(true);
    }
  };

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [studentData, setStudentData] = useState(null);
  const [courseInfo, setCourseInfo] = useState(null);
  const [learningOutcomesPayload, setLearningOutcomesPayload] = useState(null);

  // Estado de mis asignaciones (dropbox): cuáles entregué y cuáles están calificadas
  const [assignStatus, setAssignStatus] = useState(null); // null = cargando, false = error
  const [showSubmittedList, setShowSubmittedList] = useState(false);
  const [showGradedList, setShowGradedList] = useState(false);

  const impersonateUser = !userIdOverride ? sessionStorage.getItem("gemelo_impersonate_user") : null;
  const userId = userIdOverride || (impersonateUser ? Number(impersonateUser) : null) || authUser?.user_id;
  // Clean up impersonation flag after reading it (solo con el valor del montaje)
  const [impersonateOnMount] = useState(impersonateUser);
  useEffect(() => {
    if (impersonateOnMount) sessionStorage.removeItem("gemelo_impersonate_user");
  }, [impersonateOnMount]);
  // Vista propia del estudiante (no SuperAdmin ni suplantación): los
  // endpoints /gemelo/student/* siempre devuelven los datos de la sesión.
  const isOwnView = !userIdOverride && !impersonateOnMount;
  const userName = authUser?.user_name || "Estudiante";
  const firstName = userName.split(" ")[0];

  // Resolve course name: prefer courseInfo from API, fallback to enrolled courses list
  const courseName = useMemo(() => {
    if (courseInfo?.Name) return courseInfo.Name;
    const match = studentCourses.find(c => String(c.id) === String(orgUnitId) || String(c.orgUnitId) === String(orgUnitId));
    return match?.name || null;
  }, [courseInfo, studentCourses, orgUnitId]);

  // Load student data
  useEffect(() => {
    if (!orgUnitId || !userId) return;

    let alive = true;
    const controller = new AbortController();
    setLoading(true);
    setError("");
    setStudentData(null);

    (async () => {
      try {
        const [studentRes, courseRes, loRes] = await Promise.allSettled([
          apiGetCached(`/gemelo/course/${orgUnitId}/student/${userId}`, { signal: controller.signal }),
          apiGetCached(`/brightspace/course/${orgUnitId}`, { signal: controller.signal, ttl: 300_000 }),
          apiGetCached(`/gemelo/course/${orgUnitId}/learning-outcomes`, { signal: controller.signal }),
        ]);

        if (!alive) return;

        if (studentRes.status === "fulfilled") {
          setStudentData(studentRes.value);
        } else {
          throw studentRes.reason;
        }

        if (courseRes.status === "fulfilled") {
          setCourseInfo(courseRes.value);
        }

        if (loRes.status === "fulfilled") {
          setLearningOutcomesPayload(loRes.value);
        }
      } catch (e) {
        if (!alive || controller.signal.aborted) return;
        setError(String(e?.message || e));
      } finally {
        if (alive) setLoading(false);
      }
    })();

    return () => { alive = false; controller.abort(); };
  }, [orgUnitId, userId]);

  // Estado de entregas por asignación (dropbox) del estudiante
  useEffect(() => {
    if (!orgUnitId || !userId) return;
    let alive = true;
    (async () => {
      setAssignStatus(null);
      try {
        const data = await apiGetCached(
          `/brightspace/course/${orgUnitId}/dropbox/student/${userId}/status`,
          { ttl: 300_000 }
        );
        if (alive) setAssignStatus(data && Array.isArray(data.items) ? data : false);
      } catch {
        if (alive) setAssignStatus(false);
      }
    })();
    return () => { alive = false; };
  }, [orgUnitId, userId]);

  // Derived data
  const summary = useMemo(() => studentData?.summary || {}, [studentData]);
  const twinThresholds = studentData?.thresholds;
  const thresholds = useMemo(
    () => (twinThresholds ? { ...DEFAULT_THRESHOLDS, ...twinThresholds } : DEFAULT_THRESHOLDS),
    [twinThresholds]
  );
  // La nota final calculada solo se muestra si Brightspace la publicó al
  // estudiante (finalGradeReleased); si no, se usa el promedio de lo calificado.
  const releasedFinalPct = summary?.finalGradeReleased === true && summary?.finalGradePct != null
    ? summary.finalGradePct
    : null;
  const myGradePct = releasedFinalPct ?? summary?.currentPerformancePct ?? null;
  const risk = computeRiskFromPct(myGradePct, thresholds);
  const macroUnits = (studentData?.macroUnits || studentData?.macro?.units || []).map((u) => ({
    code: u.code,
    pct: Number(u.pct || 0),
    status: u.status,
    evidence: u.evidence || [],
  }));
  const evidences = useMemo(
    () => (Array.isArray(studentData?.gradebook?.evidences) ? studentData.gradebook.evidences : []),
    [studentData]
  );

  // Separate evidences by category for cleaner display
  const nonCorteItems = useMemo(
    () => evidences.filter((e) => e?.isCorte !== true),
    [evidences]
  );
  const gradedItems = useMemo(
    () => nonCorteItems.filter((e) => e?.scorePct != null),
    [nonCorteItems]
  );
  // Asignaciones (dropbox) cruzadas con la nota del gradebook vía gradeItemId
  const gradeByObjectId = useMemo(() => {
    const m = new Map();
    for (const e of evidences) {
      if (e?.gradeObjectId != null) m.set(String(e.gradeObjectId), e);
    }
    return m;
  }, [evidences]);
  const assignRows = useMemo(() => {
    const items = assignStatus && Array.isArray(assignStatus.items) ? assignStatus.items : [];
    return items.map((it) => {
      const ev = it.gradeItemId != null ? gradeByObjectId.get(String(it.gradeItemId)) : null;
      const scorePct = ev?.scorePct ?? null;
      return { ...it, scorePct, isGraded: !!it.isGraded || scorePct != null };
    });
  }, [assignStatus, gradeByObjectId]);
  const submittedRows = useMemo(() => assignRows.filter((r) => r.hasSubmission === true), [assignRows]);
  // Calificadas SOLO entre las entregadas: así la lectura de las dos barras es
  // coherente ("entregué 15, de esas me han calificado 14") y no puede quedar
  // "calificadas" por encima de "entregadas" (nota en gradebook sin entrega).
  const gradedRows = useMemo(() => submittedRows.filter((r) => r.isGraded), [submittedRows]);
  // Pendientes por entregar, con urgencia según la fecha de entrega:
  // vencida u ¡a menos de 7 días! → se resaltan en rojo en el desplegable.
  // Una fecha de cierre ANTERIOR al inicio del curso es heredada de una
  // importación de un curso anterior — no cuenta como vencida real.
  const pendingRows = useMemo(() => {
    const now = new Date();
    const weekAhead = new Date(now.getTime() + 7 * 24 * 60 * 60 * 1000);
    const courseStart = courseInfo?.StartDate ? new Date(courseInfo.StartDate) : null;
    const validStart = courseStart && !Number.isNaN(courseStart.getTime()) ? courseStart : null;
    return assignRows
      .filter((r) => r.hasSubmission === false)
      .map((r) => {
        const d = r.dueDate ? new Date(r.dueDate) : null;
        const validDue = d && !Number.isNaN(d.getTime()) ? d : null;
        const isStaleDate = !!(validDue && validStart && validDue < validStart);
        const isOverdue = validDue ? validDue < now && !isStaleDate : false;
        const isDueSoon = validDue ? !isOverdue && !isStaleDate && validDue <= weekAhead : false;
        return { ...r, isOverdue, isDueSoon, isStaleDate };
      });
  }, [assignRows, courseInfo?.StartDate]);
  const overdueNotSubmitted = useMemo(
    () => pendingRows.filter((r) => r.isOverdue),
    [pendingRows]
  );

  const prescription = Array.isArray(studentData?.prescription)
    ? studentData.prescription
    : [];
  const qualityFlags = Array.isArray(studentData?.qualityFlags)
    ? studentData.qualityFlags.filter((f) => f?.type && f.type !== "role_not_enabled")
    : [];
  const projection = studentData?.projection || null;

  const route = useMemo(() => {
    return suggestRouteForStudent({
      risk,
      finalGradePct: releasedFinalPct,
      currentPerformancePct: summary?.currentPerformancePct,
      coveragePct: summary?.coveragePct,
      mostCriticalMacro: macroUnits.length > 0
        ? macroUnits.slice().sort((a, b) => a.pct - b.pct)[0]
        : null,
    }, thresholds);
  }, [summary, risk, macroUnits, releasedFinalPct, thresholds]);

  const outcomesMap = useMemo(() => {
    const sets = Array.isArray(learningOutcomesPayload?.outcomeSets) ? learningOutcomesPayload.outcomeSets : [];
    const map = {};
    for (const set of sets) {
      for (const o of set?.Outcomes || []) {
        const desc = String(o?.Description || "").trim();
        const m = desc.match(/^([A-Za-z0-9_.-]+)\s*-\s*(.+)$/);
        if (m) {
          map[String(m[1]).toUpperCase()] = { code: String(m[1]).toUpperCase(), description: desc, title: String(m[2] || "").trim() };
        }
      }
    }
    return map;
  }, [learningOutcomesPayload]);

  const chartData = useMemo(() => {
    // Chart only shows individual graded evidences (not Corte summaries)
    return nonCorteItems
      .filter((e) => e.scorePct != null)
      .map((e) => ({ name: (e.name || "").slice(0, 20), pct: Number(e.scorePct ?? 0) }));
  }, [nonCorteItems]);


  // ── No course selected ──
  if (!orgUnitId || orgUnitId === 0) {
    return (
      <div style={{ minHeight: "100vh", background: "var(--bg)", display: "flex", alignItems: "center", justifyContent: "center", fontFamily: "var(--font)", padding: 20 }}>
        <div style={{ background: "var(--card)", border: "1px solid var(--border)", borderRadius: "var(--radius-lg)", padding: "36px 40px", maxWidth: 480, width: "100%", boxShadow: "var(--shadow-lg)", textAlign: "center" }}>
          <div style={{ fontSize: 48, marginBottom: 16 }}>🎓</div>
          <h2 style={{ fontSize: 20, fontWeight: 900, color: "var(--text)", margin: "0 0 10px" }}>Portal Estudiante</h2>
          <p style={{ fontSize: 14, color: "var(--muted)", lineHeight: 1.6, margin: "0 0 24px" }}>
            Hola, {firstName}. Para ver tu información académica, accede desde tu curso en Brightspace usando el enlace del Visor de desempeño estudiantil.
          </p>
          <button onClick={logout} style={{ background: "none", border: "1px solid var(--border)", borderRadius: 8, padding: "8px 16px", fontSize: 12, fontWeight: 700, color: "var(--muted)", cursor: "pointer" }}>
            Cerrar sesión
          </button>
        </div>
      </div>
    );
  }

  // ── Loading ──
  if (loading) {
    return (
      <CesaLoader
        title="Portal del Estudiante"
        subtitle="Cargando tu información"
        footer="Consolidando tu gemelo digital…"
      />
    );
  }

  // ── Error ──
  if (error) {
    return (
      <div style={{ minHeight: "100vh", background: "var(--bg)", display: "flex", alignItems: "center", justifyContent: "center", fontFamily: "var(--font)", padding: 20 }}>
        <div style={{ background: "var(--card)", border: "1.5px solid var(--critical)", borderRadius: 18, padding: "40px 44px", maxWidth: 460, width: "100%", boxShadow: "var(--shadow-lg)", textAlign: "center" }}>
          <div style={{ fontSize: 48, marginBottom: 16 }}>⚠️</div>
          <h2 style={{ fontSize: 20, fontWeight: 900, color: "var(--text)", margin: "0 0 10px" }}>Error al cargar datos</h2>
          <p style={{ fontSize: 13, color: "var(--muted)", lineHeight: 1.6, margin: "0 0 24px" }}>{error}</p>
          <div style={{ display: "flex", gap: 10, justifyContent: "center" }}>
            <button onClick={() => { setError(""); setStudentData(null); }} style={{ padding: "10px 20px", borderRadius: 10, border: "none", background: "var(--brand)", color: "var(--on-brand)", fontSize: 13, fontWeight: 700, cursor: "pointer" }}>
              Reintentar
            </button>
            <button onClick={logout} style={{ padding: "10px 20px", borderRadius: 10, border: "1px solid var(--border)", background: "var(--bg)", fontSize: 13, fontWeight: 700, color: "var(--muted)", cursor: "pointer" }}>
              Cerrar sesión
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!studentData) return null;

  // ── Main Student Portal ──
  return (
    <div style={{ minHeight: "100vh", background: "var(--bg)", fontFamily: "var(--font)" }}>
      {/* ── Top Bar ── */}
      <header style={{
        position: "sticky", top: 0, zIndex: 50,
        background: "color-mix(in srgb, var(--card) 90%, transparent)", backdropFilter: "blur(16px) saturate(180%)",
        borderBottom: "1px solid var(--border)",
        display: "flex", alignItems: "center", justifyContent: "space-between",
        padding: "0 24px", height: 56,
      }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
          <div style={{ width: 32, height: 32, borderRadius: 8, background: "var(--brand)", display: "flex", alignItems: "center", justifyContent: "center", color: "var(--on-brand)", fontSize: 10, fontWeight: 900, flexShrink: 0 }}>CESA</div>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13, fontWeight: 800, color: "var(--text)" }}>Visor de desempeño estudiantil</div>
            <div style={{ fontSize: 9, fontWeight: 700, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.08em" }}>Portal Estudiante</div>
          </div>
          {courseName && (
            <div style={{
              fontSize: 11, fontWeight: 700, color: "var(--brand)",
              padding: "4px 10px", borderRadius: 8,
              background: "var(--brand-light)",
              border: "1px solid var(--brand-light2, #D6E4FF)",
              overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
              maxWidth: isMobile ? 120 : 280,
            }}>
              {courseName}
            </div>
          )}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {/* Mi semestre — todos mis cursos del periodo (vista propia) */}
          {isOwnView && (
            <button
              onClick={() => setShowSemester(true)}
              title="Ver todos mis cursos del semestre"
              aria-label="Abrir Mi semestre"
              style={{
                display: "flex", alignItems: "center", gap: 6,
                padding: "7px 14px", fontSize: 12, fontWeight: 700,
                borderRadius: 10, border: "1px solid var(--brand)",
                background: "var(--brand-light)", color: "var(--brand)", cursor: "pointer",
              }}
            >
              📚 {isMobile ? "" : "Mi semestre"}
            </button>
          )}
          {/* Ver resumen general — vista de SuperAdmin sobre otro estudiante */}
          {allowOverviewPanel && !isOwnView && (
            <button
              onClick={() => setShowOverviewPanel(true)}
              title="Ver rendimiento general en todas mis asignaturas"
              aria-label="Ver mi resumen general"
              style={{
                display: "flex", alignItems: "center", gap: 6,
                padding: "7px 14px", fontSize: 12, fontWeight: 700,
                borderRadius: 10, border: "1px solid var(--brand)",
                background: "var(--brand-light)", color: "var(--brand)", cursor: "pointer",
              }}
            >
              📊 {isMobile ? "" : "Mi resumen"}
            </button>
          )}
          {(studentCourses.length > 1 || isDualRole) && (
            <button
              onClick={handleGoHome}
              title={isDualRole ? "Volver al inicio" : "Mis cursos"}
              aria-label={isDualRole ? "Volver al inicio" : "Ver mis cursos"}
              style={{
                display: "flex", alignItems: "center", gap: 6,
                padding: "7px 14px", fontSize: 12, fontWeight: 700,
                borderRadius: 10, border: "1px solid var(--border)",
                background: "var(--brand)", color: "var(--on-brand)", cursor: "pointer",
              }}
            >
              🏠 {isMobile ? "" : (isDualRole ? "Inicio" : "Mis cursos")}
            </button>
          )}
          <button
            onClick={openAnnouncements}
            aria-label="Novedades"
            title="Novedades y anuncios"
            style={{ position: "relative", width: 36, height: 36, display: "flex", alignItems: "center", justifyContent: "center", borderRadius: 9, border: "1px solid var(--border)", background: "transparent", cursor: "pointer", color: "var(--muted)", fontSize: 15 }}
          >
            🔔
            {annUnread > 0 && (
              <span style={{
                position: "absolute", top: -4, right: -4,
                minWidth: 16, height: 16, padding: "0 4px",
                borderRadius: 99, background: "var(--danger-fg)", color: "var(--on-status)",
                fontSize: 9, fontWeight: 900, display: "flex", alignItems: "center", justifyContent: "center",
                border: "2px solid var(--card)",
              }}>
                {annUnread > 9 ? "9+" : annUnread}
              </span>
            )}
          </button>
          <button
            onClick={() => setDarkMode((v) => !v)}
            aria-label="Cambiar tema"
            style={{ width: 36, height: 36, display: "flex", alignItems: "center", justifyContent: "center", borderRadius: 9, border: "1px solid var(--border)", background: "transparent", cursor: "pointer", color: "var(--muted)", fontSize: 15 }}
          >
            {darkMode ? "☀️" : "🌙"}
          </button>
          <div style={{ width: 32, height: 32, borderRadius: "50%", background: "var(--brand)", color: "var(--on-brand)", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 12, fontWeight: 800 }}>
            {firstName.charAt(0).toUpperCase()}
          </div>
          <span style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)", maxWidth: 120, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {userName.split(" ").slice(0, 2).join(" ")}
          </span>
          <button onClick={logout} title="Cerrar sesión" aria-label="Cerrar sesión" style={{ background: "none", border: "1px solid var(--border)", borderRadius: 7, padding: "4px 8px", fontSize: 10, fontWeight: 700, color: "var(--muted)", cursor: "pointer" }}>
            Salir
          </button>
        </div>
      </header>

      {/* ── Novedades / anuncios del administrador ── */}
      {showAnnouncements && <StudentAnnouncements onClose={() => setShowAnnouncements(false)} />}

      {/* ── Course Panel Overlay ── */}
      {showCoursePanel && (
        <div
          onClick={() => setShowCoursePanel(false)}
          style={{
            position: "fixed", inset: 0, zIndex: 200,
            background: "var(--overlay)", backdropFilter: "blur(3px)",
            display: "flex", alignItems: "flex-start", justifyContent: "flex-end",
          }}
        >
          <div
            ref={coursePanelRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby={coursePanelTitleId}
            tabIndex={-1}
            onClick={e => e.stopPropagation()}
            style={{
              outline: "none",
              width: "min(480px, 100vw)", height: "100vh",
              background: "var(--card)", borderLeft: "1px solid var(--border)",
              display: "flex", flexDirection: "column",
              boxShadow: "-8px 0 40px rgba(0,0,0,0.15)",
            }}
          >
            <div style={{
              padding: "16px 20px", borderBottom: "1px solid var(--border)",
              display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12,
            }}>
              <div>
                <div id={coursePanelTitleId} style={{ fontSize: 15, fontWeight: 800, color: "var(--text)" }}>Mis cursos</div>
                <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 2 }}>
                  {studentCourses.length} curso{studentCourses.length !== 1 ? "s" : ""} como estudiante
                </div>
              </div>
              <button
                onClick={() => setShowCoursePanel(false)}
                aria-label="Cerrar panel"
                style={{ background: "none", border: "1px solid var(--border)", borderRadius: 7, padding: "6px 12px", fontSize: 12, fontWeight: 700, color: "var(--muted)", cursor: "pointer" }}
              >
                ✕ Cerrar
              </button>
            </div>
            <div style={{ flex: 1, overflowY: "auto", padding: 12 }}>
              {loadingCourses ? (
                <div style={{ padding: 40, textAlign: "center", color: "var(--muted)", fontSize: 13 }}>
                  Cargando cursos...
                </div>
              ) : studentCourses.length === 0 ? (
                <div style={{ padding: 40, textAlign: "center", color: "var(--muted)", fontSize: 13 }}>
                  Sin cursos encontrados.
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {studentCourses.map(c => (
                    <button
                      key={c.id}
                      onClick={() => handleSelectCourse(c.id)}
                      aria-label={`Seleccionar curso ${c.name}`}
                      style={{
                        display: "flex", alignItems: "center", justifyContent: "space-between",
                        padding: "12px 14px", borderRadius: 10,
                        border: `1.5px solid ${c.id === orgUnitId ? "var(--ok)" : "var(--border)"}`,
                        background: c.id === orgUnitId ? "var(--ok-bg)" : "var(--bg)",
                        cursor: "pointer", textAlign: "left", width: "100%",
                        transition: "all 0.15s",
                      }}
                    >
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ fontSize: 13, fontWeight: 700, color: "var(--text)", marginBottom: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {c.name}
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <span style={{ fontSize: 11, color: "var(--muted)" }}>ID {c.id}{c.code ? ` · ${c.code}` : ""}</span>
                          {!c.isActive && <span style={{ fontSize: 9, fontWeight: 800, color: "var(--muted)", background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 99, padding: "1px 6px", textTransform: "uppercase" }}>Inactivo</span>}
                        </div>
                      </div>
                      <span style={{ color: c.id === orgUnitId ? "var(--ok)" : "var(--muted)", fontSize: 16, flexShrink: 0 }}>
                        {c.id === orgUnitId ? "✓" : "→"}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ── Content ── */}
      <main id="main-content" tabIndex={-1} style={{ padding: isMobile ? "16px 14px" : "24px 28px", maxWidth: 1100, margin: "0 auto" }}>
        {/* Page Header */}
        <div style={{ marginBottom: 20 }}>
          <div style={{ fontSize: 10, fontWeight: 800, color: "var(--brand)", textTransform: "uppercase", letterSpacing: "0.12em", marginBottom: 4 }}>
            Visor de desempeño estudiantil · Mi Rendimiento
          </div>
          <h1 style={{ fontSize: isMobile ? 22 : 28, fontWeight: 900, color: "var(--text)", letterSpacing: "-0.03em", lineHeight: 1.1 }}>
            Hola, {firstName}
          </h1>
          <div style={{ fontSize: 13, color: "var(--muted)", marginTop: 4, fontWeight: 500 }}>
            {courseName || `Curso ${orgUnitId}`}
          </div>
          {isOwnView && (
            <button
              type="button"
              onClick={() => setShowSemester(true)}
              style={{ marginTop: 8, background: "none", border: "none", padding: 0, cursor: "pointer", fontSize: 12, fontWeight: 700, color: "var(--brand)", textAlign: "left" }}
            >
              📚 Ver todos mis cursos y próximas entregas en «Mi semestre» →
            </button>
          )}
        </div>

        {/* ── Fila principal: Mi nota + Mis asignaciones (estilo dashboard docente) ── */}
        <div
          style={{
            display: "grid",
            gridTemplateColumns: isMobile ? "1fr" : "1fr 1fr",
            gap: 12,
            alignItems: "stretch",
            marginBottom: 20,
          }}
        >
          {/* Mi nota — solo la nota general del curso (el desglose por corte se
              quitó: la estructura de cortes del gradebook varía entre cursos y
              en muchos saldría "sin calificar") */}
          <Card title={releasedFinalPct != null ? "📊 Mi nota final" : "📊 Mi nota actual"} accent="brand" style={{ height: "100%" }}>
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 12, height: "100%" }}>
              <CircularRing
                pct={myGradePct ?? 0}
                size={isMobile ? 96 : 112} stroke={11}
                color={colorForPct(myGradePct, thresholds)}
                label={fmtGrade10FromPct(myGradePct)}
                sublabel="/10" fontSize={isMobile ? 19 : 22}
              />
              <SchemeGradeChip scheme={gradeScheme} pct={myGradePct} />
              <div style={{ fontSize: 10, color: "var(--muted)", textAlign: "center" }}>
                {releasedFinalPct != null
                  ? "Calificación final del curso · escala 0–10"
                  : "Promedio de lo calificado · escala 0–10 · se actualiza a medida que tus docentes califican"}
              </div>
            </div>
          </Card>

          {/* Mis asignaciones — % entregadas y % calificadas con desplegables */}
          <Card title="📥 Mis asignaciones" accent="brand" style={{ height: "100%" }}>
            {assignStatus === null ? (
              <div style={{ textAlign: "center", color: "var(--muted)", fontSize: 12, padding: "30px 0" }}>
                Cargando asignaciones…
              </div>
            ) : assignStatus === false || assignRows.length === 0 ? (
              <div style={{ textAlign: "center", color: "var(--muted)", fontSize: 12, padding: "30px 10px" }}>
                {assignStatus === false
                  ? "No se pudo cargar el estado de tus entregas."
                  : "Este curso no tiene asignaciones publicadas."}
              </div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                {[
                  {
                    key: "submitted", icon: "📤", label: "Asignaciones entregadas",
                    rows: submittedRows, total: assignRows.length,
                    open: showSubmittedList, setOpen: setShowSubmittedList,
                    empty: "Aún no has entregado asignaciones.",
                    // Al desplegar también se listan las pendientes: en gris las
                    // vencidas o lejanas, y con texto rojo (discreto, sin fondo)
                    // las que vencen en menos de 7 días.
                    pending: pendingRows,
                    renderRight: (r) => (
                      <span style={{ fontSize: 10, color: "var(--muted)", flexShrink: 0 }}>
                        {r.submittedAt ? `Entregada: ${formatDueDate(r.submittedAt)}` : "Entregada"}
                      </span>
                    ),
                  },
                  {
                    key: "graded", icon: "✅", label: "Asignaciones calificadas",
                    rows: gradedRows, total: submittedRows.length, countSuffix: " calificadas",
                    open: showGradedList, setOpen: setShowGradedList,
                    empty: "Aún no te han calificado las asignaciones que entregaste.",
                    renderRight: (r) => (
                      <span style={{ fontSize: 13, fontWeight: 900, fontFamily: "var(--font-mono)", color: r.scorePct != null ? colorForPct(r.scorePct, thresholds) : "var(--ok)", flexShrink: 0 }}>
                        {r.scorePct != null ? `${(r.scorePct / 10).toFixed(1)}/10` : "✓"}
                      </span>
                    ),
                  },
                ].map((sec) => {
                  const pct = sec.total > 0 ? (sec.rows.length / sec.total) * 100 : 0;
                  return (
                    <div key={sec.key}>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 4 }}>
                        <span style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>
                          {sec.icon} {sec.label}
                        </span>
                        <span style={{ fontSize: 13, fontWeight: 900, fontFamily: "var(--font-mono)", color: colorForPct(pct, thresholds) }}>
                          {fmtPct(pct)}{" "}
                          <span style={{ fontSize: 10, color: "var(--muted)", fontWeight: 700 }}>
                            ({sec.rows.length}/{sec.total}{sec.countSuffix || ""})
                          </span>
                        </span>
                      </div>
                      <ProgressBar value={pct} color={colorForPct(pct, thresholds)} />
                      <button
                        onClick={() => sec.setOpen((v) => !v)}
                        aria-expanded={sec.open}
                        style={{ marginTop: 6, background: "none", border: "none", cursor: "pointer", fontSize: 11, fontWeight: 700, color: "var(--brand)", padding: 0, display: "inline-flex", alignItems: "center", gap: 4 }}
                      >
                        {sec.open ? "Ocultar" : "Ver cuáles"} <span style={{ fontSize: 9 }}>{sec.open ? "▲" : "▼"}</span>
                      </button>
                      {sec.open && (
                        <div style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 6, maxHeight: 180, overflowY: "auto" }}>
                          {sec.rows.length === 0 && (sec.pending || []).length === 0 ? (
                            <div style={{ fontSize: 11, color: "var(--muted)", fontStyle: "italic" }}>{sec.empty}</div>
                          ) : (
                            <>
                              {sec.rows.map((r) => (
                                <div key={`${sec.key}-${r.id}`} style={{ display: "flex", alignItems: "center", gap: 8, padding: "6px 10px", borderRadius: 8, background: "var(--bg)", border: "1px solid var(--border)" }}>
                                  <span style={{ flex: 1, fontSize: 12, fontWeight: 600, color: "var(--text)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={r.name}>
                                    {r.name}
                                  </span>
                                  {sec.renderRight(r)}
                                </div>
                              ))}
                              {(sec.pending || []).map((r) => {
                                const textColor = r.isDueSoon ? "var(--critical)" : "var(--muted)";
                                return (
                                  <div
                                    key={`${sec.key}-pending-${r.id}`}
                                    style={{ display: "flex", alignItems: "center", gap: 8, padding: "6px 10px", borderRadius: 8, background: "var(--bg)", border: "1px solid var(--border)" }}
                                  >
                                    <span style={{ flex: 1, fontSize: 12, fontWeight: 600, color: textColor, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={r.name}>
                                      {r.name}
                                    </span>
                                    <span style={{ fontSize: 10, fontWeight: r.isDueSoon ? 800 : 400, color: textColor, flexShrink: 0 }}>
                                      {r.isOverdue
                                        ? `Venció: ${formatDueDate(r.dueDate)}`
                                        : r.isDueSoon
                                          ? `⏰ Vence: ${formatDueDate(r.dueDate)}`
                                          : r.dueDate
                                            ? `Sin entregar · vence: ${formatDueDate(r.dueDate)}`
                                            : "Sin entregar"}
                                    </span>
                                  </div>
                                );
                              })}
                            </>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}

                {overdueNotSubmitted.length > 0 && (
                  <div style={{ fontSize: 11, fontWeight: 700, color: "var(--critical)", background: "var(--critical-bg)", border: "1px solid var(--critical-border)", borderRadius: 8, padding: "6px 10px" }}>
                    ⏰ Tienes {overdueNotSubmitted.length} asignación{overdueNotSubmitted.length !== 1 ? "es" : ""} sin entregar con la fecha vencida.
                  </div>
                )}
                {assignStatus?.partial && (
                  <div style={{ fontSize: 10, color: "var(--muted)" }}>
                    Algunas asignaciones no reportan estado de entrega.
                  </div>
                )}
              </div>
            )}
          </Card>
        </div>

        {/* ── ¿Qué necesito para aprobar? (solo vista propia) ── */}
        {isOwnView && (
          <div style={{ marginBottom: 20 }}>
            <PassPlanCard orgUnitId={orgUnitId} />
          </div>
        )}

        {/* ── Resultados de Aprendizaje ── */}
        {macroUnits.length > 0 && (
          <div style={{ marginBottom: 20 }}>
            <Card title="🎯 Mis Resultados de Aprendizaje" accent="brand">
              <div style={{ display: "flex", flexWrap: "wrap", gap: 10, justifyContent: "center", marginBottom: 14 }}>
                {macroUnits.map((item) => {
                  const ringColor = colorForPct(item.pct, thresholds);
                  const isCrit = item.pct < thresholds.critical;
                  const isWatch = !isCrit && item.pct < thresholds.watch;
                  const statusLabel = isCrit ? "Crítico" : isWatch ? "Observación" : "Óptimo";
                  const statusColor = isCrit ? COLORS.critical : isWatch ? COLORS.watch : COLORS.ok;
                  const desc = outcomesMap[item.code]?.title || "";
                  return (
                    <div key={item.code} style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 5, padding: "14px 12px 10px", borderRadius: 12, border: "1px solid var(--border)", background: "var(--bg)", flex: "1 1 100px", maxWidth: 160 }}>
                      <CircularRing pct={item.pct} size={68} stroke={7} color={ringColor} label={fmtPct(item.pct)} fontSize={11} />
                      <div style={{ fontSize: 12, fontWeight: 800, color: "var(--text)", textAlign: "center" }}>{item.code}</div>
                      <span style={{ fontSize: 9, fontWeight: 800, color: statusColor, background: statusColor + "1A", padding: "2px 7px", borderRadius: 99, textTransform: "uppercase" }}>{statusLabel}</span>
                      {desc && <div style={{ fontSize: 10, color: "var(--muted)", textAlign: "center", lineHeight: 1.3 }}>{desc}</div>}
                    </div>
                  );
                })}
              </div>
              <div style={{ display: "flex", gap: 14, fontSize: 10, color: "var(--muted)", justifyContent: "center" }}>
                <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
                  <span style={{ width: 10, height: 2, background: COLORS.critical, display: "inline-block", borderRadius: 1 }} /> Crítico (&lt;{thresholds.critical}%)
                </span>
                <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
                  <span style={{ width: 10, height: 2, background: COLORS.watch, display: "inline-block", borderRadius: 1 }} /> Observación (&lt;{thresholds.watch}%)
                </span>
              </div>
            </Card>
          </div>
        )}

        {/* ── Calendario de entregas del curso (debajo de RA) ── */}
        {orgUnitId ? (
          <div style={{ marginBottom: 20 }}>
            <Card title="📅 Mis próximas entregas">
              <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 12, lineHeight: 1.5 }}>
                Aquí ves todas las entregas del curso organizadas por fecha. Pasa el cursor sobre una tarea para ver cuántos días te quedan y el rango completo de fechas disponible para entregar. Las entregas marcadas con <strong style={{ color: "var(--danger-fg)" }}>¡!</strong> vencen en menos de 2 días.
              </div>
              <DueDateCalendar orgUnitId={orgUnitId} studentEvidences={evidences} />
            </Card>
          </div>
        ) : null}

        {/* ── Historial de Evidencias Calificadas ── */}
        {gradedItems.length > 0 && (
          <div style={{ marginBottom: 20 }}>
            <Card title={`🧮 Notas de mis asignaciones (${gradedItems.length})`} accent="brand">
              {/* Chart */}
              {chartData.length > 1 && (
                <div
                  role="img"
                  aria-label="Gráfico de evolución de mis notas en evidencias calificadas"
                  style={{ width: "100%", height: 180, marginBottom: 16 }}
                >
                  <ResponsiveContainer>
                    <LineChart data={chartData} margin={{ left: -10, right: 10 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                      <XAxis dataKey="name" tick={{ fontSize: 10, fill: "var(--muted)" }} />
                      <YAxis domain={[0, 100]} tickFormatter={(v) => `${v}%`} tick={{ fontSize: 10, fill: "var(--muted)" }} />
                      <Tooltip
                        formatter={(v) => [`${Number(v).toFixed(1)}%`, "Mi nota"]}
                        contentStyle={{ background: "var(--card)", border: "1px solid var(--border)", borderRadius: 8, color: "var(--text)" }}
                        labelStyle={{ color: "var(--text)" }}
                      />
                      <ReferenceLine y={70} stroke={COLORS.watch} strokeDasharray="4 4" label={{ value: "70%", fill: COLORS.watch, fontSize: 10 }} />
                      <ReferenceLine y={50} stroke={COLORS.critical} strokeDasharray="4 4" label={{ value: "50%", fill: COLORS.critical, fontSize: 10 }} />
                      <Line type="monotone" dataKey="pct" stroke={COLORS.brand} strokeWidth={2} dot={{ fill: COLORS.brand, r: 4 }} activeDot={{ r: 6 }} />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              )}

              {/* Table */}
              <div style={{ overflowX: "auto" }}>
                <table style={{ width: "100%", borderCollapse: "collapse" }}>
                  <thead>
                    <tr style={{ borderBottom: "2px solid var(--border)" }}>
                      <th style={{ padding: "8px 10px", fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--muted)", textAlign: "left" }}>Evidencia</th>
                      <th style={{ padding: "8px 10px", fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--muted)", textAlign: "right" }}>Peso</th>
                      <th style={{ padding: "8px 10px", fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--muted)", textAlign: "right" }}>Mi Nota</th>
                      <th style={{ padding: "8px 10px", fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--muted)", textAlign: "center" }}>Estado</th>
                    </tr>
                  </thead>
                  <tbody>
                    {gradedItems.map((e, i) => (
                      <tr key={i} style={{ borderBottom: "1px solid var(--border)" }}>
                        <td style={{ padding: "8px 10px", fontSize: 12, fontWeight: 600, color: "var(--text)" }}>
                          {e.name || `Ítem ${e.gradeObjectId}`}
                        </td>
                        <td style={{ padding: "8px 10px", textAlign: "right", fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--muted)" }}>
                          {fmtPct(e.weightPct)}
                        </td>
                        <td style={{ padding: "8px 10px", textAlign: "right", fontFamily: "var(--font-mono)", fontSize: 14, fontWeight: 900, color: colorForPct(e.scorePct, thresholds) }}>
                          {e.scorePct != null ? (Number(e.scorePct) / 10).toFixed(1) : "—"}
                        </td>
                        <td style={{ padding: "8px 10px", textAlign: "center" }}>
                          <StatusBadge status={e.status || "pending"} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          </div>
        )}

        {/* ── Proyección ── */}
        {projection && Array.isArray(projection.scenarios) && projection.scenarios.length > 0 && (
          <div style={{ marginBottom: 20 }}>
            <Card title="Proyección de mi Nota Final" right={<span className="tag">{fmtPct(projection.coveragePct)} calificado</span>}>
              {projection.isFinal ? (
                <div>
                  <div style={{ fontSize: 10, fontWeight: 800, color: "var(--muted)", textTransform: "uppercase", marginBottom: 4 }}>Nota final</div>
                  <div style={{ fontSize: 36, fontWeight: 900, color: colorForPct(projection.finalPct, thresholds), fontFamily: "var(--font-mono)" }}>{fmtGrade10FromPct(projection.finalPct)}</div>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>Cobertura 100% — esta es tu nota definitiva.</div>
                </div>
              ) : (
                <>
                  {/* Explanation block */}
                  <div style={{
                    background: "var(--brand-light)",
                    border: "1px solid var(--brand-light2, #D6E4FF)",
                    borderRadius: 10,
                    padding: "10px 14px",
                    marginBottom: 12,
                    fontSize: 12,
                    color: "var(--text)",
                    lineHeight: 1.5,
                  }}>
                    <div style={{ fontWeight: 800, color: "var(--brand)", marginBottom: 4 }}>
                      💡 ¿Cómo se calcula esta proyección?
                    </div>
                    Tu nota final depende de lo que ya tienes calificado ({fmtPct(projection.coveragePct)}) y de cómo te vaya en lo que queda pendiente. Usamos 3 escenarios para darte una idea del rango:
                    <ul style={{ margin: "6px 0 0 0", paddingLeft: 18, color: "var(--muted)" }}>
                      <li><strong style={{ color: "var(--danger-fg)" }}>📉 Si baja:</strong> supone que el resto de evidencias las entregas con un desempeño inferior al actual — es tu "piso" si te relajas.</li>
                      <li><strong style={{ color: "var(--brand)" }}>📊 Actual:</strong> supone que mantienes el mismo nivel que llevas hasta ahora en lo que falta.</li>
                      <li><strong style={{ color: "var(--ok)" }}>📈 Si mejora:</strong> supone que das lo mejor en las evidencias pendientes — es tu "techo" si te esfuerzas más.</li>
                    </ul>
                    <div style={{ marginTop: 6, fontSize: 11, fontStyle: "italic", color: "var(--muted)" }}>
                      Los tres valores cambian a medida que tus docentes califiquen más evidencias. Entre más se acerque la cobertura al 100%, más precisa será la proyección.
                    </div>
                  </div>

                  <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10 }}>
                    {projection.scenarios.map((s) => {
                      const meta = {
                        risk: { label: "Si baja", icon: "📉", cls: "scenario-risk" },
                        base: { label: "Actual", icon: "📊", cls: "scenario-base" },
                        improve: { label: "Si mejora", icon: "📈", cls: "scenario-improve" },
                      }[s.id] || { label: s.id, icon: "📊", cls: "scenario-base" };
                      return (
                        <div key={s.id} className={`scenario-card ${meta.cls}`}>
                          <div style={{ fontSize: 18 }}>{meta.icon}</div>
                          <div style={{ fontSize: 10, color: "var(--muted)", fontWeight: 700, textTransform: "uppercase" }}>{meta.label}</div>
                          <div style={{ fontSize: 24, fontWeight: 900, color: colorForPct(s.projectedFinalPct, thresholds) }}>
                            {fmtGrade10FromPct(s.projectedFinalPct)}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </>
              )}
            </Card>
          </div>
        )}

        {/* ── Ruta de Mejora ── */}
        {route && (
          <div style={{ marginBottom: 20 }}>
            <Card title="Mi Ruta de Mejora" right={<StatusBadge status={risk} />} accent="brand">
              <div style={{ fontSize: 13, color: "var(--muted)", marginBottom: 10 }}>{route.summary}</div>
              <div style={{ background: "linear-gradient(135deg, var(--brand) 0%, var(--brand-2, #003EA6) 100%)", borderRadius: 12, padding: 16, color: "var(--on-brand)" }}>
                <div style={{ fontSize: 14, fontWeight: 800, marginBottom: 10 }}>{route.title}</div>
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {(route.actions || []).map((a, i) => (
                    <div key={i} style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
                      <span style={{ background: "rgba(255,255,255,0.2)", width: 22, height: 22, borderRadius: "50%", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 10, fontWeight: 900, flexShrink: 0 }}>{i + 1}</span>
                      <span style={{ fontSize: 13, lineHeight: 1.4, opacity: 0.95 }}>{a}</span>
                    </div>
                  ))}
                </div>
              </div>
            </Card>
          </div>
        )}

        {/* ── Asistente IA (solo el propio estudiante, no en vistas de suplantación) ── */}
        {orgUnitId && !userIdOverride && !impersonateOnMount && (
          <div style={{ marginBottom: 20 }}>
            <Card title="✨ Pregúntale al asistente" accent="brand">
              <StudentAssistant orgUnitId={orgUnitId} />
            </Card>
          </div>
        )}

        {/* ── Prescripción del docente ── */}
        {prescription.length > 0 && (
          <div style={{ marginBottom: 20 }}>
            <Card title="Plan de Intervención" accent="watch">
              <div style={{ background: "var(--watch-bg)", border: "1px solid var(--watch-border)", borderRadius: 10, padding: 12, fontSize: 13, fontWeight: 700, color: "var(--watch-fg)", marginBottom: 12 }}>
                Tu docente ha creado un plan de intervención personalizado para ti.
              </div>
              {prescription.map((p) => (
                <div key={p.routeId} style={{ border: "1px solid var(--border)", borderRadius: 12, padding: 14, marginBottom: 10 }}>
                  <div style={{ fontSize: 14, fontWeight: 800, color: "var(--text)", marginBottom: 6 }}>{p.title}</div>
                  {p.successCriteria && (
                    <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 10, padding: "6px 10px", background: "var(--bg)", borderRadius: 8 }}>
                      🎯 {p.successCriteria}
                    </div>
                  )}
                  <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                    {(p.actions || []).map((a, idx) => (
                      <div key={idx} style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
                        <span style={{ background: COLORS.brand, color: "var(--on-brand)", width: 20, height: 20, borderRadius: "50%", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 10, fontWeight: 900, flexShrink: 0 }}>{idx + 1}</span>
                        <span style={{ fontSize: 13, color: "var(--text)", lineHeight: 1.4 }}>{a}</span>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </Card>
          </div>
        )}

        {/* ── Quality Flags ── */}
        {qualityFlags.length > 0 && (
          <div style={{ marginBottom: 20 }}>
            <Card title="Calidad de Datos">
              <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 10 }}>
                Algunos indicadores pueden estar incompletos debido a datos faltantes en la configuración del curso.
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {qualityFlags.map((f, i) => (
                  <div key={i} style={{ fontSize: 12, padding: "8px 12px", borderRadius: 8, background: "var(--pending-bg)", border: "1px solid var(--border)", fontFamily: "var(--font-mono)", color: "var(--muted)" }}>
                    <strong>{f.type}</strong>
                    {f.message && <span style={{ marginLeft: 8, opacity: 0.8 }}>— {f.message}</span>}
                  </div>
                ))}
              </div>
            </Card>
          </div>
        )}

        {/* Footer */}
        <div style={{ textAlign: "center", padding: "20px 0 40px", fontSize: 11, color: "var(--muted)" }}>
          CESA · Visor de desempeño estudiantil {APP_VERSION} · Portal Estudiante
        </div>
      </main>

      {/* Mi semestre — todos los cursos del estudiante de la sesión */}
      {showSemester && isOwnView && (
        <Suspense fallback={
          <div style={{ position: "fixed", inset: 0, zIndex: 300, background: "var(--bg)", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 13, color: "var(--muted)" }}>
            Cargando Mi semestre...
          </div>
        }>
          <MySemesterPanel
            onClose={() => setShowSemester(false)}
            onSelectCourse={(ou) => { setShowSemester(false); handleSelectCourse(ou); }}
          />
        </Suspense>
      )}

      {/* StudentOverviewPanel overlay — resumen general (vista SuperAdmin) */}
      {showOverviewPanel && userId && (
        <Suspense fallback={
          <div style={{ position: "fixed", inset: 0, zIndex: 300, background: "var(--bg)", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 13, color: "var(--muted)" }}>
            Cargando resumen general...
          </div>
        }>
          <StudentOverviewPanel
            userId={userId}
            onClose={() => setShowOverviewPanel(false)}
          />
        </Suspense>
      )}
    </div>
  );
}
