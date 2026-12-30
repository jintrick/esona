"""腎機能低下時の抗菌薬・抗ウイルス薬の用法用量警告（Issue #392）のテスト。"""
from __future__ import annotations

import datetime as dt
from contextlib import contextmanager

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import db, importer, main, renal_dose


def _rx(
    *,
    ptid: int = 1,
    drug_name: str = "架空薬",
    drug_price_code: str = "6241013F3100",
    start_date: dt.date = dt.date(2026, 8, 19),
    end_date: dt.date | None = dt.date(2026, 8, 25),
    is_eye_drops: bool = False,
    amount_text: str | None = "1",
    amount_unit: str | None = "錠",
    amount_kind: str | None = "daily",
    usage_text: str | None = "1日1回朝食後",
    dose_breakdown: str | None = None,
) -> importer.Prescription:
    return importer.Prescription(
        ptid=ptid,
        drug_name=drug_name,
        category="regular",
        amount_text=amount_text,
        amount_unit=amount_unit,
        amount_kind=amount_kind,
        use_count=None,
        usage_text=usage_text,
        dose_breakdown=dose_breakdown,
        order_date=start_date,
        start_date=start_date,
        end_date=end_date,
        days_supplied=5,
        is_brought_in=False,
        is_eye_drops=is_eye_drops,
        is_oral=True,
        drug_price_code=drug_price_code,
    )


@pytest.mark.parametrize(
    ("text", "expected_value", "expected_text", "expected_quote"),
    [
        ("CCr=50ml/min", 50.0, "50", "CCr=50ml/min"),
        ("ＣＣｒ＝５０ｍｌ／ｍｉｎ", 50.0, "50", "ＣＣｒ＝５０ｍｌ／ｍｉｎ"),
        ("Ccr 45.5", 45.5, "45.5", "Ccr 45.5"),
        ("CCr:30", 30.0, "30", "CCr:30"),
        ("CCre=28", 28.0, "28", "CCre=28"),
        ("クレアチニンクリアランス 42ml/min", 42.0, "42", "クレアチニンクリアランス 42ml/min"),
        ("ｸﾚｱﾁﾆﾝｸﾘｱﾗﾝｽ 42ml/min", 42.0, "42", "ｸﾚｱﾁﾆﾝｸﾘｱﾗﾝｽ 42ml/min"),
        ("CCr(計算値) 35", 35.0, "35", "CCr(計算値) 35"),
        ("CCr50以下だと隔日投与。次回再検", 50.0, "50", "CCr50以下だと隔日投与"),
        ("CCr<30は隔日\n経過観察", 30.0, "30", "CCr<30は隔日"),
        ("CCrが50以下は減量", 50.0, "50", "CCrが50以下は減量"),
        ("CCr30～40程度", 30.0, "30", "CCr30～40程度"),
        ("前回 CCr=55ml/min。今回 CCr=38ml/min", 38.0, "38", "CCr=38ml/min"),
    ],
)
def test_parse_ccr_from_text_reads_value_and_quote(text, expected_value, expected_text, expected_quote):
    parsed = renal_dose.parse_ccr_from_text(text)
    assert parsed is not None
    assert parsed.value == expected_value
    assert parsed.value_text == expected_text
    assert parsed.quote == expected_quote


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Ccrはcre 0.49",
        "CCr、Cr 1.2",
        "歩行時のクリアランスは50cm",
        "CCr確認予定",
    ],
)
def test_parse_ccr_from_text_ignores_non_ccr_entries(text):
    assert renal_dose.parse_ccr_from_text(text) is None


