"""稿件历史库 (#24): list/search/favorite/regenerate/export."""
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


def test_history_search_favorite_regenerate_export():
    async def check():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        ids = {}
        async with sessions() as db:
            for user_id, book_title in ((1, '三体'), (2, '别人的书')):
                listing = BookList(user_id=user_id, name='L', source_type='csv')
                db.add(listing)
                await db.flush()
                book = Book(title=book_title, book_list_id=listing.id)
                db.add(book)
                await db.flush()
                research = Research(book_id=book.id, themes=['t'], status='completed')
                db.add(research)
                await db.flush()
                ids[user_id] = research.id
            luoji = PodcastRun(research_id=ids[1], status='completed', favorite=True,
                               request={'format': 'douyin', 'speaker_count': 1, 'theme': '罗辑人物传'},
                               result={'drafts': [{'iteration': 1, 'content': '主持人：面壁者罗辑，睡了五十四年。'}],
                                       'reviews': [{'iteration': 1, 'approved': True, 'scores': {'hook': 5}}],
                                       'publish_pack': {'title': '罗辑的一生', 'hashtags': ['三体']}})
            weide = PodcastRun(research_id=ids[1], status='needs_revision',
                               request={'format': 'douyin', 'speaker_count': 1, 'theme': '维德人物传'},
                               result={'drafts': [{'iteration': 1, 'content': '主持人：前进，前进。'}],
                                       'reviews': [{'iteration': 1, 'approved': False, 'scores': {'hook': 3}}]})
            other = PodcastRun(research_id=ids[2], status='completed',
                               request={'format': 'douyin', 'theme': '罗辑'},
                               result={'drafts': [{'iteration': 1, 'content': '主持人：别人的稿。'}]})
            db.add_all([luoji, weide, other])
            await db.commit()
            luoji_id, weide_id = luoji.id, weide.id

        async def test_db():
            async with sessions() as session:
                yield session
        app.dependency_overrides[get_db] = test_db
        try:
            with patch('app.api.podcasts.enqueue_podcast') as enqueue, \
                    patch('app.api.podcasts.creation_guard', _no_guard), \
                    patch('app.api.podcasts.check_rate'):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                    history = (await client.get('/api/podcasts/history')).json()
                    assert history['total'] == 2  # other user's run excluded
                    assert history['items'][0]['theme'] == '维德人物传'  # newest first

                    found = (await client.get('/api/podcasts/history', params={'q': '面壁者'})).json()
                    assert [i['id'] for i in found['items']] == [luoji_id]
                    assert found['items'][0]['scores'] == {'hook': 5}
                    assert found['items'][0]['book_title'] == '三体'

                    favs = (await client.get('/api/podcasts/history', params={'favorite_only': True})).json()
                    assert [i['id'] for i in favs['items']] == [luoji_id]

                    toggled = await client.post(f'/api/podcasts/{weide_id}/favorite', json={'favorite': True})
                    assert toggled.json()['favorite'] is True
                    favs = (await client.get('/api/podcasts/history', params={'favorite_only': True})).json()
                    assert favs['total'] == 2

                    regen = await client.post(f'/api/podcasts/{luoji_id}/regenerate')
                    assert regen.status_code == 200, regen.text
                    assert regen.json()['id'] != luoji_id and regen.json()['status'] == 'queued'
                    assert regen.json()['theme'] == '罗辑人物传'
                    enqueue.assert_called_once_with(regen.json()['id'])
                    # Queued regeneration blocks another one for the same research.
                    assert (await client.post(f'/api/podcasts/{luoji_id}/regenerate')).status_code == 409

                    exported = await client.get(f'/api/podcasts/{luoji_id}/export')
                    assert exported.status_code == 200
                    names = zipfile.ZipFile(io.BytesIO(exported.content)).namelist()
                    assert {'文案.txt', '字幕.srt', '发布包.md'} <= set(names)
                    # Queued run has no draft yet.
                    assert (await client.get(f"/api/podcasts/{regen.json()['id']}/export")).status_code == 409
        finally:
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()

    asyncio.run(check())
