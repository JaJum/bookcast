"""Per-call usage/cost records for LLM, TTS and search (#27)."""
from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.core.database import Base


class UsageRecord(Base):
    __tablename__ = 'usage_records'

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=True, index=True)
    run_id = Column(Integer, ForeignKey('podcast_runs.id'), nullable=True, index=True)
    research_id = Column(Integer, ForeignKey('researches.id'), nullable=True, index=True)
    kind = Column(String(20), nullable=False, index=True)  # llm | tts | search
    model = Column(String(120), nullable=False, default='')
    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    units = Column(Float, nullable=False, default=0)  # TTS chars / search queries
    est_cost_cny = Column(Float, nullable=False, default=0)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
