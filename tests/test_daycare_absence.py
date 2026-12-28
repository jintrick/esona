"""デイケア休み連絡。i-MEDIC の記録が変わったときの未処理・処理済み・取り消しの扱い、保存の競合、画面、読めないときの表示を確かめる。

i-MEDIC の読み取りは差し替え（記録を自由に作る）、独自データ用DBは実物を使う。
利用者ごとに使う ptid を変え、テストの後で行を消す。
"""
from __future__ import annotations

import datetime as dt
import random
import re

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import daycare_absence, db, importer, main
from app.main import app

DAY = dt.date(2026, 12, 28)
PREVIOUS_DAY = dt.date(2026, 12, 24)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def imedic(monkeypatch):
    """i-MEDIC の記録の一覧。テストが中身を書き換える。"""
    records: dict[tuple, dict] = {}
    monkeypatch.setattr(importer, "fetch_daycare_absences", lambda *args, **kwargs: [dict(r) for r in records.values()])
    return records


@pytest.fixture()
def operator(monkeypatch):
    current = {"value": {"operator_id": "U001", "display_name": "職員A"}}
    monkeypatch.setattr(main, "_operator", lambda request: current["value"])
    return current


@pytest.fixture()
def ptids():
    """テストが使う利用者IDを作り、終わったら、その利用者の行を消す。"""
    used: list[int] = []

    def new() -> int:
        value = random.randint(800_000_000, 899_999_999)
        used.append(value)
        return value

    yield new
    with db.app_cursor() as cur:
        cur.execute("DELETE FROM daycare_absence_check WHERE ptid = ANY(%s)", (used,))


def make_record(ptid: int, *, no: int = 1, date: dt.date = DAY, time: str | None = "10:00",
                body: str = "【休み連絡】1/5は休みます", name: str = "テスト 太郎", number: str = "900000001",
                writer: str | None = "職員B") -> dict:
    return {
        "kikan_cd": "1000", "ptid": ptid, "jigyosyo_no": "1151280015", "syurui_cd": "16",
        "keikakiroku_no": no, "st_no": 0, "kisai_date": date, "kisai_time": time, "body": body,
        "writer_name": writer, "resident_name": name, "resident_number": number,
    }


# 処理済みの一覧の列の位置: 記載日時・利用者ID・氏名・本文・記載者・処理した職員・処理日時・処理済み。
HANDLED = 5


def key_of(record: dict) -> tuple:
    return daycare_absence.key_of(record)


def put(imedic: dict, record: dict) -> None:
    imedic[key_of(record)] = record


def page_rows(client: TestClient, query: str = "") -> list[dict]:
    """一覧の行。記録のキー・版・本文の札・本文・処理済みの状態。"""
    soup = BeautifulSoup(client.get(f"/daycare-absence/{query}").text, "html.parser")
    rows = []
    for tr in soup.select("#daycare-absence-table tbody tr"):
        form = tr.select_one("form[data-daycare-check]")
        body = tr.select_one(".daycare-absence__body")
        rows.append({
            "record": form.select_one('input[name="record"]')["value"],
            "version": int(form.select_one('input[name="version"]')["value"]),
            "digest": form.select_one('input[name="digest"]')["value"],
            "body": body.get_text(" ", strip=True),
            "checked": form.select_one('input[type="checkbox"]').has_attr("checked"),
            "state": tr.get("data-state"),
            "cells": [td.get_text(" ", strip=True) for td in tr.select("td")],
        })
    return rows


def row_for(client: TestClient, key: tuple, query: str = "") -> dict | None:
    encoded = daycare_absence.encode_key(key)
    return next((row for row in page_rows(client, query) if row["record"] == encoded), None)


def post(client: TestClient, action: str, key: tuple, version: int, digest: str = "", *, view: str = "pending",
         month: str = ""):
    return client.post(f"/daycare-absence/{action}", data={
        "record": daycare_absence.encode_key(key), "version": str(version), "digest": digest,
        "view": view, "month": month,
    }, follow_redirects=False)


