export function toDate(x) {
  const d = x ? new Date(x) : null;
  return d && !Number.isNaN(d.getTime()) ? d : null;
}

export function weeksBetween(start, end) {
  if (!start || !end) return 0;
  const ms = Math.max(0, end.getTime() - start.getTime());
  return ms / (7 * 24 * 60 * 60 * 1000);
}

export function clamp(n, a, b) {
  return Math.max(a, Math.min(b, n));
}

export function normStatus(x) {
  return String(x || "").toLowerCase().trim();
}

export function fmtPct(x) {
  if (x === null || x === undefined || Number.isNaN(Number(x))) return "—";
  return `${Number(x).toFixed(1)}%`;
}

export function fmtGrade10FromPct(pct) {
  if (pct === null || pct === undefined || Number.isNaN(Number(pct))) return "—";
  return (Number(pct) / 10).toFixed(1);
}

/**
 * Extrae descripciones planas de outcomeSets de Brightspace.
 *
 * Brightspace puede devolver los outcomes de varias formas:
 *   - Array top-level `outcomeSets` con cada set conteniendo `Outcomes`.
 *   - `outcomeSets` puede ser directamente un array plano de outcomes
 *     (cuando el curso hereda los RAs sin agruparlos en un set).
 *   - Cada outcome puede tener SubOutcomes/ChildOutcomes anidados que
 *     tambien son RAs vigentes (algunos cursos definen jerarquias).
 *
 * Se recorre recursivamente y se devuelven todas las descripciones no vacias
 * en el orden en que aparecen. Cursos como 41634 exponian los RAs solo
 * en el nivel anidado, por eso antes se veian vacios.
 */
