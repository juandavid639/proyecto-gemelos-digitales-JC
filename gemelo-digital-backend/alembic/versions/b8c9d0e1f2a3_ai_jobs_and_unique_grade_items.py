"""ai_jobs (reserva de generaciones de IA) y grade_items sin duplicados

- ai_jobs: con varias tareas ECS cada una lanzaba su propia generación del
  mismo informe; la reserva compartida lo evita (app/services/job_lease.py).
- grade_items: se borran duplicados (org_unit_id, brightspace_grade_object_id)
  conservando la fila más antigua y se agrega la restricción única.
Idempotente, igual que las revisiones anteriores.

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-12-16

"""
from typing import Union, Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'b8c9d0e1f2a3'
down_revision: Union[str, Sequence[str], None] = 'a7b8c9d0e1f2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    if 'ai_jobs' not in existing:
        op.create_table(
            'ai_jobs',
            sa.Column('kind', sa.String(40), primary_key=True),
            sa.Column('scope_key', sa.String(160), primary_key=True),
            sa.Column('status', sa.String(16), nullable=False),
            sa.Column('lease_until', sa.DateTime(), nullable=False),
            sa.Column('error', sa.Text(), nullable=True),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )

    if 'grade_items' in existing:
        uniques = {u['name'] for u in insp.get_unique_constraints('grade_items')}
        if 'uq_grade_item_course_object' not in uniques:
            op.execute(
                """
                DELETE FROM grade_items a
                 USING grade_items b
                 WHERE a.org_unit_id = b.org_unit_id
                   AND a.brightspace_grade_object_id = b.brightspace_grade_object_id
                   AND a.id > b.id
                """
            )
            op.create_unique_constraint(
                'uq_grade_item_course_object', 'grade_items',
                ['org_unit_id', 'brightspace_grade_object_id'],
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())
    if 'grade_items' in existing:
        uniques = {u['name'] for u in insp.get_unique_constraints('grade_items')}
        if 'uq_grade_item_course_object' in uniques:
            op.drop_constraint('uq_grade_item_course_object', 'grade_items', type_='unique')
    if 'ai_jobs' in existing:
        op.drop_table('ai_jobs')
