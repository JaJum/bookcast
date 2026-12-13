"""Compose healthcheck: exit 0 only if a worker for the queue heartbeated recently."""
import sys
from datetime import datetime, timezone

from redis import Redis
from rq import Worker

from app.core.config import settings

queue = sys.argv[1] if len(sys.argv) > 1 else 'research'
conn = Redis.from_url(settings.REDIS_URL, protocol=2, socket_connect_timeout=2, socket_timeout=2)
now = datetime.now(timezone.utc).replace(tzinfo=None)
for worker in Worker.all(connection=conn):
    heartbeat = getattr(worker, 'last_heartbeat', None)
    if heartbeat and (now - heartbeat).total_seconds() <= 120 and any(q.name == queue for q in worker.queues):
        sys.exit(0)
sys.exit(1)
