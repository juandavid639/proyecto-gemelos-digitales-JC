from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

#|----------------- Creación de tablas base ----------------------|

class Course(Base):
    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_unit_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Student(Base):
    __tablename__ = "students"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    brightspace_user_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Enrollment(Base):
    __tablename__ = "enrollments"
    __table_args__ = (
        UniqueConstraint("org_unit_id", "brightspace_user_id", name="uq_enrollment_course_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_unit_id: Mapped[int] = mapped_column(Integer, index=True)
    brightspace_user_id: Mapped[int] = mapped_column(Integer, index=True)
    role_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class GradeItem(Base):
    __tablename__ = "grade_items"
    # Sin esta restricción dos sincronizaciones simultáneas (dos tareas ECS)
    # duplicaban filas y desde ahí la sync del curso fallaba para siempre.
    __table_args__ = (
        UniqueConstraint("org_unit_id", "brightspace_grade_object_id", name="uq_grade_item_course_object"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_unit_id: Mapped[int] = mapped_column(Integer, index=True)
    brightspace_grade_object_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    max_points: Mapped[float | None] = mapped_column(Float, nullable=True)
    weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    due_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    end_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    grade_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    category_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    associated_tool_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    associated_tool_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DropboxFolder(Base):
    __tablename__ = "dropbox_folders"
    __table_args__ = (
        UniqueConstraint("org_unit_id", "brightspace_folder_id", name="uq_dropbox_folder_course_folder"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_unit_id: Mapped[int] = mapped_column(Integer, index=True)
    brightspace_folder_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    due_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    end_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    grade_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    category_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class OutcomeSet(Base):
    __tablename__ = "outcome_sets"
    __table_args__ = (
        UniqueConstraint("org_unit_id", "brightspace_outcome_set_id", name="uq_outcome_set_course_set"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_unit_id: Mapped[int] = mapped_column(Integer, index=True)
    brightspace_outcome_set_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    
class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_type: Mapped[str] = mapped_column(String(100), index=True)
    org_unit_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(50), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    inserted_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)


class SyncState(Base):
    __tablename__ = "sync_state"
    __table_args__ = (
        UniqueConstraint("sync_type", "org_unit_id", name="uq_sync_state_type_course"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_type: Mapped[str] = mapped_column(String(100), index=True)
    org_unit_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    watermark: Mapped[str | None] = mapped_column(Text, nullable=True)


class SyncError(Base):
    __tablename__ = "sync_errors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    sync_type: Mapped[str] = mapped_column(String(100), index=True)
    org_unit_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    entity_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    
class CourseMetricHistory(Base):
    """Un snapshot diario de métricas agregadas del curso (tendencias)."""
    __tablename__ = "course_metric_history"
    __table_args__ = (
        UniqueConstraint("org_unit_id", "snapshot_date", name="uq_course_metric_history_course_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_unit_id: Mapped[int] = mapped_column(Integer, index=True)
    snapshot_date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD
    avg_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    at_risk_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    coverage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_students: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class KnownUser(Base):
    """Usuario que ha iniciado sesión en G.D (persistente en Postgres).

    Reemplaza (con fallback) el JSON efímero known_users.json: el filesystem
    del contenedor ECS se borra en cada redeploy, esta tabla no.
    """
    __tablename__ = "known_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # "student" (solo in-app) | "staff" (recibe correo) — mismo criterio que user_registry
    audience: Mapped[str | None] = mapped_column(String(20), nullable=True)
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    login_count: Mapped[int] = mapped_column(Integer, default=0)


class LoginEvent(Base):
    """Un registro por cada ingreso (login OAuth) a G.D — historial de uso."""
    __tablename__ = "login_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(50), index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str | None] = mapped_column(String(100), nullable=True)
    logged_in_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class AppSession(Base):
    """Sesión OAuth persistida en Postgres (write-through desde app/state.py).

    La memoria del proceso sigue siendo el fast-path; esta tabla es el
    respaldo que permite que las sesiones sobrevivan redeploys/reinicios
    del backend (antes cada deploy deslogueaba a todos los usuarios).
    `data` guarda el dict completo de la sesión como JSON (tokens incluidos;
    la BD es privada — RDS en la VPC — y DATABASE_URL vive en Secrets Manager).
    """
    __tablename__ = "app_sessions"

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    data: Mapped[str] = mapped_column(Text)
    # Vencimiento del access_token (mismo criterio que la memoria: la sesión
    # deja de ser válida cuando expira el token, salvo refresh).
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    # Techo absoluto de vida de la fila (iat + SESSION_TTL) para el purge.
    purge_after: Mapped[datetime] = mapped_column(DateTime, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Announcement(Base):
    """Anuncio del administrador (persistente — antes JSON en fs efímero)."""
    __tablename__ = "announcements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    subject: Mapped[str] = mapped_column(String(255))
    message: Mapped[str] = mapped_column(Text)
    tag: Mapped[str | None] = mapped_column(String(50), nullable=True)
    author: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    recipient_count: Mapped[int] = mapped_column(Integer, default=0)


class BugReport(Base):
    """Reporte de error de un usuario (persistente — antes JSONL en fs efímero)."""
    __tablename__ = "bug_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    severity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    description: Mapped[str] = mapped_column(Text)
    user_id: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    user_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    context: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON


class StudentCourseMetricSnapshot(Base):
    __tablename__ = "student_course_metric_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "org_unit_id",
            "brightspace_user_id",
            name="uq_student_course_metric_snapshot_course_user",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_unit_id: Mapped[int] = mapped_column(Integer, index=True)
    brightspace_user_id: Mapped[int] = mapped_column(Integer, index=True)

    current_performance_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    coverage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)

    graded_items_count: Mapped[int] = mapped_column(Integer, default=0)
    total_items_count: Mapped[int] = mapped_column(Integer, default=0)

    not_submitted_weight_pct: Mapped[float] = mapped_column(Float, default=0.0)
    pending_submitted_weight_pct: Mapped[float] = mapped_column(Float, default=0.0)
    open_weight_pct: Mapped[float] = mapped_column(Float, default=0.0)

    overdue_count: Mapped[int] = mapped_column(Integer, default=0)
    pending_submitted_count: Mapped[int] = mapped_column(Integer, default=0)
    open_count: Mapped[int] = mapped_column(Integer, default=0)

    risk_level: Mapped[str | None] = mapped_column(String(50), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CoordinatorCourseSummary(Base):
    """Último resumen de actividad docente de un curso (vista de coordinador).

    Persistir el estado evita recalcularlo contra Brightspace en cada visita
    (cada resumen hace decenas de llamadas) y permite mostrar el global de
    cursos/semestres en la página principal sin esperar."""
    __tablename__ = "coordinator_course_summaries"

    org_unit_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    summary: Mapped[str] = mapped_column(Text)  # JSON del resumen completo
    generated_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CoordinatorSemesterCourses(Base):
    """Última lista de cursos de un semestre (la que ve el superadmin).

    Permite que los lectores de coordinación (COORDINATOR_VIEWER_IDS), sin
    permisos de lectura institucionales en Brightspace, vean el panel con los
    mismos cursos y el estado guardado de cada uno."""
    __tablename__ = "coordinator_semester_courses"

    semester_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    data: Mapped[str] = mapped_column(Text)  # JSON {semester, count, items}
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AssistantFeedback(Base):
    """Valoración 👍/👎 de una respuesta del asistente IA (para revisar la calidad)."""
    __tablename__ = "assistant_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(20))            # "course" | "student"
    org_unit_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    user_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    rating: Mapped[int] = mapped_column(Integer)               # 1 | -1
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class UserAccess(Base):
    """Bloqueo o suspensión de un usuario por el superadmin (app/services/user_access.py)."""
    __tablename__ = "user_access"

    user_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))          # blocked | suspended
    until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class UserRole(Base):
    """Rol institucional asignado por el superadmin (ver app/services/roles.py)."""
    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role", name="uq_user_role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(50), index=True)
    role: Mapped[str] = mapped_column(String(40))   # director_programa | vicerrectoria | lector_coordinacion
    scope: Mapped[str | None] = mapped_column(Text, nullable=True)   # JSON {"areas": [...], "categories": [...]}
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    granted_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AccessLog(Base):
    """Quién consultó datos de qué estudiante/curso (trazabilidad, Ley 1581)."""
    __tablename__ = "access_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    user_id: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    user_role: Mapped[str | None] = mapped_column(String(40), nullable=True)
    org_unit_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    student_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(80))
    path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)


class UsageQuota(Base):
    """Contador diario por usuario y tipo (ia, voz), compartido entre tareas."""
    __tablename__ = "usage_quota"

    user_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class AiJob(Base):
    """Reserva de una generación de IA en curso, compartida entre tareas ECS
    (ver app/services/job_lease.py). Se borra al terminar bien; con error
    queda status='error' para que todas las tareas lo informen."""
    __tablename__ = "ai_jobs"

    kind: Mapped[str] = mapped_column(String(40), primary_key=True)
    scope_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))              # generating | error
    lease_until: Mapped[datetime] = mapped_column(DateTime)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AiDocument(Base):
    """Texto generado por la IA y guardado para no regenerarlo en cada visita:
    resumen semanal de un curso, informe del semestre, borradores de alertas."""
    __tablename__ = "ai_documents"
    __table_args__ = (UniqueConstraint("kind", "scope_key", name="uq_ai_documents_kind_scope"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(40))
    scope_key: Mapped[str] = mapped_column(String(120))
    content: Mapped[str] = mapped_column(Text)
    meta: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON (uso de tokens, etc.)
    model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime, index=True)