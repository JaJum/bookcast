import logging

from app.core.logging_config import MAX_MESSAGE, NOISY_LOGGERS, RedactFilter, setup_logging


def test_noisy_loggers_at_warning(tmp_path, monkeypatch):
    monkeypatch.setenv('LOG_DIR', str(tmp_path))
    setup_logging()
    for name in NOISY_LOGGERS:
        assert logging.getLogger(name).level == logging.WARNING


def test_redact_filter_truncates_and_masks():
    record = logging.LogRecord('x', logging.INFO, '', 0,
                               'prompt=' + 'a' * 5000 + ' sk-1234567890abcdef', (), None)
    assert RedactFilter().filter(record) is True
    assert len(record.getMessage()) <= MAX_MESSAGE + 40
    assert 'sk-1234567890' not in record.getMessage()
