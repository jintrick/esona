"""facility/launcher/launcher.py。"""
import datetime as dt
import threading
import urllib.error
import urllib.request

import pytest

from facility.launcher import launcher


@pytest.fixture
def layout(tmp_path):
    (tmp_path / "system" / "launcher").mkdir(parents=True)
    (tmp_path / "system" / "batch").mkdir()
    return launcher.Layout(tmp_path / "system" / "launcher")


@pytest.fixture
def server(layout):
    ran = []
    instance = launcher.make_server(layout, "secret", lambda _layout, name: ran.append(name))
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{instance.server_port}", ran
    instance.shutdown()
    instance.server_close()


def _post(url, headers):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, data=b"", method="POST", headers=headers)
    try:
        with opener.open(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


@pytest.mark.parametrize(
    ("path", "headers", "status"),
    [
        ("/run/trial_start", {}, 403),
        ("/run/trial_start", {"X-Token": "wrong"}, 403),
        ("/run/trial_start", {"X-Token": "secret", "Host": "other.example"}, 403),
        ("/run/anything_else", {"X-Token": "secret"}, 404),
        ("/run/../batch/x", {"X-Token": "secret"}, 404),
    ],
)
def test_refused_requests_run_nothing(server, path, headers, status):
    url, ran = server
    assert _post(url + path, headers) == status
    assert ran == []


def test_runs_the_requested_batch(server):
    url, ran = server
    assert _post(url + "/run/trial_start", {"X-Token": "secret"}) == 200
    assert ran == ["trial_start"]


def test_status_reflects_saved_settings(layout):
    assert launcher.status(layout) == {"imedic-trial": "未設定", "imedic-production": "未設定", "backup": "未設定"}
    (layout.settings / ".env").write_text("IMEDIC_DB_HOST='127.0.0.1'\n", encoding="utf-8")
    (layout.settings / ".env.production").write_text("IMEDIC_DB_HOST=db.example.invalid\n", encoding="utf-8")
    assert launcher.status(layout)["imedic-trial"] == "現行"
    assert launcher.status(layout)["imedic-production"] == "移行先（db.example.invalid）"


def test_batches_left_at_the_top_by_an_overwrite_copy_are_moved_away(layout):
    (layout.top / "trial_start.bat").write_text("old", encoding="ascii")
    (layout.top / "esona.bat").write_text("menu", encoding="ascii")
    launcher.move_former_batches(layout, dt.datetime(2026, 1, 2, 3, 4, 5))
    assert sorted(p.name for p in layout.top.iterdir()) == ["esona.bat", "system"]
    assert (layout.settings / "old_layout" / "batches-20260102-030405" / "trial_start.bat").read_text() == "old"