@pytest.mark.parametrize(
    ("code", "ccr_val", "expected_warning", "expected_fragment"),
    [
        # セファクロル (6132005)
        ("6132005M1000", 50, False, None),
        ("6132005M1000", 49, True, "1回1Cap 1日3回"),
        ("6132005M1000", 10, True, "1回1Cap 1日3回"),
        ("6132005M1000", 9, True, "1回1Cap 1日2回"),
        # セフカペン (6132016)
        ("6132016F2000", 50, False, None),
        ("6132016F2000", 49, True, "1回1錠 1日2回"),
        ("6132016F2000", 10, True, "1回1錠 1日2回"),
        ("6132016F2000", 9, True, "1回1錠 1日1回"),
        # クラリスロマイシン (6149003)
        ("6149003F2000", 50, False, None),
        ("6149003F2000", 49, True, "1回1錠 1日1～2回"),
        ("6149003F2000", 9, True, "1回1錠 1日1回"),
        # ミノサイクリン (6152005) - CCr によらず警告しない
        ("6152005F2000", 5, False, None),
        # ユナスピン (6139504)
        ("6139504F3000", 50, False, None),
        ("6139504F3000", 49, True, "1回1V 1日2回"),
        ("6139504F3000", 9, True, "1回1V 1日1回"),
        # セフトリアキソン (6132419)
        ("6132419F2000", 10, False, None),
        ("6132419F2000", 9, True, "1回1～2V 1日1回"),
        # レボフロキサシン (6241013)
        ("6241013F3000", 51, False, None),
        ("6241013F3000", 50, True, "2日目から 1回0.5錠 1日1回"),
        ("6241013F3000", 20, True, "2日目から 1回0.5錠 1日1回"),
        ("6241013F3000", 19, True, "3日目から 1回0.5錠 2日に1回"),
        # バクトラミン (6290100)
        ("6290100F2000", 31, False, None),
        ("6290100F2000", 30, True, "1回1錠 1日2回"),
        ("6290100F2000", 15, True, "1回1錠 1日2回"),
        ("6290100F2000", 14, True, "投与しないことが望ましい"),
        # バラシクロビル (6250019)
        ("6250019F1000", 51, False, None),
        ("6250019F1000", 50, True, "1回2錠 1日3回※1 7日間"),
        ("6250019F1000", 50, True, "1回2錠 1日2回 7日間"),
        ("6250019F1000", 50, True, "単純疱疹 1回1錠 1日2回 5日間"),
        ("6250019F1000", 30, True, "1回2錠 1日2回 7日間"),
        ("6250019F1000", 29, True, "単純疱疹 1回1錠 1日1回 5日間"),
        ("6250019F1000", 10, True, "帯状疱疹 1回2錠 1日1回 7日間"),
        ("6250019F1000", 9, True, "帯状疱疹 1回1錠 1日1回 7日間"),
        # タミフル (6250021)
        ("6250021M1000", 31, False, None),
        ("6250021M1000", 30, True, "治療 1回1Cap 1日1回 5日間"),
        ("6250021M1000", 30, True, "予防 1回1Cap 2日に1回 7～10日間"),
        ("6250021M1000", 10, True, "単回投与"),
        # ラピアクタ (6250405)
        ("6250405A1000", 50, False, None),
        ("6250405A1000", 49, True, "100mg（0.7V；10mL）"),
        ("6250405A1000", 30, True, "200mg（1.3V；20mL）"),
        ("6250405A1000", 29, True, "50mg（0.3V；5mL）"),
        ("6250405A1000", 10, True, "100mg（0.7V；10mL）"),
        ("6250405A1000", 9, True, "記載がありません"),
    ],
)
def test_evaluate_warnings_boundaries(code, ccr_val, expected_warning, expected_fragment):
    today = dt.date(2026, 8, 20)
    ccr = importer.CcrRecord(value=float(ccr_val), value_text=str(ccr_val), recorded_date=today, quote=f"CCr={ccr_val}")
    result = renal_dose.evaluate_warnings(ccr, [_rx(drug_price_code=code, start_date=today, end_date=today)], [], today)
    if not expected_warning:
        assert result is None
    else:
        assert result is not None
        assert len(result.warnings) == 1
        assert expected_fragment in result.warnings[0].dosage_summary


@pytest.mark.parametrize(
    ("code", "expect_note"),
    [
        ("6241013F3000", False),  # レボフロキサシン 500mg錠
        ("6241013F5000", False),  # レボフロキサシン 500mgOD錠
        ("6241013F2000", True),   # レボフロキサシン 250mg錠
        ("6250019F1000", False),  # バラシクロビル 500mg錠
        ("6250019D1000", True),   # バラシクロビル 顆粒
        ("6250405A1000", False),  # ラピアクタ 150mgバイアル
        ("6250405A2000", True),   # ラピアクタ 300mgバッグ
    ],
)
def test_spec_note_for_different_strength_or_form(code, expect_note):
    today = dt.date(2026, 8, 20)
    ccr = importer.CcrRecord(value=25.0, value_text="25", recorded_date=today, quote="CCr=25")
    result = renal_dose.evaluate_warnings(ccr, [_rx(drug_price_code=code, start_date=today, end_date=today)], [], today)
    assert result is not None
    if expect_note:
        assert result.warnings[0].spec_note is not None
    else:
        assert result.warnings[0].spec_note is None


