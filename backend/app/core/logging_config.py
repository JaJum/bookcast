"""Central logging: noisy libraries at WARNING, rotation, redaction.

AutoGen/httpx/SQLAlchemy at INFO dump full prompts and page bodies
(80MB for one task). Business logs should carry event/run_id/error_type,
never content.
"""
import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

NOISY_LOGGERS = ('autogen_core', 'autogen_agentchat', 'httpx', 'httpcore',
                 'sqlalchemy.engine', 'openai', 'rq.worker')
_SECRET = re.compile(r'(sk-[A-Za-z0-9_-]{8,}|api[_-]?key[=:\s]+\S+)', re.I)
MAX_MESSAGE = 2000


class RedactFilter(logging.Filter):
    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:
            return True
        if len(message) > MAX_MESSAGE:
            message = message[:MAX_MESSAGE] + f'…[truncated {len(message)} chars]'
        record.msg = _SECRET.sub('[redacted]', message)
        record.args = ()
        return True


def setup_logging() -> None:
    level = os.getenv('LOG_LEVEL', 'INFO').upper()
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    log_dir = os.getenv('LOG_DIR', 'logs')
    try:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(
            Path(log_dir) / 'app.log', maxBytes=10 * 1024 * 1024,
            backupCount=5, encoding='utf-8'))
    except OSError:
        pass  # read-only fs: console only
    for handler in handlers:
        handler.addFilter(RedactFilter())
    logging.basicConfig(level=level, handlers=handlers, force=True,
                        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
