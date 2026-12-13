"""可观测性指标 (#28): success rates, duration percentiles, score distribution.

Scoped to the current user (no cross-user leakage) at /api/metrics
(session cookie is scoped to /api, so a root /metrics could not auth).
"""
import math
from collections import Counter

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user
from app.core.database import get_db
from app.models.book import Book, BookList
from app.models.podcast_run import PodcastRun
from app.models.research import Research
from app.models.user import User

router = APIRouter(tags=['metrics'], dependencies=[Depends(current_user)])

_TERMINAL = ('completed', 'needs_revision', 'failed', 'interrupted')


def _percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, math.ceil(pct / 100 * len(ordered)) - 1)
    return round(ordered[max(index, 0)], 1)


def _durations(rows):
    seconds = [(done - created).total_seconds() for created, done in rows
               if created and done and done >= created]
    return {'count': len(seconds), 'p50_seconds': _percentile(seconds, 50),
            'p90_seconds': _percentile(seconds, 90),
            'p99_seconds': _percentile(seconds, 99)}


@router.get('/api/metrics')
async def metrics(db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    runs = (await db.execute(select(PodcastRun).join(Research, PodcastRun.research_id == Research.id)
        .join(Book, Research.book_id == Book.id).join(BookList, Book.book_list_id == BookList.id)
        .where(BookList.user_id == user.id).order_by(PodcastRun.id.desc()).limit(2000))).scalars().all()
    researches = (await db.execute(select(Research).join(Book, Research.book_id == Book.id)
        .join(BookList, Book.book_list_id == BookList.id)
        .where(BookList.user_id == user.id).limit(2000))).scalars().all()

    by_status = Counter(run.status for run in runs)
    terminal = sum(by_status[s] for s in _TERMINAL)
    audio = Counter(run.audio_status for run in runs if run.audio_status)
    audio_terminal = audio['completed'] + audio['failed']
    research_by_status = Counter(r.status for r in researches)
    research_terminal = research_by_status['completed'] + research_by_status['failed']

    # Latest review per run: per-dimension average + 1-5 histogram.
    dimensions = {}
    for run in runs:
        reviews = (run.result or {}).get('reviews') or []
        scores = (reviews[-1].get('scores') or {}) if reviews else {}
        for name, value in scores.items():
            if isinstance(value, (int, float)):
                bucket = dimensions.setdefault(name, {'values': [], 'histogram': Counter()})
                bucket['values'].append(value)
                bucket['histogram'][max(1, min(5, round(value)))] += 1
    review_scores = {name: {'count': len(b['values']),
                            'average': round(sum(b['values']) / len(b['values']), 2),
                            'histogram': {str(k): b['histogram'].get(k, 0) for k in range(1, 6)}}
                     for name, b in sorted(dimensions.items())}

    return {
        'podcasts': {
            'total': len(runs), 'by_status': dict(by_status),
            'success_rate': round(by_status['completed'] / terminal, 4) if terminal else None,
            'duration': _durations([(r.created_at, r.completed_at) for r in runs
                                    if r.status in _TERMINAL]),
            'audio': {'by_status': dict(audio),
                      'success_rate': round(audio['completed'] / audio_terminal, 4)
                      if audio_terminal else None},
        },
        'research': {
            'total': len(researches), 'by_status': dict(research_by_status),
            'success_rate': round(research_by_status['completed'] / research_terminal, 4)
            if research_terminal else None,
            'duration': _durations([(r.created_at, r.completed_at) for r in researches]),
        },
        'review_scores': review_scores,
    }
