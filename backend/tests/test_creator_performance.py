"""数据回流 (#26): record views/likes/completion, scores-vs-reality summary."""
import asyncio

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.podcasts import _pearson
from app.core.database import Base, get_db
from app.main import app
from app.models.book import Book, BookList
from app.models.podcast_run import PodcastRun
from app.models.research import Research


def test_pearson():
    assert _pearson([(1, 10), (2, 20)]) is None  # too few
    assert _pearson([(1, 10), (2, 20), (3, 30)]) == 1.0
    assert _pearson([(1, 30), (2, 20), (3, 10)]) == -1.0
    assert _pearson([(2, 10), (2, 20), (2, 30)]) is None  # zero variance


def test_record_performance_and_summary():
    async def check():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        run_ids, other_id = [], None
        async with sessions() as db:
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
                for hook in ((3, 4, 5) if user_id == 1 else (5,)):
                    run = PodcastRun(
                        research_id=research.id, status='completed',
                        request={'format': 'douyin', 'speaker_count': 1, 'theme': f'人物{hook}'},
                        result={'drafts': [{'iteration': 1, 'content': '主持人：稿。'}],
                                'reviews': [{'iteration': 1, 'approved': True,
                                             'scores': {'hook': hook, 'pacing': hook}}]})
                    db.add(run)
                    await db.flush()
                    (run_ids if user_id == 1 else []).append(run.id)
                    if user_id == 2:
                        other_id = run.id
            await db.commit()

        async def test_db():
            async with sessions() as session:
                yield session
        app.dependency_overrides[get_db] = test_db
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url='http://test') as client:
                # Validation: likes > views, completion out of range, other user's run.
                bad = await client.post(f'/api/podcasts/{run_ids[0]}/performance',
                                        json={'views': 10, 'likes': 11, 'completion_rate': 50})
                assert bad.status_code == 400
                assert (await client.post(f'/api/podcasts/{run_ids[0]}/performance',
                        json={'views': 10, 'likes': 1, 'completion_rate': 101})).status_code == 422
                assert (await client.post(f'/api/podcasts/{other_id}/performance',
                        json={'views': 10, 'likes': 1, 'completion_rate': 50})).status_code in (403, 404)

                # Higher hook score -> more views/completion in this fixture.
                for run_id, views, likes, completion in (
                        (run_ids[0], 1000, 30, 20.0),
                        (run_ids[1], 5000, 250, 40.0),
                        (run_ids[2], 20000, 1600, 60.0)):
                    resp = await client.post(f'/api/podcasts/{run_id}/performance',
                                             json={'views': views, 'likes': likes,
                                                   'completion_rate': completion})
                    assert resp.status_code == 200, resp.text
                    assert resp.json()['performance']['views'] == views
                assert resp.json()['performance']['like_rate'] == 8.0

                # Re-recording overwrites (numbers grow after publishing).
                resp = await client.post(f'/api/podcasts/{run_ids[2]}/performance',
                                         json={'views': 30000, 'likes': 2400,
                                               'completion_rate': 62.0})
                assert resp.json()['performance']['views'] == 30000

                summary = (await client.get('/api/podcasts/performance-summary')).json()
                assert summary['total'] == 3  # other user's run excluded
                assert summary['items'][0]['performance']['views'] == 30000  # views desc
                assert summary['items'][0]['avg_score'] == 5.0
                assert summary['correlations']['hook_vs_completion'] == 1.0
                assert summary['correlations']['avg_score_vs_like_rate'] > 0.9

                history = (await client.get('/api/podcasts/history')).json()
                perf = {i['id']: i['performance'] for i in history['items']}
                assert perf[run_ids[0]]['completion_rate'] == 20.0
        finally:
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()

    asyncio.run(check())
