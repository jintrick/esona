"""facility/imedic_check.py の、番号の比較と、実際の i-MEDIC DB に対する調査。"""
import datetime as dt

import pytest

from app import config
from facility import imedic_check as check


def _admission(pt_num, rireki_id, day=1):
    return (pt_num, dt.date(2026, 8, day), "10:00:00", "52", rireki_id)


def test_patients_are_matched_by_resident_id_and_compared_by_ptid():
    current = check.patient_numbers([(1, "001"), (2, "002"), (3, "003")])
    destination = check.patient_numbers([(1, "1"), (9, "2"), (4, "4")])
    assert check.compare(current, destination) == check.Comparison(
        same=1, different=1, only_current=1, only_destination=1,
    )


def test_admissions_are_matched_by_resident_and_date_and_compared_by_rireki_id():
    current = check.admission_numbers([_admission("1", "10"), _admission("1", "11", 2)])
    destination = check.admission_numbers([_admission("1", "10"), _admission("1", "99", 2)])
    result = check.compare(current, destination)
    assert (result.same, result.different) == (1, 1)


@pytest.fixture
def imedic_dev():
    s = config.imedic_db()
    assert s.name == "imedic_dev"
    return check.Target(s.host, s.port, s.user, s.password, s.name)


def test_finds_the_imedic_database_and_not_the_others(imedic_dev):
    # 開発機には接続してはならないデータベースがあるので、一覧から探さず名前を指定する。
    other = check.Target(imedic_dev.host, imedic_dev.port, imedic_dev.user, imedic_dev.password, "postgres")
    assert check.is_imedic(imedic_dev)
    assert not check.is_imedic(other)


def test_every_import_query_is_readable_on_imedic_dev(imedic_dev):
    conn = check.connect(imedic_dev)
    try:
        ok, problems = check.check_queries(conn)
    finally:
        conn.close()
    assert problems == []
    assert ok > 0


def test_reports_a_query_whose_table_is_missing(imedic_dev):
    # postgres データベースには i-MEDIC のテーブルが無い。
    other = check.Target(imedic_dev.host, imedic_dev.port, imedic_dev.user, imedic_dev.password, "postgres")
    conn = check.connect(other)
    try:
        _ok, problems = check.check_queries(conn)
    finally:
        conn.close()
    reasons = dict(problems)
    assert reasons["calendar_admissions.sql"].startswith("42P01")


def test_destination_is_never_the_current_server(tmp_path):
    env = {"IMEDIC_DB_HOST": "127.0.0.1", "IMEDIC_DB_PORT": "5432", "IMEDIC_DB_NAME": "imedic", "IMEDIC_DB_USER": "u"}
    targets = tmp_path / "imedic_targets.json"
    assert check.destination_settings(env, targets) is None
    targets.write_text('{"destination": {"HOST": "db.example.invalid"}}', encoding="utf-8")
    assert check.destination_settings(env, targets)["HOST"] == "db.example.invalid"
