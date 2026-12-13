"""E2E 全链路 (#28): 注册→加书→研究→生成→配音→指标, mock 只在外部边界。

Real HTTP API + real task functions + real orchestration/DB; only the
outside world is faked: LLM (prompt-dispatched), web search/fetch,
catalog/reader-review lookups, and the TTS provider.
"""
import asyncio
import io
import json
import os
import re
import uuid
import wave
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.auth import current_user
from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.services.llm_client import LLMClient
from app.services.material_searcher import MaterialSearcherService
from app.services.podcast_audio import DEFAULT_VOICES
from app.services.search_client import SearchClient
from app.tasks.podcast_audio_tasks import _run_podcast_audio_async
from app.tasks.podcast_tasks import _run_podcast_async
from app.tasks.research_tasks import _run_research_async

SEARCH_RESULTS = [
    {'title': '专业书评：三体', 'url': 'https://example.org/review',
     'content': '罗辑从玩世不恭的学者成为面壁者，最终以黑暗森林威慑守护地球。' * 10, 'score': 0.9},
    {'title': '读者讨论：面壁计划', 'url': 'https://example.org/discuss',
     'content': '面壁计划是人类面对三体危机时的战略欺骗，罗辑是唯一真正的面壁者。' * 10, 'score': 0.8},
]


def _source_ids(user_content):
    try:
        payload = json.loads(user_content)
    except (ValueError, TypeError):
        return [1]
    ids = [s['source_id'] for s in payload.get('sources', []) if isinstance(s, dict)
           and isinstance(s.get('source_id'), int)]
    return ids or [1]


async def fake_chat_completion(self, messages, **kwargs):
    """Prompt-dispatched fake LLM covering research + podcast pipeline."""
    system = messages[0]['content'] if messages else ''
    user = messages[-1]['content'] if messages else ''
    if 'Classify this source' in user:
        return json.dumps({'source_type': 'professional_review', 'reasoning': 'r',
                           'is_about_target': True, 'identity_reasoning': 'r',
                           'summary': '罗辑成为面壁者并建立威慑。',
                           'key_points': ['面壁计划', '黑暗森林威慑']})
    if 'Assess whether' in user:
        return json.dumps({'overall_assessment': 'recommended', 'reasoning': '资料充足',
                           'material_gaps': [], 'suggested_searches': []})
    if 'Analyze whether' in user:
        return json.dumps({'status': 'candidate', 'reasoning': '主题相关', 'evidence': ['面壁'],
                           'source_indices': [0], 'suggested_themes': []})
    if '初筛员' in system:
        return json.dumps({'keep': _source_ids(user)})
    if '精筛员' in system:
        return json.dumps({'findings': [{'kind': '事实', 'text': '罗辑是面壁者',
                                         'source_ids': _source_ids(user)[:1]}], 'gaps': []})
    if '播客策划' in system:
        return json.dumps({'premise': '一个玩世不恭的人如何守护地球',
                           'outline': [{'title': '面壁者', 'minutes': 2, 'focus': '罗辑的抉择'}]})
    if '评审' in system:
        return json.dumps({'approved': True, 'issues': [], 'summary': '通过',
                           'scores': {'hook': 5, 'specificity': 4, 'dynamics': 4, 'pacing': 4}})
    # Writer (and anything else): a cited two-speaker script.
    cite = f'[{_source_ids(user)[0]}]'
    nonce = uuid.uuid4().hex[:8]  # avoid TTS segment cache from earlier runs
    return (f'主持人：{nonce}，' + '罗辑本想安稳度日，却被命运点名成为面壁者。' * 12 + cite + '\n'
            '嘉宾：' + '他最终用黑暗森林威慑，为地球换来和平。' * 12 + cite)


def _wav_bytes():
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(b'\x00\x00' * 2400)
    return buffer.getvalue()


class _FakeTTS:
    def __init__(self, **kwargs):
        async def create(**call):
            return type('Response', (), {'content': _wav_bytes()})()
        self.audio = type('Audio', (), {'speech': type('Speech', (), {'create': staticmethod(create)})()})()


@asynccontextmanager
async def _no_guard(key):
    yield


