"""Add favorite flag to podcast_runs for 稿件历史库收藏 (#24).

Forward-only and idempotent, matching revision 002's policy.
Revision ID: 004
Revises: 003
"""
from alembic import op
import sqlalchemy as sa

revision = '004'
down_revision = '003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'podcast_runs' not in inspector.get_table_names():
        import app.models  # noqa: F401  registers all models
        from app.core.database import Base
        Base.metadata.create_all(bind=bind, checkfirst=True)
        return
    present = {c['name'] for c in inspector.get_columns('podcast_runs')}
    if 'favorite' not in present:
        op.add_column('podcast_runs', sa.Column(
            'favorite', sa.Boolean(), nullable=False, server_default='0'))


def downgrade() -> None:
    raise NotImplementedError('forward-only migration policy')
