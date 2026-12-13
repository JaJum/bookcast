"""合集批量生成 (#23): queue, progress, whole-series zip export."""
import asyncio
import io
import zipfile
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from app.main import app
from app.models.book import Book, BookList
from app.models.podcast_run import PodcastRun
from app.models.research import Research


@asynccontextmanager
async def _no_guard(key):
    yield


def _setup():
    async def build():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            listing = BookList(user_id=1, name='Test', source_type='csv')
            db.add(listing)
            await db.flush()
            book = Book(title='三体', book_list_id=listing.id)
            db.add(book)
            await db.flush()
            research = Research(book_id=book.id, themes=['t'], status='completed')
            db.add(research)
            await db.commit()
            return engine, sessions, research.id
    return asyncio.run(build())


def test_batch_queue_progress_and_export():
    engine, sessions, research_id = _setup()

    async def check():
        async def test_db():
            async with sessions() as session:
                yield session
        app.dependency_overrides[get_db] = test_db
        try:
            with patch('app.api.podcasts.enqueue_podcast') as enqueue, \
                    patch('app.api.podcasts.creation_guard', _no_guard), \
                    patch('app.api.podcasts.check_rate'):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                    dup = await client.post('/api/podcasts/batch', json={
                        'research_id': research_id,
                        'episodes': [{'theme': '罗辑'}, {'theme': '罗辑'}]})
                    assert dup.status_code == 400

                    created = await client.post('/api/podcasts/batch', json={
                        'research_id': research_id,
                        'episodes': [{'theme': '罗辑人物传', 'hook': '面壁者'},
                                     {'theme': '维德人物传', 'hook': '前进'},
                                     {'theme': '程心人物传'}]})
                    assert created.status_code == 200, created.text
                    batch = created.json()
                    assert batch['total'] == 3 and batch['progress_percent'] == 0
                    assert [e['theme'] for e in batch['episodes']] == ['罗辑人物传', '维德人物传', '程心人物传']
                    assert enqueue.call_count == 3
                    batch_id = batch['batch_id']

                    # A second batch while episodes are queued conflicts.
                    again = await client.post('/api/podcasts/batch', json={
                        'research_id': research_id, 'episodes': [{'theme': '章北海'}]})
                    assert again.status_code == 409

                    progress = await client.get(f'/api/podcasts/batch/{batch_id}')
                    assert progress.json()['counts'] == {'queued': 3}
                    assert (await client.get('/api/podcasts/batch/nope')).status_code == 404

                    # Finish episode 1 with a draft + publish pack, then export.
                    async with sessions() as db:
                        run = await db.get(PodcastRun, batch['episodes'][0]['run_id'])
                        run.status = 'completed'
                        run.result = {'drafts': [{'iteration': 1, 'content': '主持人：他睡了五十四年。醒来时，世界已经变了。'}],
                                      'publish_pack': {'title': '罗辑的一生', 'hashtags': ['三体'],
                                                       'series_plan': [{'theme': '维德', 'hook': '前进'}]}}
                        await db.commit()
                    progress = await client.get(f'/api/podcasts/batch/{batch_id}')
                    assert progress.json()['progress_percent'] == 33
                    assert progress.json()['episodes'][0]['has_draft'] is True

                    exported = await client.get(f'/api/podcasts/batch/{batch_id}/export')
                    assert exported.status_code == 200
                    names = zipfile.ZipFile(io.BytesIO(exported.content)).namelist()
                    assert '合集清单.md' in names
                    assert '01-罗辑人物传/文案.txt' in names
                    assert '01-罗辑人物传/字幕.srt' in names
                    assert '01-罗辑人物传/发布包.md' in names
                    assert '02-维德人物传/状态.txt' in names  # unfinished episode still listed
                    archive = zipfile.ZipFile(io.BytesIO(exported.content))
                    assert '他睡了五十四年' in archive.read('01-罗辑人物传/文案.txt').decode()
                    assert '-->' in archive.read('01-罗辑人物传/字幕.srt').decode()
        finally:
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()

    asyncio.run(check())