def test_stale_boundary_one_year():
    today = dt.date(2026, 8, 20)
    assert renal_dose.is_ccr_stale(dt.date(2025, 8, 20), today) is True
    assert renal_dose.is_ccr_stale(dt.date(2025, 8, 21), today) is False
    assert renal_dose.is_ccr_stale(dt.date(2024, 2, 29), dt.date(2025, 2, 28)) is True
    assert renal_dose.is_ccr_stale(dt.date(2024, 2, 29), dt.date(2025, 2, 27)) is False


def test_prescription_period_filtering_and_unreadable_target():
    today = dt.date(2026, 8, 20)
    ccr = importer.CcrRecord(value=25.0, value_text="25", recorded_date=today, quote="CCr=25")
    ended = _rx(drug_name="終了薬", drug_price_code="6241013F3000", start_date=today - dt.timedelta(days=5), end_date=today - dt.timedelta(days=1))
    future = _rx(drug_name="未来開始薬", drug_price_code="6241013F3000", start_date=today + dt.timedelta(days=2), end_date=today + dt.timedelta(days=6))
    eye = _rx(drug_name="点眼薬", drug_price_code="6241013F3000", start_date=today, end_date=today, is_eye_drops=True)

    unreadable_target = importer.UnreadablePrescription("読めないレボフロキサシン", "値なし", drug_price_code="6241013F3000")
    unreadable_non_target = importer.UnreadablePrescription("読めない一般薬", "値なし", drug_price_code="1111111F1000")
    unreadable_mino = importer.UnreadablePrescription("読めないミノサイクリン", "値なし", drug_price_code="6152005F2000")

    result = renal_dose.evaluate_warnings(
        ccr,
        [ended, future, eye],
        [unreadable_target, unreadable_non_target, unreadable_mino],
        today,
    )
    assert result is not None
    assert [w.prescription.drug_name for w in result.warnings] == ["未来開始薬"]
    assert [u.prescription.drug_name for u in result.unreadable_targets] == ["読めないレボフロキサシン"]


