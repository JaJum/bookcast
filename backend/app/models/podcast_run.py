"""Persist a podcast-production run and its review history."""
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.sql import func

from app.core.database import Base


class PodcastRun(Base):
    __tablename__ = "podcast_runs"

    id = Column(Integer, primary_key=True, index=True)
    research_id = Column(Integer, ForeignKey("researches.id"), nullable=False, index=True)
    status = Column(String(30), nullable=False, default="queued")
    current_step = Column(String(100), nullable=True)
    request = Column(JSON, nullable=False)
    result = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    audio_status = Column(String(30), nullable=True)
    audio_step = Column(String(100), nullable=True)
    audio_error = Column(Text, nullable=True)
    audio_voices = Column(JSON, nullable=True)
    audio_file = Column(String(150), nullable=True)
    batch_id = Column(String(36), nullable=True, index=True)
    batch_index = Column(Integer, nullable=True)
    favorite = Column(Boolean, nullable=False, default=False, server_default='0')
    # 数据回流 (#26): creator-entered real-world performance after publishing.
    perf_views = Column(Integer, nullable=True)
    perf_likes = Column(Integer, nullable=True)
    perf_completion_rate = Column(Float, nullable=True)  # percent, 0-100
    perf_recorded_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    completed_at = Column(DateTime, nullable=True)
