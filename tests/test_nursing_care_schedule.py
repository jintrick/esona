import re
from datetime import datetime, timezone

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import db, importer, nursing_care_schedule
from app.main import app
from tests.html_query import field_values


class SchedulePage:
    def __init__(self, response, *, status=200):
        assert response.status_code == status, response.text
        self.url = response.url
        page = BeautifulSoup(response.text, "html.parser")
        self.links = [link.get("href", "") for link in page.select("a")]
        self.save_url = None
        self.controls = {}
        self.checked = set()
        # 曜日・フロアを選ぶ GET のフォームにも同じ name の欄があるので、保存フォームの中だけを読む
        form = page.select_one('form[method="post"]')
        if form is not None:
            self.save_url = form["action"]
            for hidden in form.select('input[type="hidden"]'):
                self.controls[hidden["name"]] = field_values(form, hidden["name"])
            self.checked = set(field_values(form, "selected"))
        self.resident_ids = {int(box["value"].split(":")[0]) for box in page.select('input[name="selected"]')}
        self.counts = self._counts(page)

    @staticmethod
    def _counts(page):
        """処置 → 合計欄の人数。合計欄と選択欄は、colspan を数えた列番号で対応させる。"""
        procedure_columns = {}
        totals = {}
        for row in page.select("tbody tr, tfoot tr"):
            column = 0
            for cell in row.find_all(["th", "td"], recursive=False):
                for box in cell.select('input[name="selected"]'):
                    procedure_columns[int(box["value"].split(":")[1])] = column
                if cell.name == "td" and row.find_parent("tfoot"):
                    [count] = re.findall(r"\d+", cell.get_text())
                    totals[column] = int(count)
                column += int(cell.get("colspan", 1))
        return {procedure: totals[column] for procedure, column in procedure_columns.items()}

    def save(self, client, *selected, status=303):
        response = client.post(
            self.save_url,
            data={**self.controls, "selected": list(selected)},
            follow_redirects=False,
        )
        assert response.status_code == status, response.text
        if status == 303:
            return SchedulePage(client.get(response.headers["location"]))
        if status == 409:
            return SchedulePage(response, status=status)


@pytest.fixture
def roster(monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"A階": ["A階"], "B階": ["B階"]}')
    people = [
        {"ptid": 901, "name": "見本 一", "ward_name": "A階", "room": "101", "in_residence": True},
        {"ptid": 902, "name": "見本 二", "ward_name": "A階", "room": "102", "in_residence": True},
        {"ptid": 903, "name": "見本 三", "ward_name": "B階", "room": "201", "in_residence": True},
    ]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    monkeypatch.setattr(importer, "current_operator", lambda *_: None)
    yield people
    with db.app_cursor() as cur:
        cur.execute("DELETE FROM nursing_care_assignment WHERE ptid = ANY(%s)", ([901, 902, 903],))
        cur.execute("DELETE FROM nursing_care_schedule_save WHERE weekday IN (1, 2)")
        cur.execute("DELETE FROM nursing_care_schedule_version WHERE ward IN ('A階', 'B階')")


@pytest.fixture
def client():
    return TestClient(app)


def _page(client, weekday=1, floor="A階"):
    return SchedulePage(client.get("/nursing-care-schedule/", params={"weekday": weekday, "floor": floor}))


def _assignment_saved_at(weekday, ptid, procedure):
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT saved_at FROM nursing_care_assignment WHERE weekday = %s AND ptid = %s AND procedure_id = %s",
            (weekday, ptid, procedure),
        )
        row = cur.fetchone()
        return row["saved_at"] if row else None


def _weekday_saved_at(weekday):
    with db.app_cursor() as cur:
        cur.execute("SELECT saved_at FROM nursing_care_schedule_save WHERE weekday = %s", (weekday,))
        row = cur.fetchone()
        return row["saved_at"] if row else None