def test_resident_page_and_notice_endpoints(monkeypatch):
    rows = db.imedic_query("active_residents_roster.sql")
    assert rows
    ptid = int(rows[0]["ptid"])
    today = dt.date.today()

    ccr_state = {
        "record": importer.CcrRecord(value=45.0, value_text="45", recorded_date=today, quote="CCr50以下だと隔日投与"),
    }
    rx_state = {
        "prescriptions": [
            _rx(
                ptid=ptid,
                drug_name="架空レボフロキサシン錠250mg",
                drug_price_code="6241013F2000",
                start_date=today,
                end_date=today + dt.timedelta(days=4),
                amount_text="1",
                amount_unit="錠",
                usage_text="1日1回朝食後",
            ),
            _rx(
                ptid=ptid,
                drug_name="架空バラシクロビル錠500mg",
                drug_price_code="6250019F1000",
                start_date=today,
                end_date=today + dt.timedelta(days=4),
                amount_text="2",
                amount_unit="錠",
                usage_text="1日2回朝夕食後",
            ),
        ],
        "unreadable": [
            importer.UnreadablePrescription("架空セファクロルカプセル", "開始日不明", drug_price_code="6132005M1000"),
        ],
    }

    monkeypatch.setattr(importer, "fetch_latest_ccr", lambda _ptid: ccr_state["record"])
    monkeypatch.setattr(importer, "fetch_prescriptions", lambda _ptid, _since: (rx_state["prescriptions"], rx_state["unreadable"]))

    with TestClient(main.app) as client:
        page_res = client.get(f"/residents/{ptid}")
        assert page_res.status_code == 200
        page_soup = BeautifulSoup(page_res.text, "html.parser")
        notice_area = page_soup.select_one(f"[data-async-notice='/residents/{ptid}/renal-dose-notice']")
        assert notice_area is not None
        assert notice_area.has_attr("data-async-notice-hide-empty")
        # お知らせ領域が「家族・連絡先」の表より前に配置されていること
        ordered_page_blocks = page_soup.select("main [data-async-notice-host], main .data-table")
        assert ordered_page_blocks[0].has_attr("data-async-notice-host")

        # 通常の警告応答
        res = client.get(f"/residents/{ptid}/renal-dose-notice")
        assert res.status_code == 200
        soup = BeautifulSoup(res.text, "html.parser")
        assert soup.select_one("[data-renal-dose-heading]")["data-stale"] == "false"
        ccr_el = soup.select_one("[data-renal-dose-ccr]")
        item_els = soup.select("[data-renal-dose-item]")
        assert len(item_els) == 2
        # 医師の記載が用法・用量より先に表示される
        ordered_blocks = soup.select("[data-renal-dose-ccr], [data-renal-dose-item]")
        assert ordered_blocks[0].has_attr("data-renal-dose-ccr")
        assert "45" in ccr_el.get_text()
        assert "45.0" not in ccr_el.get_text()
        assert today.isoformat() in ccr_el.get_text()
        assert "CCr50以下だと隔日投与" in ccr_el.get_text()
        assert "架空レボフロキサシン錠250mg" in item_els[0].get_text()
        assert "500mg/錠" in item_els[0].get_text()
        assert "1日1回朝食後" in item_els[0].get_text()
        assert "架空バラシクロビル錠500mg" in item_els[1].get_text()
        assert soup.select_one("[data-renal-dose-unreadable]") is not None

        # 用法用量一覧ページへのリンクが開けること
        guide_href = soup.select_one("a[href='/renal-dose-guide/']")["href"]
        guide_res = client.get(guide_href)
        assert guide_res.status_code == 200
        guide_soup = BeautifulSoup(guide_res.text, "html.parser")
        assert guide_soup.select("a[href^='http']") == []
        for name in ("セファクロル", "ミノサイクリン", "レボフロキサシン", "バラシクロビル", "タミフル", "ラピアクタ"):
            assert name in guide_res.text
        assert "※1" in guide_res.text and "※2" in guide_res.text and "※※" in guide_res.text

        # 1年以上経過した場合の見出し切り替え
        stale_date = today.replace(year=today.year - 1) if not (today.month == 2 and today.day == 29) else dt.date(today.year - 1, 2, 28)
        ccr_state["record"] = importer.CcrRecord(value=45.0, value_text="45", recorded_date=stale_date, quote="CCr=45")
        stale_res = client.get(f"/residents/{ptid}/renal-dose-notice")
        assert stale_res.status_code == 200
        stale_soup = BeautifulSoup(stale_res.text, "html.parser")
        assert stale_soup.select_one("[data-renal-dose-heading]")["data-stale"] == "true"
        assert stale_date.isoformat() in stale_soup.select_one("[data-renal-dose-ccr]").get_text()
        assert len(stale_soup.select("[data-renal-dose-item]")) == 2

        # CCr 更新後に新しい値で表示されること
        ccr_state["record"] = importer.CcrRecord(value=18.0, value_text="18", recorded_date=today, quote="CCr=18")
        updated_res = client.get(f"/residents/{ptid}/renal-dose-notice")
        updated_soup = BeautifulSoup(updated_res.text, "html.parser")
        assert "18" in updated_soup.select_one("[data-renal-dose-ccr]").get_text()

        # 該当なし（空文字）
        ccr_state["record"] = None
        assert client.get(f"/residents/{ptid}/renal-dose-notice").text == ""
        ccr_state["record"] = importer.CcrRecord(value=65.0, value_text="65", recorded_date=today, quote="CCr=65")
        assert client.get(f"/residents/{ptid}/renal-dose-notice").text == ""

        # DB エラー時は 503、利用者のページ本体は 200
        def _raise(*_args, **_kwargs):
            raise psycopg2.OperationalError("connection failed")

        monkeypatch.setattr(importer, "fetch_latest_ccr", _raise)
        err_res = client.get(f"/residents/{ptid}/renal-dose-notice")
        assert err_res.status_code == 503
        assert BeautifulSoup(err_res.text, "html.parser").select_one(".notice--danger") is not None
        assert client.get(f"/residents/{ptid}").status_code == 200


def test_fetch_latest_ccr_selects_latest_valid_on_same_day(monkeypatch):
    """実 SQL (patient_ccr_records.sql) を一時テーブルの架空データへ実行し、日付・時刻の降順・取消除外・非CCr除外を検証する。"""
    day = dt.date(2026, 8, 20)
    with db.app_cursor() as cur:
        cur.execute(
            """
            CREATE TEMP TABLE tbl_keika_kiroku (
                sid numeric,
                ptid numeric,
                kikan_cd varchar,
                kdt date,
                kti time without time zone,
                subject varchar,
                torikesi_flg numeric
            ) ON COMMIT DROP
            """
        )
        cur.executemany(
            "INSERT INTO tbl_keika_kiroku (sid, ptid, kikan_cd, kdt, kti, subject, torikesi_flg) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (1, 9001, "01", day - dt.timedelta(days=1), dt.time(15, 0), "CCr=60ml/min", 0),
                (2, 9001, "01", day, dt.time(9, 0), "CCr=50ml/min", 0),
                (3, 9001, "01", day, dt.time(14, 0), "CCr=38ml/min 減量検討", 0),
                (4, 9001, "01", day, dt.time(15, 0), "Ccrはcre 0.49", 0),
                (5, 9001, "01", day + dt.timedelta(days=1), dt.time(10, 0), "CCr=25ml/min", 1),
            ],
        )

        @contextmanager
        def _temp_imedic_cursor():
            yield cur

        monkeypatch.setattr(db, "imedic_cursor", _temp_imedic_cursor)
        actual = importer.fetch_latest_ccr(9001)

    assert actual is not None
    assert actual.recorded_date == day
    assert actual.value == 38.0
    assert actual.value_text == "38"
    assert actual.quote == "CCr=38ml/min 減量検討"


