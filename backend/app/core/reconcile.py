"""Reconcile DB task rows with RQ jobs after a worker/API restart.

Rows stuck in queued/running with no matching RQ job (queued, started,
scheduled or deferred) are zombies: mark them 'interrupted' so the UI can
offer resume from checkpoint instead of spinning forever.
"""
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import engine
from app.core.queue import redis_conn
from app.models.podcast_run import PodcastRun
from app.models.research import Research
from app.models.theme_search import ThemeSearch

logger = logging.getLogger(__name__)

# (model, status field, error field, RQ func name)
TRACKED = [
    (Research, 'status', 'error_message', 'app.tasks.research_tasks.run_research_task'),
    (ThemeSearch, 'status', 'error_message', 'app.tasks.theme_search_tasks.run_theme_search_task'),
    (PodcastRun, 'status', 'error_message', 'app.tasks.podcast_tasks.run_podcast_task'),
    (PodcastRun, 'audio_status', 'audio_error', 'app.tasks.podcast_audio_tasks.run_podcast_audio_task'),
]


def active_job_keys(connection=None) -> set[tuple[str, int]]:
    """(func_name, first_arg) for every job RQ still knows about."""
    from rq import Queue
    from rq.job import Job

    connection = connection or redis_conn
    keys = set()
    for name in ('research', 'podcast', 'audio'):
        queue = Queue(name, connection=connection)
        job_ids = list(queue.job_ids)
        for registry in (queue.started_job_registry, queue.scheduled_job_registry,
                         queue.deferred_job_registry):
            job_ids += registry.get_job_ids()
        for job_id in set(job_ids):
            try:
                job = Job.fetch(job_id, connection=connection)
            except Exception:
                continue
            if job.args:
                keys.add((job.func_name, job.args[0]))
    return keys


async def reconcile_interrupted(connection=None) -> int:
    """Mark zombie queued/running rows interrupted. Returns count changed."""
    try:
        active = active_job_keys(connection)
    except Exception:
        logger.warning('reconcile skipped: cannot read RQ jobs', exc_info=True)
        return 0
    changed = 0
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with sessions() as db:
        for model, status_field, error_field, func_name in TRACKED:
            rows = (await db.execute(select(model).where(
                getattr(model, status_field).in_(['queued', 'running'])))).scalars().all()
            for row in rows:
                if (func_name, row.id) not in active:
                    setattr(row, status_field, 'interrupted')
                    setattr(row, error_field, 'Worker 重启导致任务中断，可从检查点续跑。')
                    changed += 1
        if changed:
            await db.commit()
            logger.info('reconcile marked %d interrupted task(s)', changed)
    return changed