def _set_previous_save(weekday):
    previous = datetime(2000, 1, 1, tzinfo=timezone.utc)
    with db.app_cursor() as cur:
        cur.execute(
            "UPDATE nursing_care_schedule_save SET saved_at = %s WHERE weekday = %s",
            (previous, weekday),
        )
        assert cur.rowcount == 1
    return previous


def test_dashboard_schedule_saves_and_counts_only_the_selected_weekday_and_floor(client, roster):
    dashboard = SchedulePage(client.get("/home/0"))
    [entry] = [href for href in dashboard.links if href.endswith("/nursing-care-schedule/")]
    monday = SchedulePage(client.get(entry, params={"weekday": 1, "floor": "A階"}))
    tuesday = _page(client, weekday=2).save(client, "902:10")
    assert dict(tuesday.url.params) == {"weekday": "2", "floor": "A階"}
    ward_b = _page(client, floor="B階").save(client, "903:10")
    assert dict(ward_b.url.params) == {"weekday": "1", "floor": "B階"}

    saved = monday.save(client, "901:10", "902:10", "901:1")
    assert saved.checked == {"901:10", "902:10", "901:1"}
    assert saved.counts[10] == 2
    assert saved.counts[1] == 1
    edited = _page(client).save(client, "901:10", "901:1")
    assert edited.checked == {"901:10", "901:1"}
    assert edited.counts[10] == 1
    reopened_tuesday = SchedulePage(client.get(tuesday.url))
    assert reopened_tuesday.resident_ids == {901, 902}
    assert reopened_tuesday.checked == {"902:10"}
    assert reopened_tuesday.counts[10] == 1
    reopened_ward_b = SchedulePage(client.get(ward_b.url))
    assert reopened_ward_b.resident_ids == {903}
    assert reopened_ward_b.checked == {"903:10"}
    assert reopened_ward_b.counts[10] == 1


def test_schedule_preserves_assignments_through_discharge_readmission_and_transfer(client, roster):
    _page(client).save(client, "901:10", "902:10")
    saved_at = _assignment_saved_at(1, 901, 10)
    assert saved_at is not None

    roster[0]["in_residence"] = False
    after_discharge = _page(client)
    assert after_discharge.resident_ids == {902}
    assert after_discharge.counts[10] == 1
    after_discharge.save(client, "902:1")
    assert _assignment_saved_at(1, 901, 10) == saved_at

    roster[0]["in_residence"] = True
    readmitted = _page(client)
    assert readmitted.checked == {"901:10", "902:1"}
    assert readmitted.counts[10] == 1

    roster[0]["ward_name"] = "B階"
    assert _page(client).resident_ids == {902}
    assert _page(client).counts[10] == 0
    moved = _page(client, floor="B階")
    assert moved.checked == {"901:10"}
    assert moved.counts[10] == 1


def test_schedule_save_after_a_transfer_updates_only_current_residents(client, roster):
    before_move = _page(client).save(client, "901:10")
    roster[0]["ward_name"] = "B階"
    saved = before_move.save(client, "901:1", "902:1")
    assert saved.checked == {"902:1"}
    assert _page(client, floor="B階").checked == {"901:10"}


@pytest.mark.parametrize("discharged", [False, True], ids=["transfer", "readmission"])
def test_schedule_save_preserves_assignments_for_residents_added_after_opening(client, roster, discharged):
    _page(client, floor="B階").save(client, "903:10")
    saved_at = _assignment_saved_at(1, 903, 10)
    assert saved_at is not None
    roster[2]["in_residence"] = not discharged
    before_arrival = _page(client)
    assert before_arrival.resident_ids == {901, 902}

    roster[2].update(ward_name="A階", in_residence=True)
    saved = before_arrival.save(client, "902:1")

    assert saved.checked == {"902:1", "903:10"}
    assert saved.counts[1] == 1
    assert saved.counts[10] == 1
    assert _assignment_saved_at(1, 903, 10) == saved_at


