"""Add batch (series) columns to podcast_runs for 合集批量生成 (#23).

Forward-only and idempotent, matching revision 002's policy.
Revision ID: 003
Revises: 002
"""
from alembic import op
import sqlalchemy as sa

revision = '003'
down_revision = '002'
branch_labels = None
depends_on = None

COLUMNS = [('batch_id', sa.String(36)), ('batch_index', sa.Integer())]


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'podcast_runs' not in inspector.get_table_names():
        import app.models  # noqa: F401  registers all models
        from app.core.database import Base
        Base.metadata.create_all(bind=bind, checkfirst=True)
        return
    present = {c['name'] for c in inspector.get_columns('podcast_runs')}
    for name, kind in COLUMNS:
        if name not in present:
            op.add_column('podcast_runs', sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    raise NotImplementedError('forward-only migration policy')
