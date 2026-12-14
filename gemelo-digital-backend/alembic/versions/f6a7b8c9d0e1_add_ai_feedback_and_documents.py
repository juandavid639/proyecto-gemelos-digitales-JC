"""add assistant_feedback y ai_documents (valoraciones y textos generados por IA)

Idempotente, igual que las revisiones anteriores.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-14

"""
from typing import Union, Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'f6a7b8c9d0e1'
down_revision: Union[str, Sequence[str], None] = 'e5f6a7b8c9d0'
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())

    if 'assistant_feedback' not in existing:
        op.create_table(
            'assistant_feedback',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('scope', sa.String(20), nullable=False),
            sa.Column('org_unit_id', sa.Integer(), nullable=True),
            sa.Column('user_id', sa.String(50), nullable=True),
            sa.Column('question', sa.Text(), nullable=False),
            sa.Column('answer', sa.Text(), nullable=False),
            sa.Column('rating', sa.Integer(), nullable=False),
            sa.Column('comment', sa.Text(), nullable=True),
            sa.Column('model', sa.String(80), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )
        op.create_index('ix_assistant_feedback_org_unit_id', 'assistant_feedback', ['org_unit_id'])
        op.create_index('ix_assistant_feedback_created_at', 'assistant_feedback', ['created_at'])

    if 'ai_documents' not in existing:
        op.create_table(
            'ai_documents',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('kind', sa.String(40), nullable=False),
            sa.Column('scope_key', sa.String(120), nullable=False),
            sa.Column('content', sa.Text(), nullable=False),
            sa.Column('meta', sa.Text(), nullable=True),
            sa.Column('model', sa.String(80), nullable=True),
            sa.Column('created_by', sa.String(50), nullable=True),
            sa.Column('generated_at', sa.DateTime(), nullable=False),
            sa.UniqueConstraint('kind', 'scope_key', name='uq_ai_documents_kind_scope'),
        )
        op.create_index('ix_ai_documents_generated_at', 'ai_documents', ['generated_at'])


def downgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if 'ai_documents' in existing:
        op.drop_index('ix_ai_documents_generated_at', table_name='ai_documents')
        op.drop_table('ai_documents')
    if 'assistant_feedback' in existing:
        op.drop_index('ix_assistant_feedback_created_at', table_name='assistant_feedback')
        op.drop_index('ix_assistant_feedback_org_unit_id', table_name='assistant_feedback')
        op.drop_table('assistant_feedback')
