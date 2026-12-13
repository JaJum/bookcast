"""Add performance feedback columns to podcast_runs (#26).

Forward-only and idempotent, matching revision 002's policy.
Revision ID: 005
Revises: 004
"""
from alembic import op
import sqlalchemy as sa

revision = '005'
down_revision = '004'
branch_labels = None
depends_on = None

_COLUMNS = {
    'perf_views': sa.Integer(),
    'perf_likes': sa.Integer(),
    'perf_completion_rate': sa.Float(),
    'perf_recorded_at': sa.DateTime(),
}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'podcast_runs' not in inspector.get_table_names():
        import app.models  # noqa: F401  registers all models
        from app.core.database import Base
        Base.metadata.create_all(bind=bind, checkfirst=True)
        return
    present = {c['name'] for c in inspector.get_columns('podcast_runs')}
    for name, kind in _COLUMNS.items():
        if name not in present:
            op.add_column('podcast_runs', sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    raise NotImplementedError('forward-only migration policy')
