"""user_roles, access_log y usage_quota (base técnica)

- user_roles: roles institucionales asignados por el superadmin
  (director_programa con alcance por áreas/categorías, vicerrectoria,
  lector_coordinacion). Reemplaza listas de IDs en variables de entorno.
- access_log: quién consultó datos de qué estudiante/curso y cuándo
  (Ley 1581: trazabilidad del acceso a datos personales).
- usage_quota: cuotas diarias por usuario (IA, voz) compartidas entre
  todas las tareas ECS.

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-12-17

"""
from typing import Union, Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'd0e1f2a3b4c5'
down_revision: Union[str, Sequence[str], None] = 'c9d0e1f2a3b4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if 'user_roles' not in existing:
        op.create_table(
            'user_roles',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('user_id', sa.String(50), nullable=False, index=True),
            sa.Column('role', sa.String(40), nullable=False),
            sa.Column('scope', sa.Text(), nullable=True),          # JSON {"areas": [...], "categories": [...]}
            sa.Column('display_name', sa.String(200), nullable=True),
            sa.Column('granted_by', sa.String(50), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('user_id', 'role', name='uq_user_role'),
        )
    if 'access_log' not in existing:
        op.create_table(
            'access_log',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('ts', sa.DateTime(), nullable=False, server_default=sa.func.now(), index=True),
            sa.Column('user_id', sa.String(50), nullable=True, index=True),
            sa.Column('user_role', sa.String(40), nullable=True),
            sa.Column('org_unit_id', sa.Integer(), nullable=True, index=True),
            sa.Column('student_id', sa.Integer(), nullable=True, index=True),
            sa.Column('action', sa.String(80), nullable=False),
            sa.Column('path', sa.String(255), nullable=True),
            sa.Column('status', sa.Integer(), nullable=True),
        )
    if 'usage_quota' not in existing:
        op.create_table(
            'usage_quota',
            sa.Column('user_key', sa.String(64), primary_key=True),
            sa.Column('day', sa.String(10), primary_key=True),
            sa.Column('kind', sa.String(20), primary_key=True),
            sa.Column('count', sa.Integer(), nullable=False, server_default='0'),
        )


def downgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    for t in ('usage_quota', 'access_log', 'user_roles'):
        if t in existing:
            op.drop_table(t)
