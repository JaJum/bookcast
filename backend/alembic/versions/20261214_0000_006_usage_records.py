"""Add usage_records table for 成本核算 (#27).

Forward-only and idempotent, matching revision 002's policy.
Revision ID: 006
Revises: 005
"""
from alembic import op
import sqlalchemy as sa

revision = '006'
down_revision = '005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'usage_records' in inspector.get_table_names():
        return
    if 'podcast_runs' not in inspector.get_table_names():
        import app.models  # noqa: F401  registers all models
        from app.core.database import Base
        Base.metadata.create_all(bind=bind, checkfirst=True)
        return
    op.create_table(
        'usage_records',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('run_id', sa.Integer(), sa.ForeignKey('podcast_runs.id'), nullable=True),
        sa.Column('research_id', sa.Integer(), sa.ForeignKey('researches.id'), nullable=True),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('model', sa.String(120), nullable=False, server_default=''),
        sa.Column('prompt_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('completion_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('units', sa.Float(), nullable=False, server_default='0'),
        sa.Column('est_cost_cny', sa.Float(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    for column in ('user_id', 'run_id', 'research_id', 'kind'):
        op.create_index(f'ix_usage_records_{column}', 'usage_records', [column])


def downgrade() -> None:
    raise NotImplementedError('forward-only migration policy')