export function flattenOutcomeDescriptions(payload) {
  const flat = [];
  if (!payload) return flat;

  const visit = (node) => {
    if (!node) return;
    if (Array.isArray(node)) {
      node.forEach(visit);
      return;
    }
    if (typeof node !== "object") return;

    const desc = node.Description ?? node.description;
    if (desc && String(desc).trim()) flat.push(String(desc).trim());

    // Recorrer contenedores comunes de outcomes en el arbol
    const children =
      node.Outcomes || node.outcomes ||
      node.SubOutcomes || node.subOutcomes ||
      node.ChildOutcomes || node.childOutcomes ||
      node.Children || node.children;
    if (children) visit(children);
  };

  // El payload puede llegar como {outcomeSets: [...]}, como array crudo o
  // como un solo set. Cubrimos las tres variantes.
  const sets = payload.outcomeSets ?? payload;
  visit(sets);

  // Dedupe manteniendo el orden — Brightspace a veces repite la misma
  // description por rubricas compartidas.
  const seen = new Set();
  return flat.filter((d) => {
    const key = d.toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function isVisibleContentItem(item) {
  if (!item || typeof item !== "object") return false;
  if (item.IsHidden === true) return false;
  return Number(item.Type) !== 0;
}

export function safeAvg(list) {
  // Nota (#16): se filtran null/undefined/"" ANTES de Number() porque
  // Number(null) === 0 — sin este filtro, un dato faltante contaba como 0
  // y arrastraba el promedio hacia abajo.
  const nums = (Array.isArray(list) ? list : [])
    .filter((x) => x !== null && x !== undefined && x !== "")
    .map((x) => Number(x))
    .filter((x) => Number.isFinite(x));
  if (!nums.length) return null;
  return nums.reduce((a, b) => a + b, 0) / nums.length;
}

export function pickCriticalMacroFromGemelo(g) {
  const arr = g?.macro?.units || g?.macroUnits || [];
  if (!Array.isArray(arr) || !arr.length) return null;
  const copy = arr
    .map((x) => ({ code: x.code, pct: Number(x.pct ?? x.avgPct ?? 0) }))
    .filter((x) => x.code);
  if (!copy.length) return null;
  copy.sort((a, b) => a.pct - b.pct);
  return copy[0];
}

// Umbrales de riesgo por defecto (en %), cuando el curso no tiene configuración.
export const DEFAULT_THRESHOLDS = { critical: 50, watch: 70 };

// Nota mínima aprobatoria en CESA: 6.0/10 = 60 %.
export const PASS_PCT = 60;

// "La nota" del estudiante: la calificación final calculada de Brightspace
// (finalGradePct) y, si el curso no la tiene configurada, el promedio de lo
// calificado (currentPerformancePct). Devuelve null si no hay ninguna.
export function gradePctOf(s) {
  return s?.finalGradePct ?? s?.currentPerformancePct ?? null;
}

// Lee un umbral numérico; si falta o no es válido usa el valor por defecto.
function thresholdValue(thresholds, key) {
  const v = thresholds?.[key];
  return v != null && Number.isFinite(Number(v)) ? Number(v) : DEFAULT_THRESHOLDS[key];
}

export function computeRiskFromPct(pct, thresholds = DEFAULT_THRESHOLDS) {
  if (pct == null || pct === "" || Number.isNaN(Number(pct))) return "pending";
  const p = Number(pct);
  if (p < thresholdValue(thresholds, "critical")) return "alto";
  if (p < thresholdValue(thresholds, "watch")) return "medio";
  return "bajo";
}

// Riesgo de una fila/gemelo: usa el riesgo ya calculado (s.risk) si existe;
// si no, lo calcula a partir de la nota (gradePctOf) con los umbrales dados.
export function riskOf(s, thresholds = DEFAULT_THRESHOLDS) {
  const r = String(s?.risk || "").toLowerCase();
  if (r === "alto" || r === "medio" || r === "bajo" || r === "pending") return r;
  return computeRiskFromPct(gradePctOf(s), thresholds);
}

// ¿La nota (en %) alcanza el mínimo aprobatorio (PASS_PCT)?
export function isApprovedPct(pct) {
  return pct != null && pct !== "" && Number.isFinite(Number(pct)) && Number(pct) >= PASS_PCT;
}

// Bandas (en escala 0-10) del histograma "Distribución de calificaciones".
// La banda superior es cerrada: un 10.0 cuenta en "9–10".
export const GRADE_BANDS = [
  { key: "9-10", label: "9–10", min: 9, max: 10 },
  { key: "8-9",  label: "8–9",  min: 8, max: 9 },
  { key: "7-8",  label: "7–8",  min: 7, max: 8 },
  { key: "6-7",  label: "6–7",  min: 6, max: 7 },
  { key: "5-6",  label: "5–6",  min: 5, max: 6 },
  { key: "lt5",  label: "<5",   min: 0, max: 5 },
];

// Cuenta cuántas filas caen en cada banda de GRADE_BANDS según gradePctOf.
// Devuelve un objeto { [band.key]: count }. Las filas sin nota no cuentan.
export function countGradeBands(rows) {
  const counts = Object.fromEntries(GRADE_BANDS.map((b) => [b.key, 0]));
  for (const s of Array.isArray(rows) ? rows : []) {
    const pct = gradePctOf(s);
    if (pct == null || !Number.isFinite(Number(pct))) continue;
    const g = Number(pct) / 10;
    const band = GRADE_BANDS.find((b) =>
      b.min === 0 ? g < b.max : b.max >= 10 ? g >= b.min : g >= b.min && g < b.max
    );
    if (band) counts[band.key]++;
  }
  return counts;
}

export function suggestRouteForStudent(s, thresholds = DEFAULT_THRESHOLDS) {
  const risk = riskOf(s, thresholds);
  const gp = gradePctOf(s);
  const perf = gp != null && Number.isFinite(Number(gp)) ? Number(gp) : null;
  const watch = thresholdValue(thresholds, "watch");
  const cov = s?.coveragePct != null ? Number(s.coveragePct) : null;

  if (cov != null && cov < 40) {
    return {
      id: "route_coverage",
      title: "Ruta 0 — Activar evidencia",
      summary: "Priorizar calificación de evidencias pendientes.",
      actions: [
        "Identificar 1 evidencia crítica y publicarla esta semana",
        "Acordar fecha de entrega con el estudiante",
      ],
    };
  }

  if (risk === "alto") {
    return {
      id: "route_high_risk",
      title: "Ruta 1 — Recuperación",
      summary: "Intervención inmediata con plan corto (7 días).",
      actions: [
        "Reunión 1:1 (15 min) para acordar objetivo semanal",
        "Actividad de refuerzo o re-entrega enfocada en el error",
        "Retroalimentación concreta + checklist de mejora",
      ],
    };
  }

  if (risk === "medio" || (perf != null && perf < watch)) {
    const macro = s?.mostCriticalMacro?.code;
    return {
      id: "route_watch",
      title: "Ruta 2 — Ajuste dirigido",
      summary: macro ? `Enfoque: ${macro} (${fmtPct(s?.mostCriticalMacro?.pct)})` : "Enfoque: desempeño general",
      actions: [
        "Microtarea guiada (30–45 min) sobre el punto débil",
        "Ejemplo resuelto + plantilla de entrega",
        "Seguimiento en próxima evidencia",
      ],
    };
  }

  return {
    id: "route_ok",
    title: "Ruta 3 — Mantener desempeño",
    summary: "Sostener ritmo y calidad.",
    actions: ["Mantener entregas a tiempo", "Extensión opcional: reto avanzado"],
  };
}

export function contentRhythmStatus(progressRatio) {
  const COLORS = { pending: "#98A2B3", critical: "#D92D20", watch: "#F79009", ok: "#12B76A" };
  if (progressRatio == null) {
    return { status: "pending", color: COLORS.pending, bg: "var(--pending-bg)", label: "Pendiente" };
  }
  if (progressRatio < 0.8) {
    return { status: "critico", color: COLORS.critical, bg: "var(--critical-bg)", label: "Crítico" };
  }
  if (progressRatio < 1.0) {
    return { status: "observacion", color: COLORS.watch, bg: "var(--watch-bg)", label: "En seguimiento" };
  }
  return { status: "solido", color: COLORS.ok, bg: "var(--ok-bg)", label: "Óptimo" };
}

/**
 * Tipo de archivo según la extensión presente en una URL o título (en
 * minúsculas). Devuelve null si no corresponde a un archivo conocido.
 * NO clasifica .html — las páginas se tratan aparte en contentTypeLabel.
 */
/**
 * Tipo "documento" (PDF, Word, Excel, PowerPoint) según la URL o el título
 * (en minúsculas). Estos tipos cuentan SIN IMPORTAR dónde estén alojados:
 * un enlace a un PDF en cualquier parte cuenta como PDF (taxonomía acordada
 * el 18 ago 2026). Devuelve null si no es un documento conocido.
 */
export function docTypeFromUrl(s) {
  if (!s) return null;
  if (s.includes(".pdf")) return "PDF";
  if (/\.(docx?|rtf)(\?|$|\b)/.test(s)) return "Word";
  if (/\.(xlsx?|csv)(\?|$|\b)/.test(s)) return "Excel";
  if (/\.(pptx?|ppsx?)(\?|$|\b)/.test(s)) return "PowerPoint";
  // Enlaces compartidos de OneDrive/SharePoint: no traen extensión — el
  // tipo va codificado en la ruta (:b: = PDF, :w: = Word, :x: = Excel,
  // :p: = PowerPoint).
  if (/sharepoint\.com\/:b:|1drv\.ms\/b\//.test(s)) return "PDF";
  if (/sharepoint\.com\/:w:|1drv\.ms\/w\//.test(s)) return "Word";
  if (/sharepoint\.com\/:x:|1drv\.ms\/x\//.test(s)) return "Excel";
  if (/sharepoint\.com\/:p:|1drv\.ms\/p\//.test(s)) return "PowerPoint";
  return null;
}

/**
 * Tipo "multimedia" (Audios, Videos) según la extensión. Solo cuenta para
 * archivos CARGADOS EN BRIGHTSPACE — un video externo (YouTube, etc.) es un
 * Enlace, no un Video (taxonomía acordada el 18 ago 2026 para evitar
 * ambigüedades). El llamador decide si la URL es interna.
 */
export function mediaTypeFromUrl(s) {
  if (!s) return null;
  if (/\.(mp3|wav|ogg|m4a|aac|wma)(\?|$|\b)/.test(s)) return "Audios";
  if (/\.(mp4|mov|avi|webm|mkv|wmv|flv)(\?|$|\b)/.test(s)) return "Videos";
  return null;
}

// URL alojada fuera de Brightspace (los dominios *.brightspace.com cuentan
// como internos aunque la URL sea absoluta).
function isExternalHost(u) {
  return /^https?:/.test(u) && !/\.brightspace\.com\//.test(u);
}

// Quicklink de Brightspace hacia una ACTIVIDAD del propio curso (foro,
// asignación, quiz, encuesta, LTI…): no es un recurso educativo ni un
// enlace a página externa.
function isActivityQuickLink(u) {
  return /quicklink\.d2l\?[^#]*type=(discuss|dropbox|quiz|survey|checklist|chat|ep|lti)/.test(u);
}

/**
 * Categoría de un recurso educativo publicado en los módulos de contenido.
 *
 * Taxonomía definitiva (acordada con el usuario el 18 ago 2026):
 * - PDF / Word / Excel / PowerPoint: archivo cargado O enlace que lleva a
 *   uno, alojado en cualquier parte.
 * - Audios / Videos: solo archivos cargados en Brightspace (un video de
 *   YouTube es un Enlace).
 * - "Enlace": enlaces a páginas externas (YouTube, sitios web…).
 * - "HTML": únicamente las páginas creadas dentro de Brightspace
 *   ("Crear nuevo → Página").
 * - Todo lo demás (imágenes, zips, enlaces a actividades del curso como
 *   foros o quizzes, etc.): "Otros".
 */
export function contentTypeLabel(title, url, topicType) {
  const u = String(url || "").toLowerCase();
  const doc = docTypeFromUrl(u);
  if (doc) return doc;
  if (isActivityQuickLink(u)) return "Otros";
  if (!isExternalHost(u)) {
    const media = mediaTypeFromUrl(u);
    if (media) return media;
  }
  const isLink = Number(topicType) === 3 || /^https?:/.test(u);
  if (isLink) return "Enlace";
  if (/\.html?(\?|$|\b)/.test(u)) return "HTML";
  const t = String(title || "").toLowerCase();
  const fromTitle = docTypeFromUrl(t) || mediaTypeFromUrl(t);
  if (fromTitle) return fromTitle;
  if (/\.html?(\?|$|\b)/.test(t)) return "HTML";
  if (/https?:|www\.|link|enlace/.test(t)) return "Enlace";
  return "Otros";
}

/**
 * Total y desglose por tipo de los recursos educativos publicados.
 *
 * Cuenta cada recurso visible del árbol de contenido una sola vez, y además:
 * - Los ARCHIVOS enlazados dentro de las páginas del curso (EmbeddedLinks
 *   que trae /content/topics): una página con 7 enlaces a 7 PDFs suma la
 *   página (HTML) y los 7 PDFs. Los enlaces a sitios web escritos dentro
 *   de una página no se cuentan.
 * - Los enlaces publicados en la DESCRIPCIÓN de las unidades (moduleLinks):
 *   a un archivo cuentan por su tipo; a una página web cuentan como
 *   "Enlace" — están publicados a la vista del estudiante, igual que un
 *   recurso del árbol.
 * Dedupe global: un mismo destino enlazado en varias páginas/unidades, o
 * publicado además como recurso propio, cuenta una sola vez.
 */
export function countEducationalResources(topics, moduleLinks) {
  const norm = (s) => String(s || "").toLowerCase().trim();
  const counts = {};
  let total = 0;
  // Los quicklinks de Brightspace comparten TODOS la misma ruta
  // (/d2l/common/dialogs/quickLink/quickLink.d2l) y el recurso real va en el
  // query (fileId). Para ellos la URL sin query no identifica nada: usarla
  // en el dedupe hacía descartar como "ya contados" todos los quicklinks de
  // las unidades cuando existía un recurso-quicklink en el árbol.
  const isSharedDialogPath = (u) => u.split("?")[0].endsWith("/quicklink.d2l");
  const topicUrls = new Set();
  const topicById = new Map();
  for (const t of topics || []) {
    if (t?.Id != null) topicById.set(String(t.Id), t);
    if (t?.IsHidden === true) continue;
    if (t?.Url) {
      const u = norm(t.Url);
      topicUrls.add(u);
      if (!isSharedDialogPath(u)) topicUrls.add(u.split("?")[0]);
    }
    const label = contentTypeLabel(t?.Title, t?.Url, t?.TopicType);
    counts[label] = (counts[label] || 0) + 1;
    total += 1;
  }
  // Enlace interno de Brightspace a un recurso del propio curso (viewContent
  // o lessons/topics): se resuelve al recurso real por su Id para
  // clasificarlo por su tipo y no contarlo doble si ya está en el árbol.
  const internalTopicFor = (h) => {
    const m = h.match(/\/viewcontent\/(\d+)/) || h.match(/\/lessons\/\d+\/topics\/(\d+)/);
    return m ? topicById.get(m[1]) : null;
  };
  const seenLinks = new Set();
  const countLink = (href, { webCountsAsEnlace }) => {
    const h = norm(href);
    if (!h || seenLinks.has(h)) return;
    seenLinks.add(h);
    if (topicUrls.has(h) || (!isSharedDialogPath(h) && topicUrls.has(h.split("?")[0]))) return;
    if (isActivityQuickLink(h)) return; // enlaces a actividades: no cuentan
    const target = internalTopicFor(h);
    if (target) {
      if (target.IsHidden === true) {
        // recurso oculto publicado vía enlace: cuenta por su tipo real
        const label = contentTypeLabel(target.Title, target.Url, target.TopicType);
        counts[label] = (counts[label] || 0) + 1;
        total += 1;
      }
      return; // visible: ya contado como recurso del árbol
    }
    const label = docTypeFromUrl(h)
      || (!isExternalHost(h) ? mediaTypeFromUrl(h) : null)
      || (webCountsAsEnlace ? "Enlace" : null);
    if (!label) return;
    counts[label] = (counts[label] || 0) + 1;
    total += 1;
  };
  for (const t of topics || []) {
    if (t?.IsHidden === true || !Array.isArray(t?.EmbeddedLinks)) continue;
    for (const href of t.EmbeddedLinks) {
      countLink(href, { webCountsAsEnlace: false });
    }
  }
  for (const href of moduleLinks || []) {
    countLink(href, { webCountsAsEnlace: true });
  }
  const breakdown = Object.entries(counts)
    .map(([label, count]) => ({ label, count }))
    .sort((a, b) => b.count - a.count);
  return { total, breakdown };
}

/**
 * Parse a Brightspace grade item formula to extract the evidence names it
 * references.
 *
 * Example:
 *   AVG{ [Actividad I-1 - IA y Derechos de Autor.Puntos recibidos],
 *        [Actividad I-2 - ¿Listos para lanzar un chatbot?.Puntos recibidos] }
 *
 * Returns: ["Actividad I-1 - IA y Derechos de Autor",
 *           "Actividad I-2 - ¿Listos para lanzar un chatbot?"]
 */
export function parseFormulaReferences(formula) {
  if (!formula || typeof formula !== "string") return [];
  let decoded = formula;
  try {
    if (typeof document !== "undefined") {
      const txt = document.createElement("textarea");
      txt.innerHTML = formula;
      decoded = txt.value;
    }
  } catch { /* sin DOM utilizable: se usa la fórmula sin decodificar */ }
  const re = /\[([^\]]+?)\.(?:Puntos recibidos|Points Received|Puntos Recibidos|Puntos|Points|Calificaci[óo]n|Grade|Score|Max Points|Puntaje)\]/gi;
  const names = [];
  let m;
  while ((m = re.exec(decoded)) !== null) {
    const name = m[1].trim();
    if (name && !names.includes(name)) names.push(name);
  }
  if (names.length === 0) {
    const re2 = /\[([^\]]+?)\]/g;
    while ((m = re2.exec(decoded)) !== null) {
      const name = m[1].trim();
      if (name && /[A-Za-zÁÉÍÓÚáéíóúÑñ]/.test(name) && !names.includes(name)) {
        names.push(name);
      }
    }
  }
  return names;
}

/**
 * Build "corte groups" for the Resumen por Cortes section.
 *
 * Returns: [
 *   {
 *     id: string,            // unique key
 *     name: string,          // group title
 *     period: number|null,   // cortePeriod if we can infer one
 *     aggregates: Evidence[],// corte summary items (Formula / isCorte)
 *     components: Evidence[],// the individual evidences that make up the corte
 *   },
 *   ...
 * ]
 *
 * Priority:
 *   1. If gradeCategories[] is provided (category-based grouping, most reliable):
 *      each category becomes a group. Items inside are split into
 *      aggregates (isCorte OR gradeType=Formula) vs components (the rest).
 *      Categories that contain no meaningful content are skipped.
 *
 *   2. Fallback for courses WITHOUT categories but with formula text:
 *      parse each corte's formula references (via matchEvidencesByFormula).
 *
 *   3. Last-resort fallback: if there's only ONE corte in the whole course
 *      and no categories, put every non-corte evidence under it. Better than
 *      showing an empty group (pattern common when course uses a Formula
 *      item that Brightspace doesn't expose the formula text for).
 */
// Regla de cortes igual a la del backend (text_utils.corte_label_period),
// revisada sobre 38 cursos reales de 202620: una categoría o ítem es un corte
// solo si su nombre es la etiqueta del corte ("Corte 1", "PRIMER CORTE",
// "CORTE UNO", "Total Corte 1", "Nota Cierre Primer Corte", "DEFINITIVA CORTE 1",
// "Corte I", "Corte Único", "FIRST TERM"). Las categorías o actividades que solo
// MENCIONAN el corte ("Trabajos Corte 1", "Taller primer corte", "C1 - Tareas")
// no lo son. Devuelve el período (1..3) o null: el backend solo maneja los
// cortes 1-3, así que "Corte 4", "Corte IV", "Cuarto corte" o "C4" no cuentan.
const CORTE_ORDINALS = {
  1: 1, i: 1, uno: 1, primer: 1, primero: 1, primera: 1, "1er": 1, "1ro": 1, unico: 1, first: 1, "1st": 1,
  2: 2, ii: 2, dos: 2, segundo: 2, segunda: 2, "2do": 2, second: 2, "2nd": 2,
  3: 3, iii: 3, tres: 3, tercer: 3, tercero: 3, tercera: 3, "3er": 3, "3ro": 3, third: 3, "3rd": 3,
};
const CORTE_LABEL_RE = new RegExp(
  "^(?:nota\\s+|total\\s+|calificacion\\s+|definitiva\\s+)?(?:de\\s+)?(?:cierre\\s+)?(?:del?\\s+)?"
  + "(?:"
  + "(?:corte|cohorte)\\s*(?:n\\s*)?([1-3]|i{1,3}|uno|dos|tres|unico)"
  + "|(primer|primero|primera|segundo|segunda|tercer|tercero|tercera|1er|1ro|2do|3er|3ro)\\s+(?:corte|cohorte)"
  + "|c([1-3])"
  + "|(first|second|third|1st|2nd|3rd)\\s+term"
  + "|term\\s*([1-3])"
  + ")"
  + "(?:\\s+(?:\\d+(?:\\s+\\d+)?|final|total|definitivo|definitiva))*$",
);

function normCorteLabel(name) {
  return String(name || "")
    .replace(/<[^>]+>/g, " ")
    .normalize("NFKD").replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/\([^)]*\)/g, " ")
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
    .replace(/\s+/g, " ");
}

export function detectCortePeriod(name) {
  if (!name) return null;
  const m = normCorteLabel(name).match(CORTE_LABEL_RE);
  if (!m) return null;
  const word = m[1] || m[2] || m[3] || m[4] || m[5];
  return CORTE_ORDINALS[word] ?? null;
}

export function buildCorteGroups(evidences, gradeCategories) {
  const list = Array.isArray(evidences) ? evidences : [];
  if (list.length === 0) return [];

  // ── Path 1: categories (ONLY those named "Corte N") ──────────────────
  // When the course uses categories, we ONLY surface those whose name
  // matches a "Corte N" pattern (Corte 1, Primer corte, C2, Corte dos...).
  // Any other category (Tareas, Quizzes, etc.) is skipped because the user
  // wants the Resumen section to focus on the actual grading periods.
  const cats = Array.isArray(gradeCategories) ? gradeCategories : [];
  if (cats.length > 0) {
    const groups = [];
    const byId = new Map();
    for (const e of list) byId.set(String(e.gradeObjectId), e);

    for (const cat of cats) {
      const period = detectCortePeriod(cat?.name);
      if (period == null) continue;   // skip non-corte categories

      const ids = Array.isArray(cat?.itemIds) ? cat.itemIds : [];
      const itemsInCat = ids
        .map((id) => byId.get(String(id)))
        .filter(Boolean);
      if (itemsInCat.length === 0) continue;

      const aggregates = itemsInCat.filter(
        (e) => e.isCorte === true || String(e.gradeType || "").toLowerCase() === "formula"
      );
      const components = itemsInCat.filter(
        (e) => e.isCorte !== true && String(e.gradeType || "").toLowerCase() !== "formula"
      );

      if (aggregates.length === 0 && components.length === 0) continue;

      groups.push({
        id: `cat-${cat.id}`,
        name: cat.name || `Corte ${period}`,
        period,
        aggregates,
        components,
      });
    }

    if (groups.length > 0) {
      // Sort: by inferred period (if any), then by name
      groups.sort((a, b) => {
        const pa = a.period ?? 99;
        const pb = b.period ?? 99;
        if (pa !== pb) return pa - pb;
        return String(a.name).localeCompare(String(b.name), "es");
      });
      return groups;
    }
  }

  // ── Path 2: no categories — use the API ORDER to bucket items ────────
  // Brightspace returns grade items in gradebook display order. Rollup
  // items (Formula / Corte) appear AFTER the assignments they aggregate:
  //
  //   Actividad I-1, Actividad I-2, ..., Actividad I_5, [Corte 1],
  //   Actividad I-6, Actividad I-7, Actividad II-2, [Corte 2], ...
  //
  // So we walk the list, accumulate non-rollup items into a bucket, and
  // flush the bucket every time we hit a rollup. This is the most
  // reliable mapping when the API doesn't expose formula text.
  const isRollup = (e) =>
    e?.isCorte === true ||
    String(e?.gradeType || "").toLowerCase() === "formula";

  const rollups = list.filter(isRollup);
  if (rollups.length > 0) {
    const groups = [];
    let bucket = [];
    let periodCounter = 0;
    for (const e of list) {
      if (isRollup(e)) {
        periodCounter += 1;
        // Try formula-text matching first (if available) — more precise
        const fromFormula = matchEvidencesByFormula(e, list.filter((x) => !isRollup(x)));
        const components = fromFormula.length > 0 ? fromFormula : bucket;
        groups.push({
          id: `corte-${e.gradeObjectId}`,
          name: e.name || `Sección ${periodCounter}`,
          period: e.cortePeriod ?? periodCounter,
          aggregates: [e],
          components,
        });
        bucket = [];
      } else {
        bucket.push(e);
      }
    }
    // Any non-rollup items left after the LAST rollup are "work not yet
    // assigned to a corte" — show them as a tail group so the user sees them.
    if (bucket.length > 0) {
      groups.push({
        id: "tail-unassigned",
        name: "Sin corte asignado",
        period: null,
        aggregates: [],
        components: bucket,
      });
    }
    return groups;
  }

  // No rollups at all → nothing to show in this section
  return [];
}

/**
 * Given a formula-based corte item and the full evidence list, return the
 * matching evidences referenced by the formula.
 */
export function matchEvidencesByFormula(corteItem, allEvidences) {
  const refs = parseFormulaReferences(corteItem?.formula);
  if (refs.length === 0) return [];
  const list = Array.isArray(allEvidences) ? allEvidences : [];
  const norm = (s) => String(s || "").toLowerCase().trim();
  const out = [];
  const seen = new Set();
  for (const ref of refs) {
    const r = norm(ref);
    let hit = list.find((e) => norm(e.name) === r);
    if (!hit) hit = list.find((e) => norm(e.name).startsWith(r));
    if (!hit) hit = list.find((e) => norm(e.name).includes(r) || r.includes(norm(e.name)));
    if (hit && !seen.has(hit.gradeObjectId)) {
      out.push(hit);
      seen.add(hit.gradeObjectId);
    }
  }
  return out;
}
