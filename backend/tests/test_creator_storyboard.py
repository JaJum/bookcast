"""逐句分镜表 (#25): rows, timing, prompts, md/csv export."""
import asyncio

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from app.main import app
from app.models.book import Book, BookList
from app.models.podcast_run import PodcastRun
from app.models.research import Research
from app.services.creator_tools import build_storyboard, storyboard_csv, storyboard_markdown

SCRIPT = '主持人：他睡了五十四年。醒来时，世界还认得他吗？他笑了笑，一句话也没说。'


def test_storyboard_rows_timing_and_prompts():
    rows = build_storyboard(SCRIPT, '罗辑人物传', '三体')
    assert [r['line'] for r in rows] == ['他睡了五十四年。', '醒来时，世界还认得他吗？', '他笑了笑，一句话也没说。']
    assert rows[0]['start'] == 0 and rows[1]['start'] == rows[0]['end']
    assert all(r['duration_seconds'] >= 1.2 for r in rows)
    assert rows[1]['shot'] == '人物特写'  # question cue
    assert all('罗辑人物传' in r['image_prompt'] and '9:16' in r['image_prompt'] for r in rows)
    assert '分镜表' in storyboard_markdown(rows, '罗辑')
    assert storyboard_csv(rows).splitlines()[0].startswith('index,start,end')


def test_storyboard_api_and_export():
    async def check():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            listing = BookList(user_id=1, name='L', source_type='csv')
            db.add(listing)
            await db.flush()
            book = Book(title='三体', book_list_id=listing.id)
            db.add(book)
            await db.flush()
            research = Research(book_id=book.id, themes=['t'], status='completed')
            db.add(research)
            await db.flush()
            done = PodcastRun(research_id=research.id, status='completed',
                              request={'format': 'douyin', 'theme': '罗辑人物传'},
                              result={'drafts': [{'iteration': 1, 'content': SCRIPT}]})
            queued = PodcastRun(research_id=research.id, status='queued',
                                request={'format': 'douyin', 'theme': '维德'})
            db.add_all([done, queued])
            await db.commit()
            done_id, queued_id = done.id, queued.id

        async def test_db():
            async with sessions() as session:
                yield session
        app.dependency_overrides[get_db] = test_db
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                board = await client.get(f'/api/podcasts/{done_id}/storyboard')
                assert board.status_code == 200, board.text
                assert len(board.json()['rows']) == 3
                assert board.json()['total_duration'] > 0

                md = await client.get(f'/api/podcasts/{done_id}/storyboard/export')
                assert md.status_code == 200 and '生图提示词' in md.text
                csv = await client.get(f'/api/podcasts/{done_id}/storyboard/export', params={'fmt': 'csv'})
                assert csv.status_code == 200 and 'image_prompt' in csv.text

                assert (await client.get(f'/api/podcasts/{queued_id}/storyboard')).status_code == 409
        finally:
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()

    asyncio.run(check())
