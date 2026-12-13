"""Queue and retrieve podcast drafting runs."""
import math
import uuid
from datetime import datetime
from collections import Counter
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.auth import current_user, owned_podcast, owned_research
from app.core.ratelimit import check_rate
from app.core.queue import creation_guard, enqueue_podcast, enqueue_podcast_audio
from app.models.book import Book, BookList
from app.models.podcast_run import PodcastRun
from app.models.research import Research
from app.services.creator_tools import (batch_zip, build_storyboard, clean_script,
                                        latest_draft, run_zip, storyboard_csv,
                                        storyboard_markdown)
from app.models.user import SavedVoice, User
from app.services.podcast_audio import DEFAULT_VOICES, DOUYIN_NARRATION_VOICE, MAX_VOICE_SAMPLE_BYTES, create_custom_voice, script_segments, speaker_labels

router = APIRouter(prefix='/podcasts', tags=['podcasts'], dependencies=[Depends(current_user)])


class PodcastCreate(BaseModel):
    research_id: int
    format: Literal['podcast', 'douyin'] = 'podcast'  # douyin=抖音爆款短视频文案
    speaker_count: int = Field(ge=1, le=4)
    language: Literal['zh', 'en'] = 'zh'
    theme: str = Field(default='', max_length=200)
    duration: int = Field(default=5, ge=2, le=20)
    style: str = Field(default='自然对谈', max_length=100)
    audience: str = Field(default='普通读者', max_length=100)
    reference_text: str = Field(default='', max_length=20000)


class BatchEpisode(BaseModel):
    theme: str = Field(min_length=1, max_length=200)
    hook: str = Field(default='', max_length=500)


class PodcastBatchCreate(BaseModel):
    research_id: int
    episodes: list[BatchEpisode] = Field(min_length=1, max_length=10)
    format: Literal['podcast', 'douyin'] = 'douyin'
    speaker_count: int = Field(default=1, ge=1, le=4)
    language: Literal['zh', 'en'] = 'zh'
    duration: int = Field(default=2, ge=2, le=20)
    style: str = Field(default='自然口语', max_length=100)
    audience: str = Field(default='普通读者', max_length=100)
    reference_text: str = Field(default='', max_length=20000)


class PublishPack(BaseModel):
    title: str = ''
    cover_text: str = ''
    description: str = ''
    hashtags: list[str] = []
    pinned_comment: str = ''
    cover_prompt: str = ''
    voice_notes: list[dict] = []
    next_episode: str = ''
    series_plan: list[dict] = []

    model_config = {'extra': 'allow'}


class OutlinePart(BaseModel):
    title: str = ''
    minutes: float = 0
    focus: str = ''
    model_config = {'extra': 'allow'}


class PodcastPlan(BaseModel):
    premise: str = ''
    outline: list[OutlinePart] = []
    model_config = {'extra': 'allow'}


class PodcastDraft(BaseModel):
    iteration: int = 0
    content: str = ''
    model_config = {'extra': 'allow'}


class PodcastReview(BaseModel):
    iteration: int = 0
    approved: bool = False
    issues: list[str] = []
    summary: str = ''
    estimated_minutes: float = 0
    scores: dict[str, float] = {}
    model_config = {'extra': 'allow'}


class PodcastSource(BaseModel):
    source_id: int = 0
    title: str = ''
    url: str = ''
    source_type: str = ''
    model_config = {'extra': 'allow'}


class PodcastEvidence(BaseModel):
    gaps: list[str] = []
    model_config = {'extra': 'allow'}


class PodcastResult(BaseModel):
    plan: PodcastPlan = PodcastPlan()
    evidence: PodcastEvidence = PodcastEvidence()
    warnings: list[str] = []
    drafts: list[PodcastDraft] = []
    reviews: list[PodcastReview] = []
    sources: list[PodcastSource] = []
    publish_pack: PublishPack | None = None

    model_config = {'extra': 'allow'}


