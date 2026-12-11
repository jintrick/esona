import re
from collections import defaultdict
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from app import db, importer
from app.main import app


class SchedulePage(HTMLParser):
    def __init__(self, response):
        super().__init__()
        assert response.status_code == 200, response.text
        self.links = []
        self.controls = defaultdict(list)
        self.checked = set()
        self.save_url = None
        self.feed(response.text)
        head = re.search(r"<thead>(.*?)</thead>", response.text, re.S)
        foot = re.search(r"<tfoot>(.*?)</tfoot>", response.text, re.S)
        self.counts = {}
        if head and foot:
            procedures = re.findall(r'<th[^>]*>([^<]+)</th>', head[1])[2:]
            counts = re.findall(r'<td[^>]*>(\d+)人</td>', foot[1])
            self.counts = dict(zip(procedures, map(int, counts), strict=True))

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a":
            self.links.append(attributes.get("href", ""))
        if tag == "form" and attributes.get("method") == "post":
            self.save_url = attributes["action"]
        if tag == "input" and attributes.get("type") == "hidden":
            self.controls[attributes["name"]].append(attributes["value"])
        if tag == "input" and attributes.get("name") == "selected" and "checked" in attributes:
            self.checked.add(attributes["value"])

    def save(self, client, *selected, status=303):
        response = client.post(
            self.save_url,
            data={**self.controls, "selected": list(selected)},
            follow_redirects=False,
        )
        assert response.status_code == status, response.text
        if status == 303:
            return SchedulePage(client.get(response.headers["location"]))


@pytest.fixture
def roster(monkeypatch):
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


@pytest.fixture
def client():
    return TestClient(app)


def _page(client, weekday=1, ward="A階"):
    return SchedulePage(client.get("/nursing-care-schedule/", params={"weekday": weekday, "ward": ward}))


def _saved_at(weekday, ptid, procedure):
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT saved_at FROM nursing_care_assignment WHERE weekday = %s AND ptid = %s AND procedure_id = %s",
            (weekday, ptid, procedure),
        )
        row = cur.fetchone()
        return row["saved_at"] if row else None


def test_dashboard_schedule_saves_and_counts_only_the_selected_weekday_and_floor(client, roster):
    dashboard = SchedulePage(client.get("/"))
    [entry] = [href for href in dashboard.links if href.endswith("/nursing-care-schedule/")]
    monday = SchedulePage(client.get(entry, params={"weekday": 1, "ward": "A階"}))
    _page(client, weekday=2).save(client, "902:10")
    _page(client, ward="B階").save(client, "903:10")

    saved = monday.save(client, "901:10", "902:10", "901:1")
    assert saved.checked == {"901:10", "902:10", "901:1"}
    assert saved.counts["吸引"] == 2
    assert saved.counts["点滴"] == 1
    saved_at = _saved_at(1, 901, 10)
    assert saved_at is not None and saved_at.utcoffset() is not None

    edited = _page(client).save(client, "901:10", "901:1")
    assert edited.checked == {"901:10", "901:1"}
    assert edited.counts["吸引"] == 1
    assert _saved_at(1, 902, 10) is None
    assert _page(client, weekday=2).checked == {"902:10"}
    assert _page(client, ward="B階").checked == {"903:10"}


def test_schedule_preserves_assignments_through_discharge_readmission_and_transfer(client, roster):
    _page(client).save(client, "901:10", "902:10")
    saved_at = _saved_at(1, 901, 10)

    roster[0]["in_residence"] = False
    after_discharge = _page(client)
    assert after_discharge.controls["resident"] == ["902"]
    assert after_discharge.counts["吸引"] == 1
    after_discharge.save(client, "902:1")
    assert _saved_at(1, 901, 10) == saved_at

    roster[0]["in_residence"] = True
    readmitted = _page(client)
    assert readmitted.checked == {"901:10", "902:1"}
    assert readmitted.counts["吸引"] == 1

    roster[0]["ward_name"] = "B階"
    assert _page(client).controls["resident"] == ["902"]
    assert _page(client).counts["吸引"] == 0
    moved = _page(client, ward="B階")
    assert moved.checked == {"901:10"}
    assert moved.counts["吸引"] == 1


def test_schedule_rejects_a_save_from_before_a_transfer(client, roster):
    before_move = _page(client).save(client, "902:10")
    roster[0]["ward_name"] = "B階"
    before_move.save(client, "901:10", status=409)
    assert _page(client).checked == {"902:10"}
    assert _page(client, ward="B階").checked == set()


def test_schedule_rejects_stale_edits_but_accepts_the_same_save_again(client, roster):
    opened = _page(client)
    opened.save(client, "901:10")
    saved_at = _saved_at(1, 901, 10)
    opened.save(client, "901:10")
    assert _saved_at(1, 901, 10) == saved_at
    opened.save(client, "902:1", status=409)
    assert _page(client).checked == {"901:10"}


def test_schedule_rejects_unknown_procedure_without_saving_other_changes(client, roster):
    saved = _page(client).save(client, "901:10")
    saved.save(client, "902:1", "901:999", status=422)
    assert _page(client).checked == {"901:10"}
