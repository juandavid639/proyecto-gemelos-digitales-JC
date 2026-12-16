"""Recalcular datos guardados con las reglas anteriores (fases 2 a 6)

La nota y el riesgo cambiaron (nota final de Brightspace, umbrales del curso,
promedio sin bonos ni subtotales, riesgo de coordinación por nota final). Lo
guardado antes no se borra: se marca como viejo para que se recalcule solo en
la próxima visita.
- coordinator_course_summaries y student_course_metric_snapshots: fecha de
  generación al epoch → se sirven como "desactualizados" y se recalculan.
- ai_documents (resumen semanal e informe del semestre): se borran los
  generados antes de esta migración; se regeneran a pedido.
- course_metric_history NO se toca: es el histórico diario (el gráfico de
  tendencias mostrará el cambio de regla ese día).
Idempotente en la práctica: volver a correrla solo vuelve a marcar.

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-16

"""
from typing import Union, Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, Sequence[str], None] = 'b8c9d0e1f2a3'
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if 'coordinator_course_summaries' in existing:
        op.execute("UPDATE coordinator_course_summaries SET generated_at = '1970-01-01'")
    if 'student_course_metric_snapshots' in existing:
        op.execute("UPDATE student_course_metric_snapshots SET updated_at = '1970-01-01'")
    if 'ai_documents' in existing:
        op.execute(
            "DELETE FROM ai_documents WHERE kind IN ('course_weekly', 'semester_report') "
            "AND generated_at < (now() AT TIME ZONE 'utc')"
        )


def downgrade() -> None:
    # Datos derivados: no hay nada que restaurar (se recalculan solos).
    pass
