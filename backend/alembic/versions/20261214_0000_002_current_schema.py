"""Bring schema to current models (users/podcast/audio columns etc).

Forward-only. Idempotent: safe on databases created by create_all +
runtime ALTER as well as on a fresh 001 database.
Revision ID: 002
Revises: 001
"""
from alembic import op
import sqlalchemy as sa

revision = '002'
down_revision = '001'
branch_labels = None
depends_on = None

COLUMNS = {
    'book_lists': [('user_id', sa.Integer())],
    'theme_searches': [('user_id', sa.Integer()), ('job_id', sa.String(64))],
    'researches': [('job_id', sa.String(64))],
    'podcast_runs': [('audio_status', sa.String(30)), ('audio_step', sa.String(100)),
                     ('audio_error', sa.Text()), ('audio_voices', sa.JSON()),
                     ('audio_file', sa.String(150))],
}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())
    # Create any model tables missing from 001 (users, podcast_runs, ...).
    import app.models  # noqa: F401  registers all models
    from app.core.database import Base
    Base.metadata.create_all(bind=bind, checkfirst=True)
    inspector = sa.inspect(bind)
    for table, columns in COLUMNS.items():
        if table not in inspector.get_table_names():
            continue
        present = {c['name'] for c in inspector.get_columns(table)}
        for name, kind in columns:
            if name not in present:
                op.add_column(table, sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    raise NotImplementedError('forward-only migration policy')
