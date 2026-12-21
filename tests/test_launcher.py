"""facility/launcher/launcher.py。"""
import datetime as dt
import os
import socket
import threading
import time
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


def test_batches_stay_while_esona_is_running(layout):
    (layout.top / "trial_start.bat").write_text("running", encoding="ascii")
    with socket.socket() as app:
        app.bind(("127.0.0.1", 0))
        app.listen()
        (layout.settings / ".env").write_text(
            f"APP_PORT={app.getsockname()[1]}\nTRIAL_APP_BIND_HOST=127.0.0.1\n", encoding="utf-8",
        )
        launcher.move_former_batches(layout, dt.datetime(2026, 1, 2))
    assert (layout.top / "trial_start.bat").is_file()


def test_installed_bundle_opened_from_another_folder_stops_before_menu(layout, tmp_path, monkeypatch, capsys):
    install = tmp_path / "installed esona"
    (install / "system").mkdir(parents=True)
    (install / "system" / "version.txt").write_text("installed", encoding="utf-8")
    (layout.settings / "facility.env").write_text(f"FACILITY_INSTALL_DIR={install}\n", encoding="utf-8")
    (layout.top / "trial_start.bat").write_text("must stay", encoding="ascii")
    monkeypatch.setattr(launcher, "HERE", layout.top / "system" / "launcher")
    monkeypatch.setattr(launcher, "find_chrome", lambda: pytest.fail("menu startup must not be reached"))

    assert launcher.main() == 1

    expected_path = str(install / "esona.bat")
    assert expected_path in capsys.readouterr().out
    assert expected_path in (layout.top / "esona.log").read_text(encoding="utf-8")
    assert (layout.top / "trial_start.bat").read_text(encoding="ascii") == "must stay"


@pytest.mark.parametrize("installed", [True, False])
def test_install_folder_and_first_run_bundle_reach_menu(layout, tmp_path, monkeypatch, installed):
    install = layout.top if installed else tmp_path / "not-installed-yet"
    install.mkdir(exist_ok=True)
    (layout.settings / "facility.env").write_text(f"FACILITY_INSTALL_DIR={install}\n", encoding="utf-8")
    if installed:
        (install / "system" / "version.txt").write_text("installed", encoding="utf-8")
    monkeypatch.setattr(launcher, "HERE", layout.top / "system" / "launcher")
    monkeypatch.setattr(launcher, "find_chrome", lambda: tmp_path / "chrome.exe")
    monkeypatch.setattr(launcher, "move_former_batches", lambda *_: None)
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *_args, **_kwargs: None)

    class Server:
        server_port = 1234

        def serve_forever(self):
            raise KeyboardInterrupt

    monkeypatch.setattr(launcher, "make_server", lambda *_: Server())

    assert launcher.main() == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows batch execution only")
@pytest.mark.parametrize("folder", ["a&b", "esona(2)", "a & b"])
def test_batch_starts_from_a_folder_name_cmd_would_interpret(tmp_path, monkeypatch, folder):
    top = tmp_path / folder
    (top / "system" / "launcher").mkdir(parents=True)
    (top / "system" / "batch").mkdir()
    (top / "system" / "batch" / "trial_start.bat").write_bytes(
        b'@echo off\r\ntype nul > "%~dp0started"\r\nexit\r\n'
    )
    real = launcher.subprocess.Popen
    started = []

    def spawn(*args, **kwargs):
        started.append(real(*args, **{**kwargs, "creationflags": launcher.subprocess.CREATE_NO_WINDOW}))

    monkeypatch.setattr(launcher.subprocess, "Popen", spawn)
    launcher.open_terminal(launcher.Layout(top / "system" / "launcher"), "trial_start")
    started[0].wait(timeout=20)
    assert (top / "system" / "batch" / "started").is_file()