class PodcastRunResponse(BaseModel):
    id: int
    research_id: int
    status: str
    language: Literal['zh', 'en'] = 'zh'
    speaker_count: int
    speakers: list[str]
    current_step: str | None = None
    error_message: str | None = None
    result: PodcastResult | None = None
    audio_status: str | None = None
    audio_step: str | None = None
    audio_error: str | None = None
    audio_voices: dict | None = None
    audio_url: str | None = None
    batch_id: str | None = None
    batch_index: int | None = None
    theme: str = ''
    format: str = 'podcast'
    favorite: bool = False
    performance: dict | None = None

    model_config = {'extra': 'allow'}


class PodcastAudioCreate(BaseModel):
    voices: dict[str, str]
    accept_review_issues: bool = False


class FavoriteCreate(BaseModel):
    favorite: bool


class PodcastRevisionCreate(BaseModel):
    review_iteration: int
    issue_indices: list[int] = Field(min_length=1)


def _response(run):
    speakers = speaker_labels((run.request or {}).get('speaker_count', 2))
    return {'id': run.id, 'research_id': run.research_id, 'status': run.status,
            'language': (run.request or {}).get('language', 'zh'),
            'speaker_count': len(speakers), 'speakers': speakers,
            'current_step': run.current_step, 'error_message': run.error_message,
            'result': run.result, 'created_at': run.created_at,
            'audio_status': run.audio_status, 'audio_step': run.audio_step,
            'audio_error': run.audio_error,
            'audio_voices': run.audio_voices,
            'batch_id': run.batch_id, 'batch_index': run.batch_index,
            'theme': (run.request or {}).get('theme', ''),
            'format': (run.request or {}).get('format', 'podcast'),
            'favorite': bool(run.favorite), 'performance': _performance(run),
            'audio_url': f'/api/podcasts/{run.id}/audio?v={run.audio_file}' if run.audio_status == 'completed' and run.audio_file else
                         f'/api/podcasts/{run.id}/audio' if run.audio_status == 'completed' else None}


