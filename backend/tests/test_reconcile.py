import asyncio
from unittest.mock import patch

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import reconcile
from app.core.database import Base
from app.models.book import Book, BookList
from app.models.research import Research


def test_zombie_running_marked_interrupted_active_kept():
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            listing = BookList(user_id=1, name='T', source_type='csv'); db.add(listing); await db.flush()
            book = Book(title='B', book_list_id=listing.id); db.add(book); await db.flush()
            zombie = Research(book_id=book.id, themes=[], match_mode='any', status='running')
            alive = Research(book_id=book.id, themes=[], match_mode='any', status='running')
            db.add_all([zombie, alive]); await db.commit()
            return zombie.id, alive.id

    zombie_id, alive_id = asyncio.run(setup())
    active = {('app.tasks.research_tasks.run_research_task', alive_id)}
    with patch.object(reconcile, 'engine', engine), patch.object(reconcile, 'active_job_keys', return_value=active):
        assert asyncio.run(reconcile.reconcile_interrupted()) == 1

    async def verify():
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            assert (await db.get(Research, zombie_id)).status == 'interrupted'
            assert (await db.get(Research, alive_id)).status == 'running'
        await engine.dispose()
    asyncio.run(verify())