def check(client: TestClient, key: tuple, *, record_body: str | None = None, body_seen: str | None = None,
          version: int | None = None):
    """画面を開いて、その行の版と本文の札を取り、処理済みにする。"""
    row = row_for(client, key)
    assert row is not None, "未処理の一覧に行が無い"
    return post(client, "check", key, row["version"] if version is None else version, row["digest"])


def notice_text(client: TestClient) -> str:
    return BeautifulSoup(client.get("/daycare-absence/notice").text, "html.parser").get_text(" ", strip=True)


def notice_count(client: TestClient) -> int | None:
    """ホームのお知らせの件数。件数を出していない（読めなかった）ときは None。"""
    match = re.search(r"(\d+) ?件", notice_text(client))
    return int(match.group(1)) if match else None


def test_pending_list_orders_newest_first_and_keeps_unreadable_times(client, imedic, ptids):
    ptid = ptids()
    put(imedic, make_record(ptid, no=1, date=PREVIOUS_DAY, time="9:00", body="【休み連絡】A"))
    put(imedic, make_record(ptid, no=2, date=DAY, time="10:00", body="【休み連絡】B"))
    put(imedic, make_record(ptid, no=3, date=DAY, time="9:00", body="【休み連絡】C"))
    put(imedic, make_record(ptid, no=4, date=DAY, time="99:99", body="【休み連絡】D"))
    put(imedic, make_record(ptid, no=5, date=DAY, time=None, body="【休み連絡】E"))

    labels = [row["body"].replace("【休み連絡】", "") for row in page_rows(client)]

    # 同じ日は時刻の新しい順。読めない時刻（99:99・空）は同じ日の末尾で、その中は記録番号の大きい順。前の日は後ろ。
    assert labels == ["B", "C", "E", "D", "A"]


def test_checked_record_leaves_pending_and_appears_in_history_with_staff(client, imedic, ptids, operator):
    ptid = ptids()
    record = make_record(ptid, no=7)
    put(imedic, record)

    response = check(client, key_of(record))
    assert response.status_code == 303
    assert response.headers["location"] == "/daycare-absence/?view=pending"
    assert row_for(client, key_of(record)) is None, "処理済みは未処理に出ない"

    history = row_for(client, key_of(record), "?view=done&month=2026-12")
    assert history is not None and history["checked"] is True
    assert history["cells"][HANDLED] == "職員A", "処理した職員が分かる"

    response = post(client, "uncheck", key_of(record), history["version"], history["digest"], view="done", month="2026-12")
    assert response.headers["location"] == "/daycare-absence/?view=done&month=2026-12"
    assert row_for(client, key_of(record)) is not None, "未処理に戻すと、一覧に戻る"


def test_two_checks_from_the_same_list_keep_the_first_staff_and_do_not_error(client, imedic, ptids, operator):
    ptid = ptids()
    record = make_record(ptid, no=8)
    put(imedic, record)
    seen = row_for(client, key_of(record))

    operator["value"] = {"operator_id": "U001", "display_name": "職員A"}
    assert post(client, "check", key_of(record), seen["version"], seen["digest"]).status_code == 303

    operator["value"] = {"operator_id": "U002", "display_name": "職員B"}
    response = post(client, "check", key_of(record), seen["version"], seen["digest"])
    assert response.status_code == 303
    assert "changed=1" not in response.headers["location"], "保存の競合は、エラーにせず一覧へ戻す"

    history = row_for(client, key_of(record), "?view=done&month=2026-12")
    assert history["cells"][HANDLED] == "職員A", "先に処理した職員が残る"


def test_stale_screen_cannot_undo_a_later_save(client, imedic, ptids, operator):
    ptid = ptids()
    record = make_record(ptid, no=9)
    put(imedic, record)
    stale = row_for(client, key_of(record))

    check(client, key_of(record))
    history = row_for(client, key_of(record), "?view=done&month=2026-12")
    post(client, "uncheck", key_of(record), history["version"], history["digest"], view="done", month="2026-12")

    # 版 0 の古い画面からの処理は、先の操作を上書きしない
    post(client, "check", key_of(record), stale["version"], stale["digest"])
    assert row_for(client, key_of(record)) is not None, "古い画面の処理で未処理が処理済みに変わらない"


