import os
import subprocess
import sys


def test_alembic_upgrade_head_on_empty_db(tmp_path):
    env = {**os.environ, 'DATABASE_URL': f'sqlite+aiosqlite:///{tmp_path}/mig.db'}
    result = subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'],
                            capture_output=True, text=True, env=env, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    result = subprocess.run([sys.executable, '-m', 'alembic', 'current'],
                            capture_output=True, text=True, env=env, timeout=60)
    assert '002' in result.stdout
