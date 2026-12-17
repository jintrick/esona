"""施設で、本番と開発用の設定ファイル・施設DB・ポートが混ざらないこと。"""
import os

import pytest

from app import access_migration, batch_log, config
from facility import trial_setup

TRIAL = {
    "APP_DB_HOST": "127.0.0.1", "APP_DB_PORT": "5433", "APP_DB_NAME": "esona_app_trial",
    "APP_DB_USER": "app_user", "APP_DB_PASSWORD": "fictional-app",
    "IMEDIC_DB_HOST": "db.example.invalid", "IMEDIC_DB_PORT": "6543", "IMEDIC_DB_NAME": "imedic",
    "IMEDIC_DB_USER": "reader", "IMEDIC_DB_PASSWORD": "fictional-reader",
    "APP_PORT": "8001", "TRIAL_APP_URL": "http://example.invalid:8001/",
}


def test_first_production_settings_use_their_own_database_and_the_local_imedic():
    values = trial_setup.initial_production_settings(TRIAL)
    assert values["APP_DB_NAME"] == "esona_app"
    assert (values["IMEDIC_DB_HOST"], values["IMEDIC_DB_PORT"]) == ("127.0.0.1", "5432")
    assert values["APP_DB_PASSWORD"] == "fictional-app"
    assert "TRIAL_APP_URL" not in values


@pytest.mark.parametrize(("production_exists", "production", "expected"), [
    (False, False, "8001"),
    (True, False, "8002"),
    (True, True, "8001"),
])
def test_trial_leaves_the_port_to_production_once_production_exists(
    monkeypatch, tmp_path, production_exists, production, expected,
):
    path = tmp_path / ".env.production"
    if production_exists:
        path.write_text("", encoding="utf-8")
    monkeypatch.setattr(trial_setup, "PRODUCTION_ENV", path)
    monkeypatch.setattr(trial_setup, "PRODUCTION", production)
    values = dict(TRIAL)
    trial_setup.ensure_trial_settings(values)
    assert values["APP_PORT"] == expected


def test_saving_production_settings_leaves_trial_settings_untouched(monkeypatch, tmp_path):
    trial = tmp_path / ".env"
    trial.write_text("APP_DB_NAME=esona_app_trial\n", encoding="utf-8")
    monkeypatch.setattr(trial_setup, "ENV", tmp_path / ".env.production")
    monkeypatch.setattr(trial_setup, "say", lambda *_: None)
    trial_setup.write_env({"APP_DB_NAME": "esona_app"})
    trial_setup.write_env({"APP_DB_NAME": "esona_app", "APP_PORT": "8001"})
    assert trial.read_text(encoding="utf-8") == "APP_DB_NAME=esona_app_trial\n"
    assert not (tmp_path / ".env.bak").exists()


def test_settings_file_follows_the_environment_variable(monkeypatch, tmp_path):
    monkeypatch.delenv("ESONA_ENV_FILE", raising=False)
    assert config.env_file(tmp_path) == tmp_path / ".env"
    monkeypatch.setenv("ESONA_ENV_FILE", str(tmp_path / ".env.production"))
    assert config.env_file(tmp_path) == tmp_path / ".env.production"


def test_log_masks_the_password_of_the_settings_file_in_use(monkeypatch, tmp_path):
    path = tmp_path / ".env.production"
    path.write_text("APP_DB_PASSWORD=only-in-production\n", encoding="utf-8")
    monkeypatch.setenv("ESONA_ENV_FILE", str(path))
    with batch_log.BatchLogger("test", tmp_path / "test.log", app_root=tmp_path) as log:
        log.record("value: only-in-production")
    assert "only-in-production" not in (tmp_path / "test.log").read_text(encoding="utf-8")


@pytest.mark.parametrize(("answer", "expected"), [("1", "esona_app"), ("2", "esona_app_trial")])
def test_access_migration_writes_to_the_chosen_database(monkeypatch, tmp_path, answer, expected):
    (tmp_path / ".env").write_text("APP_DB_NAME=esona_app_trial\n", encoding="utf-8")
    (tmp_path / ".env.production").write_text("APP_DB_NAME=esona_app\n", encoding="utf-8")
    monkeypatch.setattr(os, "environ", dict(os.environ))
    answers = iter(["", answer])
    access_migration.choose_environment(tmp_path, read=lambda _prompt: next(answers))
    assert os.environ["APP_DB_NAME"] == expected


@pytest.mark.parametrize(("environment", "shown"), [("trial", True), ("production", False), (None, False)])
def test_only_the_trial_app_is_marked_on_screen(monkeypatch, environment, shown):
    from bs4 import BeautifulSoup
    from app.main import templates

    if environment is None:
        monkeypatch.delenv("ESONA_ENVIRONMENT", raising=False)
    else:
        monkeypatch.setenv("ESONA_ENVIRONMENT", environment)
    html = templates.env.get_template("base.html").render()
    label = config.environment_label()
    assert bool(label) is shown
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one('nav[data-ui="crumbs"] li[data-ui="crumbs-root"]')
    assert root is not None
    name = root.select_one('a[href="/"], span[aria-current="page"]')
    assert name is not None
    rendered_label = root.select_one('[data-ui="environment-label"]')
    assert (rendered_label is not None) is shown
    if rendered_label is not None:
        assert name.find_next_sibling() is rendered_label
        assert rendered_label.get_text(strip=True) == label
