"""Tests for facility/update.py and facility/esona を更新する.bat."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

from facility import trial_setup, update


def _make_bundle(
    root: Path,
    *,
    git_rev: str,
    built_at: str,
    install_dir: Path | None = None,
    app_files: dict[str, str] | None = None,
    sql_files: dict[str, str] | None = None,
    requirements: str = "fastapi==0.1.0\n",
    wheels: dict[str, bytes] | None = None,
) -> Path:
    system = root / "system"
    (system / "app").mkdir(parents=True, exist_ok=True)
    (system / "sql").mkdir(parents=True, exist_ok=True)
    (system / "batch").mkdir(parents=True, exist_ok=True)
    (system / "launcher").mkdir(parents=True, exist_ok=True)
    (system / "wheels").mkdir(parents=True, exist_ok=True)

    (root / "esona.bat").write_text("@echo off\r\n", encoding="ascii")
    (root / "README.md").write_text(f"# esona {git_rev}\n", encoding="utf-8")
    (root / "esona を更新する.bat").write_text("@echo off\r\n", encoding="ascii")

    (system / "app" / "__init__.py").write_text("", encoding="utf-8")
    for rel, content in (app_files or {}).items():
        target = system / "app" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    for rel, content in (sql_files or {}).items():
        target = system / "sql" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    for name in (
        "trial_setup.py",
        "imedic_check.py",
        "imedic_switch.py",
        "rename_app_db.py",
        "backup_setup.py",
        "restore.py",
        "update.py",
    ):
        (system / name).write_text(f"# {name} {git_rev}\n", encoding="utf-8")

    (system / "requirements.txt").write_text(requirements, encoding="utf-8")
    (system / ".env.example").write_text("APP_PORT=8001\n", encoding="utf-8")
    install_line = f"FACILITY_INSTALL_DIR={install_dir}\n" if install_dir is not None else ""
    (system / "facility.env").write_text(
        "FACILITY_NAME=架空施設\n" + install_line,
        encoding="utf-8",
    )
    (system / "version.txt").write_text(
        f"git:{git_rev}\nbuilt_at:{built_at}\n",
        encoding="utf-8",
    )
    for w_name, w_bytes in (wheels or {"pkg-1.0.whl": b"wheel-bytes"}).items():
        (system / "wheels" / w_name).write_bytes(w_bytes)
    return root


def test_update_replaces_program_removes_obsolete_preserves_settings_and_archives_unknown(tmp_path):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"keep.py": "old", "obsolete.py": "remove-me"},
        sql_files={"obsolete.sql": "SELECT 1;"},
    )
    target_system = target_top / "system"
    (target_system / "lib").mkdir()
    (target_system / "lib" / "existing_pkg.txt").write_text("keep-lib", encoding="utf-8")
    (target_system / ".env").write_text("IMEDIC_DB_HOST=127.0.0.1\n", encoding="utf-8")
    (target_system / ".env.production").write_text("IMEDIC_DB_HOST=prod.local\n", encoding="utf-8")
    (target_system / ".env.bak").write_text("OLD_BAK=1\n", encoding="utf-8")
    (target_system / "backup.json").write_text('{"destination": "D:/backup"}\n', encoding="utf-8")
    (target_top / "esona.log").write_text("previous log line\n", encoding="utf-8")
    (target_system / "extra.txt").write_text("unexpected file", encoding="utf-8")

    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        app_files={"keep.py": "new", "added.py": "added"},
        sql_files={"new.sql": "SELECT 2;"},
    )

    code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )

    assert code == 0
    assert (target_system / "app" / "keep.py").read_text(encoding="utf-8") == "new"
    assert (target_system / "app" / "added.py").read_text(encoding="utf-8") == "added"
    assert not (target_system / "app" / "obsolete.py").exists()
    assert not (target_system / "sql" / "obsolete.sql").exists()
    assert (target_system / "sql" / "new.sql").is_file()
    assert "git:new2222" in (target_system / "version.txt").read_text(encoding="utf-8")

    assert (target_system / ".env").read_text(encoding="utf-8") == "IMEDIC_DB_HOST=127.0.0.1\n"
    assert (target_system / ".env.production").read_text(encoding="utf-8") == "IMEDIC_DB_HOST=prod.local\n"
    assert (target_system / ".env.bak").read_text(encoding="utf-8") == "OLD_BAK=1\n"
    assert (target_system / "backup.json").read_text(encoding="utf-8") == '{"destination": "D:/backup"}\n'
    assert (target_system / "lib" / "existing_pkg.txt").read_text(encoding="utf-8") == "keep-lib"

    assert not (target_system / "extra.txt").exists()
    archived = list((target_system / "old_layout").glob("update-*/system/extra.txt"))
    assert len(archived) == 1
    assert archived[0].read_text(encoding="utf-8") == "unexpected file"

    log_text = (target_top / "esona.log").read_text(encoding="utf-8")
    assert "previous log line" in log_text
    assert "old1111" in log_text
    assert "new2222" in log_text
    assert "成功" in log_text


def test_update_stops_when_esona_is_running_or_target_invalid(tmp_path):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"marker.py": "before"},
    )
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        app_files={"marker.py": "after"},
    )

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        (target_top / "system" / ".env").write_text(
            f"APP_PORT={port}\nTRIAL_APP_BIND_HOST=127.0.0.1\n",
            encoding="utf-8",
        )
        running_code = update.run_update(
            source_top=source_top,
            source_system=source_top / "system",
            assume_yes=True,
        )
    assert running_code != 0
    assert (target_top / "system" / "app" / "marker.py").read_text(encoding="utf-8") == "before"

    same_dir_code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        target_override=source_top,
        assume_yes=True,
    )
    assert same_dir_code != 0

    empty_dir = tmp_path / "not_esona"
    empty_dir.mkdir()
    not_bundle_code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        target_override=empty_dir,
        assume_yes=True,
    )
    assert not_bundle_code != 0


def test_update_rolls_back_and_logs_error_when_swap_fails(tmp_path, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"marker.py": "old-program"},
    )
    (target_top / "system" / "lib").mkdir()
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        app_files={"marker.py": "new-program"},
    )

    real_move = shutil.move

    def failing_move(src: str, dst: str, *args, **kwargs):
        if Path(dst) == target_top / "system" / "version.txt" and update.STAGING_DIR_NAME in Path(src).parts:
            raise OSError("simulated swap failure")
        return real_move(src, dst, *args, **kwargs)

    monkeypatch.setattr(update.shutil, "move", failing_move)

    code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )

    assert code != 0
    assert (target_top / "system" / "app" / "marker.py").read_text(encoding="utf-8") == "old-program"
    assert "git:old1111" in (target_top / "system" / "version.txt").read_text(encoding="utf-8")

    log_text = (target_top / "esona.log").read_text(encoding="utf-8")
    assert "OSError" in log_text
    assert "simulated swap failure" in log_text
    assert "update.py" in log_text
    assert "_swap_with_rollback" in log_text
    assert "スタックトレース" in log_text


def test_update_rebuilds_lib_when_requirements_change_and_keeps_old_on_failure(tmp_path, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        requirements="fastapi==0.1.0\n",
    )
    (target_top / "system" / "lib").mkdir()
    (target_top / "system" / "lib" / "old_pkg.txt").write_text("v1", encoding="utf-8")

    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        requirements="fastapi==0.2.0\nhttpx==1.0.0\n",
    )

    def fail_prepare(*, lib_dir: Path, wheels_dir: Path, requirements_file: Path, force: bool = False):
        raise trial_setup.SetupError("pip failed")

    monkeypatch.setattr(trial_setup, "prepare_python_packages", fail_prepare)
    failed_code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )
    assert failed_code != 0
    assert (target_top / "system" / "lib" / "old_pkg.txt").read_text(encoding="utf-8") == "v1"
    assert "git:old1111" in (target_top / "system" / "version.txt").read_text(encoding="utf-8")

    def succeed_prepare(*, lib_dir: Path, wheels_dir: Path, requirements_file: Path, force: bool = False):
        assert force is True
        assert wheels_dir.is_dir()
        assert requirements_file.is_file()
        lib_dir.mkdir(parents=True, exist_ok=True)
        (lib_dir / "new_pkg.txt").write_text("v2", encoding="utf-8")

    monkeypatch.setattr(trial_setup, "prepare_python_packages", succeed_prepare)
    ok_code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )
    assert ok_code == 0
    assert (target_top / "system" / "lib" / "new_pkg.txt").read_text(encoding="utf-8") == "v2"
    assert not (target_top / "system" / "lib" / "old_pkg.txt").exists()


def test_update_warns_when_source_version_is_older_than_target(tmp_path, capsys, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="newer99",
        built_at="2026-12-20 10:00:00",
    )
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="older11",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
    )

    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=False,
    )
    output = capsys.readouterr().out
    assert code == 0
    assert "古い" in output
    assert "newer99" in output
    assert "older11" in output
    assert "git:newer99" in (target_top / "system" / "version.txt").read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "nt", reason="Windows batch execution only")
def test_update_batch_logs_missing_python_when_py_unavailable(tmp_path):
    from tests.test_build_bundle import _write_valid_settings
    from scripts import build_bundle

    wheels = tmp_path / "wheels_src"
    wheels.mkdir()
    output = tmp_path / "bundle_out"
    build_bundle.build_bundle(
        output,
        wheels_dir=wheels,
        settings_file=_write_valid_settings(tmp_path / "facility.env"),
    )

    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    (fake_bin / "py.cmd").write_bytes(b"@echo off\r\nexit /b 1\r\n")

    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    result = subprocess.run(
        ["cmd.exe", "/c", str(output / "esona を更新する.bat")],
        cwd=output,
        input="\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=10,
        check=False,
    )

    assert result.returncode == 1
    log_text = (output / "esona.log").read_text(encoding="utf-8")
    assert "PythonNotFound" in log_text


def test_update_stops_and_preserves_existing_work_dirs(tmp_path):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"marker.py": "before"},
    )
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        app_files={"marker.py": "after"},
    )

    for dir_name in (update.STAGING_DIR_NAME, update.BACKUP_DIR_NAME):
        work_dir = target_top / dir_name
        work_dir.mkdir()
        (work_dir / "keep.txt").write_text("do-not-delete", encoding="utf-8")

        code = update.run_update(
            source_top=source_top,
            source_system=source_top / "system",
            assume_yes=True,
        )
        assert code != 0
        assert (work_dir / "keep.txt").read_text(encoding="utf-8") == "do-not-delete"
        assert (target_top / "system" / "app" / "marker.py").read_text(encoding="utf-8") == "before"
        shutil.rmtree(work_dir)


def test_update_rolls_back_when_archiving_unknown_fails(tmp_path, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"marker.py": "old-program"},
    )
    (target_top / "system" / "lib").mkdir()
    (target_top / "top_extra.txt").write_text("top-unknown", encoding="utf-8")
    (target_top / "system" / "sys_extra.txt").write_text("sys-unknown", encoding="utf-8")

    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        app_files={"marker.py": "new-program"},
    )

    real_move = shutil.move

    def failing_archive_move(src: str, dst: str, *args, **kwargs):
        if Path(src) == target_top / "system" / "sys_extra.txt":
            raise OSError("simulated archive failure")
        return real_move(src, dst, *args, **kwargs)

    monkeypatch.setattr(update.shutil, "move", failing_archive_move)

    code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )

    assert code != 0
    assert (target_top / "system" / "app" / "marker.py").read_text(encoding="utf-8") == "old-program"
    assert "git:old1111" in (target_top / "system" / "version.txt").read_text(encoding="utf-8")
    assert (target_top / "top_extra.txt").read_text(encoding="utf-8") == "top-unknown"
    assert (target_top / "system" / "sys_extra.txt").read_text(encoding="utf-8") == "sys-unknown"
    assert not list((target_top / "system").glob("old_layout/update-*"))


def test_update_rolls_back_on_keyboard_interrupt(tmp_path, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"marker.py": "old-program"},
    )
    (target_top / "system" / "lib").mkdir()
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        app_files={"marker.py": "new-program"},
    )

    real_move = shutil.move

    def interrupt_move(src: str, dst: str, *args, **kwargs):
        if Path(dst) == target_top / "system" / "version.txt" and update.STAGING_DIR_NAME in Path(src).parts:
            raise KeyboardInterrupt()
        return real_move(src, dst, *args, **kwargs)

    monkeypatch.setattr(update.shutil, "move", interrupt_move)

    code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )

    assert code != 0
    assert (target_top / "system" / "app" / "marker.py").read_text(encoding="utf-8") == "old-program"
    assert "git:old1111" in (target_top / "system" / "version.txt").read_text(encoding="utf-8")
    assert "KeyboardInterrupt" in (target_top / "esona.log").read_text(encoding="utf-8")


def test_load_dotenv_values_falls_back_to_wheel_when_dotenv_missing(tmp_path, monkeypatch):
    import builtins
    import sys
    import zipfile

    wheels_dir = tmp_path / "wheels"
    wheels_dir.mkdir()
    wheel_path = wheels_dir / "python_dotenv-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel_path, "w") as zf:
        zf.writestr(
            "dotenv/__init__.py",
            "def dotenv_values(path, encoding='utf-8-sig', interpolate=False):\n"
            "    return {'FACILITY_INSTALL_DIR': 'D:/from_wheel'}\n",
        )

    env_path = tmp_path / "facility.env"
    env_path.write_text("FACILITY_INSTALL_DIR=D:/from_wheel\n", encoding="utf-8")

    saved_dotenv = {k: v for k, v in sys.modules.items() if k == "dotenv" or k.startswith("dotenv.")}
    for k in saved_dotenv:
        monkeypatch.delitem(sys.modules, k, raising=False)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if "site-packages" not in p])

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "dotenv" and str(wheel_path) not in sys.path:
            raise ImportError("No module named 'dotenv'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    try:
        values = update._load_dotenv_values(env_path, wheels_dir)
        assert values == {"FACILITY_INSTALL_DIR": "D:/from_wheel"}
    finally:
        for k in list(sys.modules):
            if k == "dotenv" or k.startswith("dotenv."):
                sys.modules.pop(k, None)
        sys.modules.update(saved_dotenv)
