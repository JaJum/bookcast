"""成本核算汇总 (#27): per-user and per-task estimated spend."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user, owned_podcast
from app.core.config import settings
from app.core.database import get_db
from app.models.podcast_run import PodcastRun
from app.models.usage import UsageRecord
from app.models.user import User

router = APIRouter(prefix='/usage', tags=['usage'], dependencies=[Depends(current_user)])

_TOTALS = (func.count(UsageRecord.id), func.coalesce(func.sum(UsageRecord.prompt_tokens), 0),
           func.coalesce(func.sum(UsageRecord.completion_tokens), 0),
           func.coalesce(func.sum(UsageRecord.units), 0),
           func.coalesce(func.sum(UsageRecord.est_cost_cny), 0))


def _totals(row):
    calls, prompt, completion, units, cost = row
    return {'calls': calls, 'prompt_tokens': prompt, 'completion_tokens': completion,
            'total_tokens': prompt + completion, 'units': round(units, 2),
            'est_cost_cny': round(cost, 4)}


@router.get('/summary')
async def usage_summary(db: AsyncSession = Depends(get_db),
                        user: User = Depends(current_user)):
    """当前用户总成本 + 按类型/模型/任务（单集）拆分。"""
    mine = UsageRecord.user_id == user.id
    total = _totals((await db.execute(select(*_TOTALS).where(mine))).one())
    by_kind = [{'kind': kind, **_totals(row)} for kind, *row in (await db.execute(
        select(UsageRecord.kind, *_TOTALS).where(mine)
        .group_by(UsageRecord.kind).order_by(func.sum(UsageRecord.est_cost_cny).desc()))).all()]
    by_model = [{'kind': kind, 'model': model, **_totals(row)}
                for kind, model, *row in (await db.execute(
                    select(UsageRecord.kind, UsageRecord.model, *_TOTALS).where(mine)
                    .group_by(UsageRecord.kind, UsageRecord.model)
                    .order_by(func.sum(UsageRecord.est_cost_cny).desc()).limit(20))).all()]
    run_rows = (await db.execute(
        select(UsageRecord.run_id, *_TOTALS).where(mine, UsageRecord.run_id.is_not(None))
        .group_by(UsageRecord.run_id)
        .order_by(func.sum(UsageRecord.est_cost_cny).desc()).limit(50))).all()
    themes = {}
    if run_rows:
        runs = (await db.execute(select(PodcastRun).where(
            PodcastRun.id.in_([row[0] for row in run_rows])))).scalars().all()
        themes = {run.id: (run.request or {}).get('theme', '') for run in runs}
    by_run = [{'run_id': run_id, 'theme': themes.get(run_id, ''), **_totals(row)}
              for run_id, *row in run_rows]
    budget = getattr(settings, 'DAILY_BUDGET_CNY', 10.0)
    return {'budget_cny': budget, 'over_budget': total['est_cost_cny'] > budget, 'total': total, 'by_kind': by_kind, 'by_model': by_model, 'by_run': by_run,
            'pricing_cny': {
                'llm_input_per_1k': settings.LLM_PRICE_INPUT_PER_1K_CNY,
                'llm_output_per_1k': settings.LLM_PRICE_OUTPUT_PER_1K_CNY,
                'tts_per_10k_chars': settings.TTS_PRICE_PER_10K_CHARS_CNY,
                'search_per_query': settings.SEARCH_PRICE_PER_QUERY_CNY}}


@router.get('/run/{run_id}')
async def run_cost(run_id: int, db: AsyncSession = Depends(get_db),
                   user: User = Depends(current_user)):
    """单集成本：该稿件全部 LLM/TTS/搜索调用汇总。"""
    run = await owned_podcast(db, run_id, user)
    total = _totals((await db.execute(select(*_TOTALS).where(
        UsageRecord.run_id == run.id))).one())
    by_kind = [{'kind': kind, **_totals(row)} for kind, *row in (await db.execute(
        select(UsageRecord.kind, *_TOTALS).where(UsageRecord.run_id == run.id)
        .group_by(UsageRecord.kind))).all()]
    return {'run_id': run.id, 'theme': (run.request or {}).get('theme', ''),
            'total': total, 'by_kind': by_kind}
