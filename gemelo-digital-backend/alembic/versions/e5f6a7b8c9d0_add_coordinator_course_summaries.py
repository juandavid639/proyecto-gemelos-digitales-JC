"""add coordinator_course_summaries (último resumen persistido por curso)

Guarda el resumen de actividad docente de cada curso para no recalcularlo
contra Brightspace en cada visita del coordinador y para alimentar el global
de la página principal. Idempotente, igual que d4e5f6a7b8c9.

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-14

"""
from typing import Union, Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'e5f6a7b8c9d0'
down_revision: Union[str, Sequence[str], None] = 'd4e5f6a7b8c9'
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if 'coordinator_course_summaries' not in existing:
        op.create_table(
            'coordinator_course_summaries',
            sa.Column('org_unit_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('summary', sa.Text(), nullable=False),
            sa.Column('generated_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
        )
        op.create_index(
            'ix_coordinator_course_summaries_generated_at',
            'coordinator_course_summaries',
            ['generated_at'],
        )


def downgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if 'coordinator_course_summaries' in existing:
        op.drop_index(
            'ix_coordinator_course_summaries_generated_at',
            table_name='coordinator_course_summaries',
        )
        op.drop_table('coordinator_course_summaries')