def test_later_schedule_save_is_rejected_even_when_the_first_save_keeps_the_selection(client, roster):
    first_screen = _page(client)
    second_screen = _page(client)
    first_screen.save(client)
    rejected = second_screen.save(client, "902:1", status=409)
    assert rejected.checked == {"902:1"}
    assert second_screen.url.raw_path.decode() in rejected.links
    assert _page(client).checked == set()


@pytest.mark.parametrize("invalid_version", [None, "not-a-version"])
def test_invalid_version_cannot_replace_saved_schedule(client, roster, invalid_version):
    saved = _page(client).save(client, "901:10")
    if invalid_version is None:
        del saved.controls["_save_version"]
    else:
        saved.controls["_save_version"] = invalid_version
    assert saved.save(client, "902:1", status=409).checked == {"902:1"}
    assert _page(client).checked == {"901:10"}


def test_weekday_save_time_updates_after_partial_and_complete_removal(client, roster):
    monday = _page(client).save(client, "901:10", "902:10")
    _page(client, weekday=2).save(client, "901:1")
    tuesday_saved_at = _weekday_saved_at(2)
    assert tuesday_saved_at is not None

    previous = _set_previous_save(1)
    partially_cleared = monday.save(client, "902:10")
    assert partially_cleared.checked == {"902:10"}
    assert _weekday_saved_at(1) > previous

    previous = _set_previous_save(1)
    cleared = partially_cleared.save(client)
    assert cleared.checked == set()
    assert cleared.counts[10] == 0
    assert _weekday_saved_at(1) > previous
    assert _weekday_saved_at(2) == tuesday_saved_at
    assert _page(client, weekday=2).checked == {"901:1"}


def test_schedule_rejects_unknown_procedure_without_saving_other_changes(client, roster):
    saved = _page(client).save(client, "901:10")
    previous = _set_previous_save(1)
    saved.save(client, "902:1", "901:999", status=422)
    assert _page(client).checked == {"901:10"}
    assert _weekday_saved_at(1) == previous


def test_floor_of_several_wards_is_one_table_and_one_save_for_both_wards(client, roster, monkeypatch):
    # 病棟ごと（A階・B階）に保存された割り当ては、同じ名前のフロアが無くても、まとめたフロアの表に出る。
    _page(client, floor="A階").save(client, "901:10")
    _page(client, floor="B階").save(client, "903:10")
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"AB館": ["A階", "B階"], "C階": ["C階"]}')

    opened = _page(client, floor="AB館")
    assert opened.resident_ids == {901, 902, 903}
    assert opened.checked == {"901:10", "903:10"}
    assert opened.counts[10] == 2
    assert _page(client, floor="C階").resident_ids == set()

    saved = opened.save(client, "901:10", "902:1", "903:1")
    assert saved.checked == {"901:10", "902:1", "903:1"}
    # 日誌の初期値と同じ数え方（フロアの病棟の在所者）と、画面の合計が一致する。
    assert saved.counts == nursing_care_schedule.count_floor_procedures(1, roster, ("A階", "B階"))


def test_stale_screen_of_a_floor_of_several_wards_is_refused_and_keeps_its_input(client, roster, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"AB館": ["A階", "B階"]}')
    first = _page(client, floor="AB館")
    stale = _page(client, floor="AB館")
    first.save(client)

    rejected = stale.save(client, "902:5", status=409)
    assert rejected.checked == {"902:5"}
    assert _page(client, floor="AB館").checked == set()


def test_saving_a_floor_that_is_not_in_the_setting_is_refused_without_changes(client, roster, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"AB館": ["A階", "B階"]}')
    version = _page(client, floor="AB館").controls["_save_version"][0]
    response = client.post(
        "/nursing-care-schedule/",
        data={"weekday": 1, "floor": "A階", "resident": [901], "selected": ["901:10"], "_save_version": version},
    )
    assert response.status_code == 422
    assert _page(client, floor="AB館").checked == set()
