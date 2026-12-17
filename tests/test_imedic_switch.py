"""facility/imedic_switch.py。接続の確認は imedic_dev に対して行う。"""
import pytest
from dotenv import dotenv_values

from app import config
from facility import imedic_switch as switcher


@pytest.fixture
def root(tmp_path):
    s = config.imedic_db()
    assert s.name == "imedic_dev"
    base = {"HOST": s.host, "PORT": str(s.port), "NAME": s.name, "USER": s.user, "PASSWORD": s.password}
    switcher.save_targets(tmp_path, {
        "current": base,
        "destination": {**base, "HOST": "localhost"},
    })
    lines = [f"IMEDIC_DB_{k}={v}" for k, v in base.items()]
    (tmp_path / ".env").write_text("\n".join(["APP_DB_NAME=keep", *lines]) + "\n", encoding="utf-8")
    return tmp_path


def _run(root, *answers):
    remaining = iter(answers)
    switcher.switch(root, lambda _line: None, lambda _label: next(remaining))


def test_switches_to_destination_and_back_without_touching_other_settings(root):
    before = dotenv_values(root / ".env")
    _run(root, "2")
    assert dotenv_values(root / ".env") == {**before, "IMEDIC_DB_HOST": "localhost"}
    _run(root, "1")
    assert dotenv_values(root / ".env") == before


def test_does_not_switch_when_the_target_cannot_be_reached(root, monkeypatch):
    before = (root / ".env").read_bytes()

    def unreachable(**_kwargs):
        raise switcher.psycopg2.OperationalError("connection refused")

    monkeypatch.setattr(switcher.psycopg2, "connect", unreachable)
    with pytest.raises(switcher.Stop, match="切り替えませんでした"):
        _run(root, "2")
    assert (root / ".env").read_bytes() == before


def test_does_not_switch_to_a_database_without_imedic_tables(root):
    targets = switcher.load_targets(root, lambda _label: "")
    targets["destination"]["NAME"] = "postgres"
    switcher.save_targets(root, targets)
    before = (root / ".env").read_bytes()
    with pytest.raises(switcher.Stop, match="読めない"):
        _run(root, "2")
    assert (root / ".env").read_bytes() == before


def test_changes_only_the_chosen_environment(root):
    production = root / ".env.production"
    production.write_bytes((root / ".env").read_bytes())
    trial_before = (root / ".env").read_bytes()
    _run(root, "1", "2")
    assert dotenv_values(production)["IMEDIC_DB_HOST"] == "localhost"
    assert (root / ".env").read_bytes() == trial_before


def test_first_run_takes_the_destination_from_the_existing_settings(tmp_path):
    (tmp_path / ".env").write_text(
        "IMEDIC_DB_HOST=db.example.invalid\nIMEDIC_DB_PORT=6543\nIMEDIC_DB_NAME=imedic\n"
        "IMEDIC_DB_USER=reader\nIMEDIC_DB_PASSWORD=fictional\n", encoding="utf-8",
    )

    def never(label):
        raise AssertionError(f"聞かれた: {label}")

    targets = switcher.load_targets(tmp_path, never)
    assert targets["destination"]["HOST"] == "db.example.invalid"
    assert targets["current"] == {
        "HOST": "127.0.0.1", "PORT": "5432", "NAME": "imedic", "USER": "reader", "PASSWORD": "fictional",
    }
