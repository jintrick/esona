"""facility/rename_app_db.py を、開発用 PostgreSQL の使い捨ての DB で確かめる。"""
import uuid

import pytest

from app import config
from facility import rename_app_db as target

pytestmark = pytest.mark.slow


@pytest.fixture
def setup(tmp_path):
    s = config.app_db()
    env = {"APP_DB_HOST": s.host, "APP_DB_PORT": str(s.port), "APP_DB_USER": s.user, "APP_DB_PASSWORD": s.password}
    suffix = uuid.uuid4().hex[:8]
    old, new = f"esona_app_test_rename_old_{suffix}", f"esona_app_test_rename_new_{suffix}"
    admin = target._connect(env, "postgres")
    with admin.cursor() as cur:
        cur.execute(f'CREATE DATABASE "{old}"')
    conn = target._connect(env, old)
    with conn.cursor() as cur:
        cur.execute("CREATE TABLE kept (v int); INSERT INTO kept VALUES (7)")
    conn.close()
    path = tmp_path / ".env"
    lines = [*(f"{k}={v}" for k, v in env.items()), f"APP_DB_NAME={old}", "OTHER=untouched"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        yield env, path, old, new
    finally:
        with admin.cursor() as cur:
            for name in (old, new):
                cur.execute(f'DROP DATABASE IF EXISTS "{name}"')
        admin.close()


def _run(path, old, new):
    target.rename(path, lambda _line: None, old, new)


def test_renames_database_and_env_keeping_data(setup):
    env, path, old, new = setup
    before = path.read_text(encoding="utf-8")
    _run(path, old, new)
    assert path.read_text(encoding="utf-8") == before.replace(old, new)
    conn = target._connect(env, new)
    with conn.cursor() as cur:
        cur.execute("SELECT v FROM kept")
        assert cur.fetchone() == (7,)
    conn.close()
    _run(path, old, new)  # 2回目は何もしない


def test_changes_nothing_while_the_database_is_in_use(setup):
    env, path, old, new = setup
    before = path.read_bytes()
    conn = target._connect(env, old)
    try:
        with pytest.raises(target.Stop, match="使用中"):
            _run(path, old, new)
    finally:
        conn.close()
    assert path.read_bytes() == before


def test_restores_database_name_when_env_cannot_be_written(setup, monkeypatch):
    env, path, old, new = setup
    before = path.read_bytes()

    def fail(*_args):
        raise OSError("write failed")

    monkeypatch.setattr(target, "_write_name", fail)
    with pytest.raises(OSError):
        _run(path, old, new)
    assert path.read_bytes() == before
    target._connect(env, old).close()


def test_finishes_env_when_only_the_database_was_renamed(setup):
    env, path, old, new = setup
    admin = target._connect(env, "postgres")
    with admin.cursor() as cur:
        target._rename(cur, old, new)
    admin.close()
    _run(path, old, new)
    assert f"APP_DB_NAME={new}\n" in path.read_text(encoding="utf-8")