def test_e2e_register_research_generate_audio_metrics():
    async def check():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def test_db():
            async with sessions() as session:
                yield session
        app.dependency_overrides[get_db] = test_db
        app.dependency_overrides.pop(current_user, None)  # real auth, no shortcut
        old_code = settings.AUTH_REGISTRATION_CODE
        settings.AUTH_REGISTRATION_CODE = 'e2e-code'
        enqueued = {}
        # Hermetic: a malformed proxy env var must not break client construction.
        saved_proxy = {k: os.environ.pop(k) for k in list(os.environ) if 'proxy' in k.lower()}
        try:
            with patch('app.api.research.enqueue_research',
                       side_effect=lambda rid: enqueued.setdefault('research', rid) or 'job-1'), \
                    patch('app.api.research.creation_guard', _no_guard), \
                    patch('app.api.podcasts.enqueue_podcast',
                          side_effect=lambda rid: enqueued.setdefault('podcast', rid)), \
                    patch('app.api.podcasts.enqueue_podcast_audio',
                          side_effect=lambda rid: enqueued.setdefault('audio', rid)), \
                    patch('app.api.podcasts.creation_guard', _no_guard), \
                    patch('app.tasks.research_tasks.engine', engine), \
                    patch('app.tasks.podcast_tasks.engine', engine), \
                    patch('app.tasks.podcast_audio_tasks.engine', engine), \
                    patch('app.core.database.AsyncSessionLocal', sessions), \
                    patch.object(LLMClient, 'chat_completion', fake_chat_completion), \
                    patch.object(SearchClient, 'search', new=AsyncMock(return_value=SEARCH_RESULTS)), \
                    patch.object(MaterialSearcherService, 'fetch_content',
                                 new=AsyncMock(return_value=('罗辑成为面壁者，建立黑暗森林威慑。' * 30, None))), \
                    patch('app.services.research_orchestrator.open_library_book',
                          new=AsyncMock(return_value=None)), \
                    patch('app.services.research_orchestrator.search_goodreads_reviews',
                          new=AsyncMock(return_value=[])), \
                    patch('app.services.research_orchestrator.gutenberg_excerpts',
                          new=AsyncMock(return_value=None)), \
                    patch('app.services.podcast_audio.AsyncOpenAI', _FakeTTS):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url='http://test') as client:
                    # 注册 (wrong code rejected, then real session cookie)
                    bad = await client.post('/api/auth/register', json={
                        'username': 'e2e_user', 'password': 'secret123456',
                        'registration_code': 'wrong'})
                    assert bad.status_code == 403
                    registered = await client.post('/api/auth/register', json={
                        'username': 'e2e_user', 'password': 'secret123456',
                        'registration_code': 'e2e-code'})
                    assert registered.status_code == 200, registered.text
                    assert (await client.get('/api/auth/me')).json()['username'] == 'e2e_user'

                    # 加书 → 研究
                    book = (await client.post('/api/books/single', json={
                        'title': '三体', 'author': '刘慈欣'})).json()
                    created = await client.post('/api/research/', json={
                        'book_id': book['id'], 'themes': ['面壁计划']})
                    assert created.status_code == 200, created.text
                    research_id = created.json()['research_id']
                    assert enqueued['research'] == research_id
                    result = await _run_research_async(research_id)
                    assert result['status'] == 'completed', result
                    research = (await client.get(f'/api/research/{research_id}')).json()
                    assert research['status'] == 'completed'

                    # 生成稿件
                    run = await client.post('/api/podcasts/', json={
                        'research_id': research_id, 'format': 'podcast', 'speaker_count': 2,
                        'language': 'zh', 'theme': '罗辑人物传', 'duration': 2,
                        'style': '自然对谈', 'audience': '普通读者', 'reference_text': ''})
                    assert run.status_code == 200, run.text
                    run_id = run.json()['id']
                    assert enqueued['podcast'] == run_id
                    outcome = await _run_podcast_async(run_id)
                    assert outcome['status'] == 'completed', outcome
                    fetched = (await client.get(f'/api/podcasts/{run_id}')).json()
                    assert fetched['result']['drafts'][-1]['content'].startswith('主持人：')
                    assert fetched['result']['reviews'][-1]['scores']['hook'] == 5

                    # 配音
                    audio = await client.post(f'/api/podcasts/{run_id}/audio', json={
                        'voices': DEFAULT_VOICES, 'accept_review_issues': False})
                    assert audio.status_code == 200, audio.text
                    assert enqueued['audio'] == run_id
                    audio_outcome = await _run_podcast_audio_async(run_id)
                    assert audio_outcome['status'] == 'completed', audio_outcome
                    fetched = (await client.get(f'/api/podcasts/{run_id}')).json()
                    assert fetched['audio_status'] == 'completed' and fetched['audio_url']
                    wav = await client.get(f'/api/podcasts/{run_id}/audio')
                    assert wav.status_code == 200 and wav.content[:4] == b'RIFF'

                    # 成本 + 指标在全链路后可见
                    usage = (await client.get('/api/usage/summary')).json()
                    assert usage['total']['calls'] > 0
                    assert {k['kind'] for k in usage['by_kind']} >= {'tts'}
                    metrics = (await client.get('/api/metrics')).json()
                    assert metrics['podcasts']['total'] == 1
                    assert metrics['podcasts']['success_rate'] == 1.0
                    assert metrics['podcasts']['audio']['success_rate'] == 1.0
                    assert metrics['research']['success_rate'] == 1.0
                    assert metrics['podcasts']['duration']['p50_seconds'] is not None
                    assert metrics['review_scores']['hook']['average'] == 5.0
                    assert metrics['review_scores']['hook']['histogram']['5'] == 1
        finally:
            os.environ.update(saved_proxy)
            settings.AUTH_REGISTRATION_CODE = old_code
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()

    asyncio.run(check())