@router.post('/', response_model=PodcastRunResponse)
async def create_podcast(request: PodcastCreate, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    check_rate(f'task:podcast:{user.id}', 30, 86400)
    research = await owned_research(db, request.research_id, user)
    if not research:
        raise HTTPException(status_code=404, detail='研究记录不存在。')
    if research.status != 'completed':
        raise HTTPException(status_code=400, detail='请等待研究完成后再生成播客稿。')
    try:
        async with creation_guard(f'podcast:{research.id}'):
            existing = (await db.execute(select(PodcastRun).where(
                PodcastRun.research_id == research.id, PodcastRun.status.in_(['queued', 'running']),
            ).order_by(PodcastRun.id.desc()).limit(1))).scalar_one_or_none()
            if existing:
                raise HTTPException(status_code=409, detail={'message': '这项研究已有进行中的播客任务。', 'run_id': existing.id})
            run = PodcastRun(research_id=research.id, status='queued', request=request.model_dump(exclude={'research_id'}))
            db.add(run)
            await db.commit()
            await db.refresh(run)
            try:
                enqueue_podcast(run.id)
            except RedisError:
                run.status = 'failed'
                run.error_message = '无法连接任务队列，请检查 Redis 服务。'
                await db.commit()
                raise HTTPException(status_code=503, detail=run.error_message)
    except TimeoutError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RedisError:
        raise HTTPException(status_code=503, detail='无法连接任务队列，请检查 Redis 服务。')
    return _response(run)


async def _owned_batch(db: AsyncSession, batch_id: str, user: User):
    runs = (await db.execute(select(PodcastRun).join(Research, PodcastRun.research_id == Research.id)
        .join(Book, Research.book_id == Book.id).join(BookList, Book.book_list_id == BookList.id)
        .where(PodcastRun.batch_id == batch_id, BookList.user_id == user.id)
        .order_by(PodcastRun.batch_index, PodcastRun.id))).scalars().all()
    if not runs:
        raise HTTPException(status_code=404, detail='合集批次不存在。')
    return runs


def _batch_summary(batch_id: str, runs):
    counts = Counter(run.status for run in runs)
    terminal = sum(counts[s] for s in ('completed', 'needs_revision', 'failed', 'interrupted'))
    return {'batch_id': batch_id, 'total': len(runs), 'counts': dict(counts),
            'progress_percent': round(terminal * 100 / len(runs)) if runs else 0,
            'episodes': [{'run_id': run.id, 'batch_index': run.batch_index,
                          'theme': (run.request or {}).get('theme', ''),
                          'hook': (run.request or {}).get('hook', ''),
                          'status': run.status, 'current_step': run.current_step,
                          'error_message': run.error_message,
                          'has_draft': bool(latest_draft(run.result)),
                          'title': ((run.result or {}).get('publish_pack') or {}).get('title', '')}
                         for run in runs]}


@router.post('/batch')
async def create_podcast_batch(request: PodcastBatchCreate, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    themes = [ep.theme.strip() for ep in request.episodes]
    if len(set(themes)) != len(themes):
        raise HTTPException(status_code=400, detail='合集内主题不能重复。')
    for _ in request.episodes:
        check_rate(f'task:podcast:{user.id}', 30, 86400)
    research = await owned_research(db, request.research_id, user)
    if research.status != 'completed':
        raise HTTPException(status_code=400, detail='请等待研究完成后再批量生成。')
    batch_id = uuid.uuid4().hex
    try:
        async with creation_guard(f'podcast:{research.id}'):
            existing = (await db.execute(select(PodcastRun).where(
                PodcastRun.research_id == research.id, PodcastRun.status.in_(['queued', 'running']),
            ).limit(1))).scalar_one_or_none()
            if existing:
                raise HTTPException(status_code=409, detail={'message': '这项研究已有进行中的任务，请等它结束再批量生成。', 'run_id': existing.id})
            runs = []
            for index, episode in enumerate(request.episodes):
                run = PodcastRun(research_id=research.id, status='queued',
                                 batch_id=batch_id, batch_index=index,
                                 request={'format': request.format, 'speaker_count': request.speaker_count,
                                          'language': request.language, 'theme': themes[index],
                                          'hook': episode.hook, 'duration': request.duration,
                                          'style': request.style, 'audience': request.audience,
                                          'reference_text': request.reference_text})
                db.add(run)
                runs.append(run)
            await db.commit()
            for run in runs:
                await db.refresh(run)
            enqueued = []
            try:
                for run in runs:
                    enqueue_podcast(run.id)
                    enqueued.append(run.id)
            except RedisError:
                for run in runs:
                    if run.id not in enqueued:
                        run.status = 'failed'
                        run.error_message = '无法连接任务队列，请检查 Redis 服务。'
                await db.commit()
                raise HTTPException(status_code=503, detail={'message': '无法连接任务队列，部分集数未排队。',
                                                              'batch_id': batch_id, 'run_ids': [r.id for r in runs]})
    except TimeoutError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RedisError:
        raise HTTPException(status_code=503, detail='无法连接任务队列，请检查 Redis 服务。')
    return _batch_summary(batch_id, runs)


@router.get('/batch/{batch_id}')
async def get_podcast_batch(batch_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    return _batch_summary(batch_id, await _owned_batch(db, batch_id, user))


@router.get('/batch/{batch_id}/export')
async def export_podcast_batch(batch_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    runs = await _owned_batch(db, batch_id, user)
    filename = quote(f'合集-{batch_id[:8]}.zip')
    return Response(batch_zip(runs), media_type='application/zip',
                    headers={'Content-Disposition': f"attachment; filename*=UTF-8''{filename}"})


@router.get('/history')
async def podcast_history(q: str = '', favorite_only: bool = False, format: str = '',
                          limit: int = 50, offset: int = 0,
                          db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    limit = max(1, min(limit, 100))
    rows = (await db.execute(select(PodcastRun, Book.title).join(Research, PodcastRun.research_id == Research.id)
        .join(Book, Research.book_id == Book.id).join(BookList, Book.book_list_id == BookList.id)
        .where(BookList.user_id == user.id)
        .order_by(PodcastRun.id.desc()).limit(500))).all()
    needle = q.strip().lower()
    items = []
    for run, book_title in rows:
        request = run.request or {}
        result = run.result or {}
        pack = result.get('publish_pack') or {}
        draft = latest_draft(result)
        if favorite_only and not run.favorite:
            continue
        if format and request.get('format', 'podcast') != format:
            continue
        haystack = ' '.join([book_title or '', request.get('theme', ''), pack.get('title', ''), draft]).lower()
        if needle and needle not in haystack:
            continue
        reviews = result.get('reviews') or []
        items.append({'id': run.id, 'research_id': run.research_id, 'book_title': book_title,
                      'theme': request.get('theme', ''), 'format': request.get('format', 'podcast'),
                      'status': run.status, 'favorite': bool(run.favorite),
                      'batch_id': run.batch_id, 'batch_index': run.batch_index,
                      'title': pack.get('title', ''), 'has_draft': bool(draft),
                      'excerpt': clean_script(draft)[:120],
                      'scores': (reviews[-1].get('scores') or {}) if reviews else {},
                      'performance': _performance(run),
                      'created_at': run.created_at})
    return {'total': len(items), 'items': items[offset:offset + limit]}



class PerformanceCreate(BaseModel):
    views: int = Field(ge=0, le=10**12)
    likes: int = Field(ge=0, le=10**12)
    completion_rate: float = Field(ge=0, le=100)  # 完播率百分比 0-100


def _performance(run):
    if run.perf_views is None:
        return None
    return {'views': run.perf_views, 'likes': run.perf_likes or 0,
            'completion_rate': run.perf_completion_rate,
            'like_rate': round((run.perf_likes or 0) * 100 / run.perf_views, 2) if run.perf_views else None,
            'recorded_at': run.perf_recorded_at}


def _pearson(pairs):
    """Pearson r for [(x, y)]; None when <3 points or zero variance."""
    pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
    if len(pairs) < 3:
        return None
    mx = sum(x for x, _ in pairs) / len(pairs)
    my = sum(y for _, y in pairs) / len(pairs)
    num = sum((x - mx) * (y - my) for x, y in pairs)
    den = math.sqrt(sum((x - mx) ** 2 for x, _ in pairs) * sum((y - my) ** 2 for _, y in pairs))
    return round(num / den, 3) if den else None


@router.post('/{run_id}/performance')
async def record_performance(run_id: int, request: PerformanceCreate,
                             db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    """数据回流: record real views/likes/completion for a published episode."""
    run = await owned_podcast(db, run_id, user)
    if request.likes > request.views:
        raise HTTPException(status_code=400, detail='点赞数不能大于播放量。')
    run.perf_views, run.perf_likes = request.views, request.likes
    run.perf_completion_rate = request.completion_rate
    run.perf_recorded_at = datetime.utcnow()
    await db.commit()
    return _response(run)


@router.get('/performance-summary')
async def performance_summary(db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    """评审分 vs 真实数据对照 + 相关性,让评审标准有数据依据。"""
    rows = (await db.execute(select(PodcastRun, Book.title).join(Research, PodcastRun.research_id == Research.id)
        .join(Book, Research.book_id == Book.id).join(BookList, Book.book_list_id == BookList.id)
        .where(BookList.user_id == user.id, PodcastRun.perf_views.is_not(None))
        .order_by(PodcastRun.perf_views.desc()).limit(500))).all()
    items = []
    for run, book_title in rows:
        reviews = (run.result or {}).get('reviews') or []
        scores = (reviews[-1].get('scores') or {}) if reviews else {}
        numeric = [v for v in scores.values() if isinstance(v, (int, float))]
        items.append({'id': run.id, 'book_title': book_title,
                      'theme': (run.request or {}).get('theme', ''),
                      'format': (run.request or {}).get('format', 'podcast'),
                      'scores': scores,
                      'avg_score': round(sum(numeric) / len(numeric), 2) if numeric else None,
                      'performance': _performance(run)})
    return {'total': len(items), 'items': items,
            'correlations': {
                'avg_score_vs_completion': _pearson([(i['avg_score'], i['performance']['completion_rate']) for i in items]),
                'avg_score_vs_like_rate': _pearson([(i['avg_score'], i['performance']['like_rate']) for i in items]),
                'hook_vs_views': _pearson([(i['scores'].get('hook'), i['performance']['views']) for i in items]),
                'hook_vs_completion': _pearson([(i['scores'].get('hook'), i['performance']['completion_rate']) for i in items]),
            }}

@router.post('/{run_id}/favorite')
async def set_podcast_favorite(run_id: int, request: FavoriteCreate,
                               db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    run.favorite = request.favorite
    await db.commit()
    return _response(run)


@router.post('/{run_id}/regenerate', response_model=PodcastRunResponse)
async def regenerate_podcast(run_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    """再生成一版: same research + request, fresh run (old稿件保留在历史库)."""
    source = await owned_podcast(db, run_id, user)
    check_rate(f'task:podcast:{user.id}', 30, 86400)
    try:
        async with creation_guard(f'podcast:{source.research_id}'):
            existing = (await db.execute(select(PodcastRun).where(
                PodcastRun.research_id == source.research_id,
                PodcastRun.status.in_(['queued', 'running'])).limit(1))).scalar_one_or_none()
            if existing:
                raise HTTPException(status_code=409, detail={'message': '这项研究已有进行中的任务。', 'run_id': existing.id})
            run = PodcastRun(research_id=source.research_id, status='queued',
                             request=dict(source.request or {}))
            db.add(run)
            await db.commit()
            await db.refresh(run)
            try:
                enqueue_podcast(run.id)
            except RedisError:
                run.status = 'failed'
                run.error_message = '无法连接任务队列，请检查 Redis 服务。'
                await db.commit()
                raise HTTPException(status_code=503, detail=run.error_message)
    except TimeoutError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RedisError:
        raise HTTPException(status_code=503, detail='无法连接任务队列，请检查 Redis 服务。')
    return _response(run)


@router.get('/{run_id}/export')
async def export_podcast(run_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    if not latest_draft(run.result):
        raise HTTPException(status_code=409, detail='稿件尚未生成，无法导出。')
    theme = (run.request or {}).get('theme') or f'podcast-{run_id}'
    filename = quote(f'{theme}.zip')
    return Response(run_zip(run), media_type='application/zip',
                    headers={'Content-Disposition': f"attachment; filename*=UTF-8''{filename}"})


async def _storyboard_rows(db: AsyncSession, run):
    draft = latest_draft(run.result)
    if not draft:
        raise HTTPException(status_code=409, detail='稿件尚未生成，无法生成分镜表。')
    research = await db.get(Research, run.research_id)
    book = await db.get(Book, research.book_id) if research else None
    theme = (run.request or {}).get('theme', '')
    return theme, build_storyboard(draft, theme, book.title if book else '')


@router.get('/{run_id}/storyboard')
async def get_storyboard(run_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    theme, rows = await _storyboard_rows(db, run)
    return {'run_id': run_id, 'theme': theme, 'total_duration': rows[-1]['end'] if rows else 0, 'rows': rows}


@router.get('/{run_id}/storyboard/export')
async def export_storyboard(run_id: int, fmt: Literal['md', 'csv'] = 'md',
                            db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    theme, rows = await _storyboard_rows(db, run)
    text = storyboard_csv(rows) if fmt == 'csv' else storyboard_markdown(rows, theme)
    filename = quote(f'分镜表-{theme or run_id}.{fmt}')
    return Response(text, media_type='text/csv; charset=utf-8' if fmt == 'csv' else 'text/markdown; charset=utf-8',
                    headers={'Content-Disposition': f"attachment; filename*=UTF-8''{filename}"})


@router.get('/research/{research_id}')
async def latest_podcast(research_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    await owned_research(db, research_id, user)
    run = (await db.execute(select(PodcastRun).where(PodcastRun.research_id == research_id).order_by(PodcastRun.id.desc()).limit(1))).scalar_one_or_none()
    return _response(run) if run else None


@router.post('/{run_id}/retry', response_model=PodcastRunResponse)
async def retry_podcast(run_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    if not run:
        raise HTTPException(status_code=404, detail='播客任务不存在。')
    if run.status not in ('failed', 'interrupted'):
        raise HTTPException(status_code=409, detail='只有失败或中断的播客任务可以续跑。')
    try:
        async with creation_guard(f'podcast:{run.research_id}'):
            existing = (await db.execute(select(PodcastRun).where(
                PodcastRun.research_id == run.research_id, PodcastRun.status.in_(['queued', 'running']),
                PodcastRun.id != run.id,
            ).limit(1))).scalar_one_or_none()
            if existing:
                raise HTTPException(status_code=409, detail={'message': '该研究已有进行中的播客任务。', 'run_id': existing.id})
            run.status = 'queued'
            run.error_message = None
            run.completed_at = None
            run.current_step = '正在从最近检查点续跑'
            await db.commit()
            try:
                enqueue_podcast(run.id)
            except RedisError as error:
                run.status = 'failed'
                run.error_message = '无法连接任务队列，请检查 Redis 服务。'
                await db.commit()
                raise HTTPException(status_code=503, detail=run.error_message) from error
    except TimeoutError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _response(run)


@router.post('/{run_id}/revise')
async def revise_podcast(run_id: int, request: PodcastRevisionCreate, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    if not run:
        raise HTTPException(status_code=404, detail='播客任务不存在。')
    try:
        async with creation_guard(f'podcast:{run.research_id}'):
            await db.refresh(run)
            result = run.result or {}
            reviews = result.get('reviews') or []
            drafts = result.get('drafts') or []
            if run.status != 'needs_revision' or not drafts or not reviews:
                raise HTTPException(status_code=409, detail='请等待当前文稿完成评审后再选择修改意见。')
            existing = (await db.execute(select(PodcastRun).where(
                PodcastRun.research_id == run.research_id, PodcastRun.status.in_(['queued', 'running']),
                PodcastRun.id != run.id,
            ).limit(1))).scalar_one_or_none()
            if existing:
                raise HTTPException(status_code=409, detail={'message': '该研究已有进行中的播客任务。', 'run_id': existing.id})
            latest = reviews[-1]
            issues = latest.get('issues') or []
            indices = request.issue_indices
            if (request.review_iteration != latest.get('iteration') or
                    len(indices) != len(set(indices)) or
                    any(index < 0 or index >= len(issues) for index in indices)):
                raise HTTPException(status_code=400, detail='评审意见已变化，请刷新后重新选择。')
            if run.audio_status in ('queued', 'running'):
                raise HTTPException(status_code=409, detail='请等待当前配音任务结束后再修改文稿。')
            selected = [issues[index] for index in indices]
            checkpoint = {**result, 'decision': 'revise', 'checkpoint_stage': 'reviewed',
                          'feedback': {'iteration': latest['iteration'], 'issues': selected,
                                       'selected_by_user': True},
                          'manual_revision_target': len(drafts) + 1}
            run.result = checkpoint
            run.status = 'queued'
            run.current_step = '等待按所选评审意见修改'
            run.error_message = None
            run.completed_at = None
            run.audio_status = None
            run.audio_step = None
            run.audio_file = None
            await db.commit()
            try:
                enqueue_podcast(run.id)
            except RedisError as error:
                run.status = 'failed'
                run.error_message = '无法连接任务队列，请检查 Redis 服务。'
                await db.commit()
                raise HTTPException(status_code=503, detail=run.error_message) from error
    except TimeoutError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RedisError as error:
        raise HTTPException(status_code=503, detail='无法连接任务队列，请检查 Redis 服务。') from error
    return _response(run)


@router.post('/voices')
async def upload_voice_sample(
    sample: UploadFile = File(...),
    transcript: str = Form(...),
    name: str = Form(...),
    consent: bool = Form(False),
    language: Literal['zh', 'en'] = Form('zh'),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(current_user),
):
    if not consent:
        raise HTTPException(status_code=400, detail='请先确认录音属于本人或已获得声音所有者授权。')
    if sample.size and sample.size > MAX_VOICE_SAMPLE_BYTES:
        raise HTTPException(status_code=413, detail='录音不能超过 10 MB。')
    existing = (await db.execute(select(SavedVoice).where(
        SavedVoice.user_id == user.id, SavedVoice.name == name))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail='音色名称已存在，请直接从音色库选择，或换一个名称。')
    data = await sample.read(MAX_VOICE_SAMPLE_BYTES + 1)
    if len(data) > MAX_VOICE_SAMPLE_BYTES:
        await sample.close()
        raise HTTPException(status_code=413, detail='录音不能超过 10 MB。')
    try:
        uri = await create_custom_voice(data, sample.filename or 'sample.wav',
                                        sample.content_type or '', transcript, name)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    finally:
        await sample.close()
    db.add(SavedVoice(user_id=user.id, name=name, voice_id=uri, language=language))
    await db.commit()
    return {'voice_id': uri}


@router.get('/{run_id}')
async def get_podcast(run_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    if not run:
        raise HTTPException(status_code=404, detail='播客任务不存在。')
    return _response(run)


@router.post('/{run_id}/audio')
async def create_podcast_audio(run_id: int, request: PodcastAudioCreate, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    check_rate(f'task:audio:{user.id}', 30, 86400)
    if not run:
        raise HTTPException(status_code=404, detail='播客任务不存在。')
    reviews = (run.result or {}).get('reviews') or []
    if run.status not in ('completed', 'needs_revision') or not (run.result or {}).get('drafts') or not reviews:
        raise HTTPException(status_code=400, detail='请先完成播客文稿和评审。')
    if not reviews[-1].get('approved') and not request.accept_review_issues:
        raise HTTPException(status_code=400, detail='文稿未通过 AI 评审，请确认评审意见后再生成试听音频。')
    speakers = speaker_labels((run.request or {}).get('speaker_count', 2))
    try:
        script_segments((run.result or {}).get('drafts', [])[-1]['content'], speakers)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if set(request.voices) != set(speakers) or any(not request.voices[role].strip() or len(request.voices[role]) > 200 for role in speakers):
        raise HTTPException(status_code=400, detail='请为每位播客角色填写有效音色 ID。')
    saved_voices = (await db.execute(select(SavedVoice.voice_id).where(SavedVoice.user_id == user.id))).scalars().all()
    permitted = set(saved_voices) | set(DEFAULT_VOICES.values()) | {DOUYIN_NARRATION_VOICE}
    if any(request.voices[role].strip() not in permitted for role in speakers):
        raise HTTPException(status_code=403, detail='只能使用当前账号保存的音色或默认音色。')
    if run.audio_status in ('queued', 'running'):
        raise HTTPException(status_code=409, detail='音频正在生成。')
    run.audio_status = 'queued'
    run.audio_step = '等待配音任务'
    run.audio_error = None
    run.audio_voices = {role: request.voices[role].strip() for role in speakers}
    await db.commit()
    try:
        enqueue_podcast_audio(run_id)
    except RedisError:
        run.audio_status = 'failed'
        run.audio_error = '无法连接任务队列，请检查 Redis 服务。'
        await db.commit()
        raise HTTPException(status_code=503, detail=run.audio_error)
    return _response(run)


@router.get('/{run_id}/audio')
async def get_podcast_audio(run_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    if not run or (run.audio_status != 'completed' and not run.audio_file):
        raise HTTPException(status_code=404, detail='音频尚未生成。')
    filename = run.audio_file if run.audio_file and Path(run.audio_file).name == run.audio_file else f'podcast-{run_id}.wav'
    path = Path(__file__).resolve().parents[2] / 'generated_audio' / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail='音频文件不存在。')
    return FileResponse(path, media_type='audio/wav', filename=path.name, content_disposition_type='inline')


@router.delete('/{run_id}')
async def delete_podcast(run_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    run = await owned_podcast(db, run_id, user)
    if run.status in ('queued', 'running'):
        raise HTTPException(status_code=409, detail='进行中的任务不能删除，先取消批次或等完成。')
    await db.delete(run); await db.commit()
    return {'deleted': run_id}

@router.post('/batch/{batch_id}/cancel')
async def cancel_batch(batch_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    runs = (await db.execute(select(PodcastRun).where(PodcastRun.batch_id == batch_id))).scalars().all()
    cancelled = 0
    for run in runs:
        try:
            await owned_podcast(db, run.id, user)
        except HTTPException:
            continue
        if run.status == 'queued':
            run.status = 'cancelled'; cancelled += 1
    await db.commit()
    return {'batch_id': batch_id, 'cancelled': cancelled}