def test_imedic_dev_ccr_and_prescription_price_code():
    """imedic_dev に対して実 SQL で CCr 読み取りと薬価基準コード取得が一致することを検証する。"""
    with db.imedic_cursor() as cur:
        cur.execute(
            """
            SELECT ptid
            FROM tbl_keika_kiroku
            WHERE subject IS NOT NULL
              AND (
                  subject ~* '[cｃ][cｃ][rｒ]'
                  OR subject LIKE '%クレアチニンクリアランス%'
                  OR subject LIKE '%ｸﾚｱﾁﾆﾝｸﾘｱﾗﾝｽ%'
              )
            GROUP BY ptid
            ORDER BY count(*) FILTER (WHERE torikesi_flg <> 0) DESC, count(*) DESC
            LIMIT 50
            """
        )
        candidates = cur.fetchall()
    assert candidates, "imedic_dev に CCr 記載の候補が見つかりません"

    matched_ptid = None
    expected_date = None
    expected_parsed = None
    for row in candidates:
        ptid = int(row["ptid"])
        with db.imedic_cursor() as cur:
            cur.execute(
                """
                SELECT kdt::date AS kdt, subject
                FROM tbl_keika_kiroku
                WHERE ptid = %s AND torikesi_flg = 0 AND subject IS NOT NULL
                ORDER BY kdt DESC, kti DESC, sid DESC
                """,
                (ptid,),
            )
            all_rows = cur.fetchall()
        for r in all_rows:
            parsed = renal_dose.parse_ccr_from_text(r["subject"])
            if parsed is not None:
                matched_ptid = ptid
                expected_date = r["kdt"]
                expected_parsed = parsed
                break
        if matched_ptid is not None:
            break

    assert matched_ptid is not None and expected_parsed is not None
    actual = importer.fetch_latest_ccr(matched_ptid)
    assert actual is not None
    assert actual.recorded_date == expected_date
    assert actual.value == expected_parsed.value
    assert actual.value_text == expected_parsed.value_text
    assert actual.quote == expected_parsed.quote

    # 処方の薬価基準コードが v_yaku_m.yaku_kijun と一致すること
    with db.imedic_cursor() as cur:
        cur.execute(
            """
            SELECT h.ptid, d.odname, NULLIF(btrim(m.yaku_kijun), '') AS yaku_kijun, r.start_datetime::date AS start_date
            FROM tbl_order_head h
            JOIN tbl_order_rp r
              ON r.kikan_cd = h.kikan_cd AND r.ptid = h.ptid AND r.sinsatuymd = h.sinsatuymd
             AND r.sinsatuid = h.sinsatuid AND r.orderid = h.orderid AND r.orderkbn = h.orderkbn
            JOIN tbl_order_data d
              ON d.kikan_cd = r.kikan_cd AND d.ptid = r.ptid AND d.sinsatuymd = r.sinsatuymd
             AND d.sinsatuid = r.sinsatuid AND d.orderid = r.orderid AND d.orderkbn = r.orderkbn
             AND d.bunpou = r.bunpou
            JOIN v_yaku_m m ON m.rece_cd = d.odcode
            WHERE h.orderkbn = 8 AND h.ordered = '1'
              AND r.start_datetime < DATE '4000-01-01'
              AND NULLIF(btrim(m.yaku_kijun), '') IS NOT NULL
            ORDER BY r.start_datetime DESC
            LIMIT 1
            """
        )
        rx_row = cur.fetchone()
    assert rx_row is not None
    prescriptions, _ = importer.fetch_prescriptions(int(rx_row["ptid"]), rx_row["start_date"])
    assert any(
        p.drug_name == rx_row["odname"] and p.drug_price_code == rx_row["yaku_kijun"]
        for p in prescriptions
    )
