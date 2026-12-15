"""add coordinator_semester_courses (lista de cursos guardada por semestre)

Guarda la lista completa de cursos de cada semestre (la que consulta el
superadmin) para que los lectores de coordinación vean el panel sin permisos
de lectura institucionales en Brightspace. Idempotente, igual que las
revisiones anteriores.

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-12-15

"""
from typing import Union, Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'a7b8c9d0e1f2'
down_revision: Union[str, Sequence[str], None] = 'f6a7b8c9d0e1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if 'coordinator_semester_courses' not in existing:
        op.create_table(
            'coordinator_semester_courses',
            sa.Column('semester_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('data', sa.Text(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
        )


def downgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if 'coordinator_semester_courses' in existing:
        op.drop_table('coordinator_semester_courses')