def test_changed_body_returns_record_to_pending_and_same_body_stays_done(client, imedic, ptids):
    ptid = ptids()
    record = make_record(ptid, no=10, body="【休み連絡】1/5は休みます")
    put(imedic, record)
    check(client, key_of(record))

    imedic[key_of(record)]["body"] = "【休み連絡】1/6は休みます"
    changed = row_for(client, key_of(record))
    assert changed is not None and changed["state"] == "updated", "直されたら未処理（本文が更新された）"
    assert notice_count(client) == len(page_rows(client)) == 1

    check(client, key_of(record))
    assert row_for(client, key_of(record)) is None
    # 本文が処理時と同じに戻っても、もう未処理にはならない（処理済みの記録の本文と現在の本文が同じ）
    assert row_for(client, key_of(record), "?view=done&month=2026-12") is not None


def test_time_only_change_does_not_return_record_to_pending(client, imedic, ptids):
    ptid = ptids()
    record = make_record(ptid, no=11, time="10:00")
    put(imedic, record)
    check(client, key_of(record))

    imedic[key_of(record)]["kisai_time"] = "11:00"
    assert row_for(client, key_of(record)) is None


def test_deleted_checked_record_returns_with_its_original_body_and_can_be_cancelled(client, imedic, ptids, operator):
    ptid = ptids()
    record = make_record(ptid, no=12, body="【休み連絡】元の本文")
    put(imedic, record)
    check(client, key_of(record))

    del imedic[key_of(record)]
    cancelled = row_for(client, key_of(record))
    assert cancelled is not None, "処理済みの記録が消されると、未処理に戻る"
    assert cancelled["state"] == "cancelled" and "元の本文" in cancelled["body"]

    operator["value"] = {"operator_id": "U003", "display_name": "職員C"}
    response = post(client, "check", key_of(record), cancelled["version"], cancelled["digest"])
    assert response.status_code == 303
    assert row_for(client, key_of(record)) is None

    history = row_for(client, key_of(record), "?view=done&month=2026-12")
    assert history is not None and "元の本文" in history["body"], "履歴に元の本文が残る"
    assert history["cells"][HANDLED] == "職員C", "取り消しを処理した職員が分かる"

    post(client, "uncheck", key_of(record), history["version"], history["digest"], view="done", month="2026-12")
    assert row_for(client, key_of(record))["state"] == "cancelled", "取り消しを戻すと、未処理の取り消しに戻る"


def test_record_returning_after_cancellation_is_pending_until_checked_again(client, imedic, ptids):
    ptid = ptids()
    record = make_record(ptid, no=13, body="【休み連絡】戻る記録")
    put(imedic, record)
    check(client, key_of(record))
    del imedic[key_of(record)]
    cancelled = row_for(client, key_of(record))
    check(client, key_of(record), version=cancelled["version"])

    put(imedic, record)
    restored = row_for(client, key_of(record))
    assert restored is not None and restored["state"] == "restored"

    check(client, key_of(record))
    assert row_for(client, key_of(record)) is None


def test_check_is_refused_when_i_medic_changed_after_the_screen_was_opened(client, imedic, ptids):
    ptid = ptids()
    record = make_record(ptid, no=14, body="【休み連絡】開いたときの本文")
    put(imedic, record)
    seen = row_for(client, key_of(record))

    imedic[key_of(record)]["body"] = "【休み連絡】あとで直された本文"
    response = post(client, "check", key_of(record), seen["version"], seen["digest"])
    assert response.status_code == 303
    assert "changed=1" in response.headers["location"]
    assert row_for(client, key_of(record)) is not None, "何も保存しない"
    assert "あとで直された本文" in row_for(client, key_of(record))["body"]


def test_same_resident_new_record_is_pending_even_after_an_earlier_one_was_checked(client, imedic, ptids):
    ptid = ptids()
    first = make_record(ptid, no=15)
    second = make_record(ptid, no=16)
    put(imedic, first)
    check(client, key_of(first))
    put(imedic, second)

    assert row_for(client, key_of(first)) is None
    assert row_for(client, key_of(second)) is not None


