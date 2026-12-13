"""成本核算 (#27): record every LLM/TTS/search call with estimated cost.

Attribution travels via a contextvar set by the task entry points
(user/run/research), so call sites deep in the pipeline need no plumbing.
Recording is best-effort: a bookkeeping failure must never fail generation.
Prices are estimates, configurable via env (see core/config.py).
"""
import contextvars
import logging
from contextlib import contextmanager

from app.core.config import settings

logger = logging.getLogger(__name__)

_context = contextvars.ContextVar('usage_context', default={})


def set_usage_context(**values):
    """Set attribution for subsequent calls in this task; returns reset token."""
    return _context.set({k: v for k, v in values.items() if v is not None})


@contextmanager
def usage_context(**values):
    token = set_usage_context(**values)
    try:
        yield
    finally:
        _context.reset(token)


def estimate_cost_cny(kind, *, prompt_tokens=0, completion_tokens=0, units=0, role=''):
    if kind == 'llm':
        if role == 'writer' and (settings.WRITER_PRICE_INPUT_PER_1K_CNY
                                 or settings.WRITER_PRICE_OUTPUT_PER_1K_CNY):
            price_in = settings.WRITER_PRICE_INPUT_PER_1K_CNY
            price_out = settings.WRITER_PRICE_OUTPUT_PER_1K_CNY
        else:
            price_in = settings.LLM_PRICE_INPUT_PER_1K_CNY
            price_out = settings.LLM_PRICE_OUTPUT_PER_1K_CNY
        return (prompt_tokens * price_in + completion_tokens * price_out) / 1000
    if kind == 'tts':
        return units / 10000 * settings.TTS_PRICE_PER_10K_CHARS_CNY
    if kind == 'search':
        return units * settings.SEARCH_PRICE_PER_QUERY_CNY
    return 0.0


async def record_usage(kind, *, model='', prompt_tokens=0, completion_tokens=0,
                       units=0, role=''):
    """Persist one usage row; never raises into the generation path."""
    try:
        from app.core.database import AsyncSessionLocal
        from app.models.usage import UsageRecord

        ctx = _context.get()
        async with AsyncSessionLocal() as db:
            db.add(UsageRecord(
                user_id=ctx.get('user_id'), run_id=ctx.get('run_id'),
                research_id=ctx.get('research_id'), kind=kind, model=model or '',
                prompt_tokens=int(prompt_tokens or 0),
                completion_tokens=int(completion_tokens or 0),
                units=float(units or 0),
                est_cost_cny=round(estimate_cost_cny(
                    kind, prompt_tokens=prompt_tokens or 0,
                    completion_tokens=completion_tokens or 0,
                    units=units or 0, role=role), 6),
            ))
            await db.commit()
    except Exception:  # noqa: BLE001 - bookkeeping must not break generation
        logger.warning('usage recording failed (kind=%s model=%s): table missing? run alembic upgrade head', kind, model)
