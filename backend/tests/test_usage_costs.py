"""成本核算 (#27): pricing, llm_client usage capture, summary aggregation."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models.book import Book, BookList
from app.models.podcast_run import PodcastRun
from app.models.research import Research
from app.models.usage import UsageRecord
from app.services.llm_client import LLMClient
from app.services.usage import estimate_cost_cny


def test_estimate_cost():
    cost = estimate_cost_cny('llm', prompt_tokens=1000, completion_tokens=1000)
    assert cost == settings.LLM_PRICE_INPUT_PER_1K_CNY + settings.LLM_PRICE_OUTPUT_PER_1K_CNY
    assert estimate_cost_cny('tts', units=10000) == settings.TTS_PRICE_PER_10K_CHARS_CNY
    assert estimate_cost_cny('search', units=3) == 3 * settings.SEARCH_PRICE_PER_QUERY_CNY
    assert estimate_cost_cny('unknown', units=5) == 0


def test_llm_client_records_usage():
    async def check():
        client = LLMClient.__new__(LLMClient)
        client.role, client.model = '', 'test-model'
        client.max_tokens, client.temperature, client._extra_body = 100, 0.7, None
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='你好'),
                                     finish_reason='stop')],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30))
        client.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=AsyncMock(return_value=response))))
        with patch('app.services.llm_client.record_usage', new=AsyncMock()) as record:
            assert await client.chat_completion([{'role': 'user', 'content': 'hi'}]) == '你好'
        record.assert_awaited_once_with('llm', model='test-model', role='',
                                        prompt_tokens=120, completion_tokens=30)

        # Providers without usage must not break generation.
        response.usage = None
        with patch('app.services.llm_client.record_usage', new=AsyncMock()) as record:
            assert await client.chat_completion([{'role': 'user', 'content': 'hi'}]) == '你好'
        assert record.await_args.kwargs['prompt_tokens'] == 0

    asyncio.run(check())


def test_usage_summary_and_run_cost():
    async def check():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            run_ids = {}
            for user_id in (1, 2):
                listing = BookList(user_id=user_id, name='L', source_type='csv')
                db.add(listing)
                await db.flush()
                book = Book(title='三体', book_list_id=listing.id)
                db.add(book)
                await db.flush()
                research = Research(book_id=book.id, themes=['t'], status='completed')
                db.add(research)
                await db.flush()
                run = PodcastRun(research_id=research.id, status='completed',
                                 request={'format': 'douyin', 'theme': '罗辑人物传'})
                db.add(run)
                await db.flush()
                run_ids[user_id] = run.id
            db.add_all([
                UsageRecord(user_id=1, run_id=run_ids[1], kind='llm', model='m1',
                            prompt_tokens=10000, completion_tokens=2000, est_cost_cny=0.036),
                UsageRecord(user_id=1, run_id=run_ids[1], kind='tts', model='cosy',
                            units=800, est_cost_cny=0.04),
                UsageRecord(user_id=1, kind='search', model='tavily', units=4,
                            est_cost_cny=0.2),
                UsageRecord(user_id=2, run_id=run_ids[2], kind='llm', model='m1',
                            prompt_tokens=99999, completion_tokens=99999, est_cost_cny=9.9),
            ])
            await db.commit()

        async def test_db():
            async with sessions() as session:
                yield session
        app.dependency_overrides[get_db] = test_db
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url='http://test') as client:
                summary = (await client.get('/api/usage/summary')).json()
                assert summary['total']['calls'] == 3  # other user excluded
                assert summary['total']['total_tokens'] == 12000
                assert abs(summary['total']['est_cost_cny'] - 0.276) < 1e-9
                kinds = {k['kind']: k for k in summary['by_kind']}
                assert kinds['tts']['units'] == 800 and kinds['search']['units'] == 4
                assert summary['by_run'][0]['run_id'] == run_ids[1]
                assert summary['by_run'][0]['theme'] == '罗辑人物传'
                assert abs(summary['by_run'][0]['est_cost_cny'] - 0.076) < 1e-9
                assert summary['pricing_cny']['llm_input_per_1k'] > 0

                cost = (await client.get(f"/api/usage/run/{run_ids[1]}")).json()
                assert cost['total']['calls'] == 2
                assert {k['kind'] for k in cost['by_kind']} == {'llm', 'tts'}
                assert (await client.get(f"/api/usage/run/{run_ids[2]}")).status_code in (403, 404)
        finally:
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()

    asyncio.run(check())
