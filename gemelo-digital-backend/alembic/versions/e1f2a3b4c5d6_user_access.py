"""user_access: bloqueo y suspensión de usuarios (control del administrador)

Acceso abierto para toda la comunidad CESA; el superadmin puede bloquear o
suspender (hasta una fecha) a usuarios puntuales.

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
Create Date: 2026-12-17

"""
from typing import Union, Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'e1f2a3b4c5d6'
down_revision: Union[str, Sequence[str], None] = 'd0e1f2a3b4c5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if 'user_access' not in existing:
        op.create_table(
            'user_access',
            sa.Column('user_id', sa.String(50), primary_key=True),
            sa.Column('status', sa.String(16), nullable=False),        # blocked | suspended
            sa.Column('until', sa.DateTime(), nullable=True),          # suspendido hasta (UTC)
            sa.Column('display_name', sa.String(200), nullable=True),
            sa.Column('updated_by', sa.String(50), nullable=True),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )


def downgrade() -> None:
    if 'user_access' in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table('user_access')