def test_history_is_listed_by_record_month_and_month_must_be_valid(client, imedic, ptids):
    ptid = ptids()
    december = make_record(ptid, no=17, date=dt.date(2026, 12, 28))
    january = make_record(ptid, no=18, date=dt.date(2027, 1, 5))
    put(imedic, december)
    put(imedic, january)
    check(client, key_of(december))
    check(client, key_of(january))

    assert row_for(client, key_of(december), "?view=done&month=2026-12") is not None
    assert row_for(client, key_of(december), "?view=done&month=2027-01") is None
    assert row_for(client, key_of(january), "?view=done&month=2027-01") is not None
    assert client.get("/daycare-absence/?view=done&month=abc").status_code == 400
    assert client.get("/daycare-absence/?view=other").status_code == 400


def test_uncheck_is_refused_when_the_record_changed_after_the_history_was_opened(client, imedic, ptids):
    ptid = ptids()
    record = make_record(ptid, no=21, body="【休み連絡】履歴を開いたときの本文")
    put(imedic, record)
    check(client, key_of(record))
    history = row_for(client, key_of(record), "?view=done&month=2026-12")

    imedic[key_of(record)]["body"] = "【休み連絡】あとで直された本文"
    response = post(client, "uncheck", key_of(record), history["version"], history["digest"],
                    view="done", month="2026-12")
    assert "changed=1" in response.headers["location"]
    assert row_for(client, key_of(record))["state"] == "updated", "何も保存せず、未処理（本文が更新された）のまま"

    check(client, key_of(record))
    history = row_for(client, key_of(record), "?view=done&month=2026-12")
    del imedic[key_of(record)]
    response = post(client, "uncheck", key_of(record), history["version"], history["digest"],
                    view="done", month="2026-12")
    assert "changed=1" in response.headers["location"]
    assert row_for(client, key_of(record))["state"] == "cancelled", "消された記録の取り消しの知らせは消えない"


def test_notice_counts_pending_and_says_zero(client, imedic, ptids):
    ptid = ptids()
    record = make_record(ptid, no=19)
    put(imedic, record)
    assert notice_count(client) == 1
    check(client, key_of(record))
    assert notice_count(client) == 0


def test_unknown_operator_still_records_the_check(client, imedic, ptids, operator):
    ptid = ptids()
    record = make_record(ptid, no=20)
    put(imedic, record)
    operator["value"] = None
    assert check(client, key_of(record)).status_code == 303
    history = row_for(client, key_of(record), "?view=done&month=2026-12")
    assert history is not None and history["cells"][HANDLED] == "不明"


def test_when_i_medic_cannot_be_read_the_home_still_opens(client, monkeypatch):
    def unreachable(*args, **kwargs):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_daycare_absences", unreachable)
    assert client.get("/home/0").status_code == 200
    assert client.get("/daycare-absence/").status_code == 503
    notice = client.get("/daycare-absence/notice")
    assert notice.status_code == 503
    assert notice_count(client) is None, "読めなかったときは件数を出さない"
    assert client.post("/daycare-absence/check", data={
        "record": "1000|800000001|1151280015|16|1|0", "version": "0", "digest": "", "view": "pending", "month": "",
    }, follow_redirects=False).status_code == 503


def test_candidates_from_imedic_match_direct_count_and_exclude_deleted(ptids):
    """実際の i-MEDIC（imedic_dev）で、取り込みの件数と直接の数え方が一致する。本文の中の語・日付の下限を確かめる。"""
    assert db.config.imedic_db().name == "imedic_dev"
    since = dt.date(2022, 1, 1)
    keyword = "サンプル"
    fetched = importer.fetch_daycare_absences(since=since, keyword=keyword)
    with db.imedic_cursor() as cur:
        cur.execute(
            "SELECT count(*) AS n FROM ktbl_keikakiroku "
            "WHERE syurui_cd IN ('16', '66') AND del_flg = 0 AND kisai_date >= %s AND kisai_comm LIKE %s",
            (since, f"%{keyword}%"),
        )
        expected = cur.fetchone()["n"]
    assert len(fetched) == expected
    assert all(row["syurui_cd"] in ("16", "66") for row in fetched)
    assert len({daycare_absence.key_of(row) for row in fetched}) == len(fetched), "一意キーは重ならない"
