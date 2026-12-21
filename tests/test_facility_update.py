"""Tests for facility/update.py and facility/update.bat."""
from __future__ import annotations

import builtins
import os
import socket
import subprocess
import sys
import zipfile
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
    installed: bool = False,
    legacy_update_bat: bool = False,
) -> Path:
    system = root / "system"
    (system / "app").mkdir(parents=True, exist_ok=True)
    (system / "sql").mkdir(parents=True, exist_ok=True)
    (system / "batch").mkdir(parents=True, exist_ok=True)
    (system / "launcher").mkdir(parents=True, exist_ok=True)
    (system / "wheels").mkdir(parents=True, exist_ok=True)

    (root / "README.md").write_text(f"# esona {git_rev}\n", encoding="utf-8")
    if installed:
        (root / "esona.bat").write_text(f"@echo off\r\nrem {git_rev}\r\n", encoding="ascii")
        if legacy_update_bat:
            (root / "update.bat").write_text("@echo off\r\nrem legacy\r\n", encoding="ascii")
    else:
        (root / "install.bat").write_text("@echo off\r\n", encoding="ascii")
        (root / "update.bat").write_text("@echo off\r\n", encoding="ascii")
        (system / "esona.bat").write_text(f"@echo off\r\nrem {git_rev}\r\n", encoding="ascii")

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


def _stub_prepare_python_packages(marker_text: str = "built"):
    def _prepare(*, lib_dir: Path, wheels_dir: Path, requirements_file: Path, force: bool = False):
        assert force is True
        assert wheels_dir.is_dir()
        assert requirements_file.is_file()
        lib_dir.mkdir(parents=True, exist_ok=True)
        (lib_dir / "pkg_marker.txt").write_text(marker_text, encoding="utf-8")

    return _prepare


def _stub_prepare_access_runtime(marker_text: str = "access32-built"):
    def _prepare(runtime_root: Path | None = None, wheels_dir: Path | None = None):
        assert runtime_root is not None
        assert wheels_dir is not None and wheels_dir.is_dir()
        runtime_root.mkdir(parents=True, exist_ok=True)
        (runtime_root / "access_marker.txt").write_text(marker_text, encoding="utf-8")

    return _prepare


def test_update_replaces_program_removes_obsolete_preserves_settings_and_archives_unknown(tmp_path, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"keep.py": "old", "obsolete.py": "remove-me"},
        sql_files={"obsolete.sql": "SELECT 1;"},
        installed=True,
        legacy_update_bat=True,
    )
    target_system = target_top / "system"
    (target_system / "lib").mkdir()
    (target_system / "lib" / "old_pkg.txt").write_text("old-lib", encoding="utf-8")
    (target_system / ".env").write_text("IMEDIC_DB_HOST=127.0.0.1\n", encoding="utf-8")
    (target_system / ".env.production").write_text("IMEDIC_DB_HOST=prod.local\n", encoding="utf-8")
    (target_system / ".env.bak").write_text("OLD_BAK=1\n", encoding="utf-8")
    (target_system / "other.bak").write_text("not-settings-bak\n", encoding="utf-8")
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
    monkeypatch.setattr(trial_setup, "prepare_python_packages", _stub_prepare_python_packages("new-lib"))
    monkeypatch.setattr(trial_setup, "prepare_access_runtime", _stub_prepare_access_runtime("new-access32"))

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
    assert (target_top / "esona.bat").is_file()
    assert "rem new2222" in (target_top / "esona.bat").read_text(encoding="ascii")
    assert not (target_top / "update.bat").exists()
    assert not (target_top / "install.bat").exists()
    assert list((target_system / "old_layout").glob("update-*/update.bat"))
    assert (target_system / "lib" / "pkg_marker.txt").read_text(encoding="utf-8") == "new-lib"
    assert (target_system / "runtime" / "access32" / "access_marker.txt").read_text(encoding="utf-8") == "new-access32"

    assert (target_system / ".env").read_text(encoding="utf-8") == "IMEDIC_DB_HOST=127.0.0.1\n"
    assert (target_system / ".env.production").read_text(encoding="utf-8") == "IMEDIC_DB_HOST=prod.local\n"
    assert (target_system / ".env.bak").read_text(encoding="utf-8") == "OLD_BAK=1\n"
    assert not (target_system / "other.bak").exists()
    assert list((target_system / "old_layout").glob("update-*/system/other.bak"))
    assert (target_system / "backup.json").read_text(encoding="utf-8") == '{"destination": "D:/backup"}\n'

    assert not (target_system / "extra.txt").exists()
    archived = list((target_system / "old_layout").glob("update-*/system/extra.txt"))
    assert len(archived) == 1
    assert archived[0].read_text(encoding="utf-8") == "unexpected file"

    log_text = (target_top / "esona.log").read_text(encoding="utf-8")
    assert "previous log line" in log_text
    assert "old1111" in log_text
    assert "new2222" in log_text


def test_update_stops_when_esona_is_running_target_invalid_or_source_incomplete(tmp_path):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"marker.py": "before"},
        installed=True,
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

    incomplete_source = _make_bundle(
        tmp_path / "incomplete_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        app_files={"marker.py": "after"},
    )
    (incomplete_source / "system" / "requirements.txt").unlink()
    incomplete_code = update.run_update(
        source_top=incomplete_source,
        source_system=incomplete_source / "system",
        assume_yes=True,
    )
    assert incomplete_code != 0
    assert (target_top / "system" / "app" / "marker.py").read_text(encoding="utf-8") == "before"


def test_update_stops_when_esona_starts_during_staging(tmp_path, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"marker.py": "before"},
        installed=True,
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

        def start_during_prepare(*, lib_dir: Path, wheels_dir: Path, requirements_file: Path, force: bool = False):
            _stub_prepare_python_packages("staged")(
                lib_dir=lib_dir, wheels_dir=wheels_dir, requirements_file=requirements_file, force=force,
            )
            (target_top / "system" / ".env").write_text(
                f"APP_PORT={port}\nTRIAL_APP_BIND_HOST=127.0.0.1\n",
                encoding="utf-8",
            )

        monkeypatch.setattr(trial_setup, "prepare_python_packages", start_during_prepare)
        monkeypatch.setattr(trial_setup, "prepare_access_runtime", _stub_prepare_access_runtime())
        code = update.run_update(
            source_top=source_top,
            source_system=source_top / "system",
            assume_yes=True,
        )

    assert code != 0
    assert (target_top / "system" / "app" / "marker.py").read_text(encoding="utf-8") == "before"
    assert not (target_top / update.STAGING_DIR_NAME).exists()


def test_update_retries_after_failure_and_logs_error_details(tmp_path, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"marker.py": "old-program"},
        installed=True,
    )
    (target_top / "system" / ".env").write_text("IMEDIC_DB_HOST=127.0.0.1\n", encoding="utf-8")
    (target_top / "system" / "backup.json").write_text('{"destination": "D:/backup"}\n', encoding="utf-8")
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        app_files={"marker.py": "new-program"},
    )
    monkeypatch.setattr(trial_setup, "prepare_python_packages", _stub_prepare_python_packages("new-lib"))
    monkeypatch.setattr(trial_setup, "prepare_access_runtime", _stub_prepare_access_runtime())

    real_replace = os.replace
    should_fail = True

    def flaky_replace(src, dst, *args, **kwargs):
        if should_fail and update.STAGING_DIR_NAME in Path(src).parts and Path(dst) == target_top / "system" / "version.txt":
            raise OSError("simulated swap failure")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(update.os, "replace", flaky_replace)

    first_code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )
    assert first_code != 0
    assert (target_top / "system" / ".env").read_text(encoding="utf-8") == "IMEDIC_DB_HOST=127.0.0.1\n"
    assert (target_top / "system" / "backup.json").read_text(encoding="utf-8") == '{"destination": "D:/backup"}\n'

    log_text = (target_top / "esona.log").read_text(encoding="utf-8")
    assert "OSError" in log_text
    assert "simulated swap failure" in log_text
    assert "update.py" in log_text

    # 失敗時に残った作業フォルダがあっても、そのまま再実行で完了できる。
    should_fail = False
    retry_code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )
    assert retry_code == 0
    assert (target_top / "system" / "app" / "marker.py").read_text(encoding="utf-8") == "new-program"
    assert "git:new2222" in (target_top / "system" / "version.txt").read_text(encoding="utf-8")
    assert (target_top / "system" / ".env").read_text(encoding="utf-8") == "IMEDIC_DB_HOST=127.0.0.1\n"
    assert (target_top / "system" / "backup.json").read_text(encoding="utf-8") == '{"destination": "D:/backup"}\n'


def test_update_rebuilds_lib_on_every_update_and_keeps_old_on_failure(tmp_path, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        requirements="fastapi==0.1.0\n",
        installed=True,
    )
    (target_top / "system" / "lib").mkdir()
    (target_top / "system" / "lib" / "old_pkg.txt").write_text("v1", encoding="utf-8")

    # requirements.txt が同じでも毎回 lib を作り直す。
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-10 10:00:00",
        install_dir=target_top,
        requirements="fastapi==0.1.0\n",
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

    monkeypatch.setattr(trial_setup, "prepare_python_packages", _stub_prepare_python_packages("v2"))
    monkeypatch.setattr(trial_setup, "prepare_access_runtime", _stub_prepare_access_runtime())
    ok_code = update.run_update(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )
    assert ok_code == 0
    assert (target_top / "system" / "lib" / "pkg_marker.txt").read_text(encoding="utf-8") == "v2"
    assert not (target_top / "system" / "lib" / "old_pkg.txt").exists()


def test_update_warns_when_source_version_is_older_than_target(tmp_path, capsys, monkeypatch):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="newer99",
        built_at="2026-12-20 10:00:00",
        installed=True,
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


def test_load_dotenv_values_falls_back_to_wheel_when_dotenv_missing(tmp_path, monkeypatch):
    wheels_dir = tmp_path / "wheels"
    wheels_dir.mkdir()
    wheel_path = wheels_dir / "python_dotenv-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel_path, "w") as zf:
        zf.writestr(
            "dotenv/__init__.py",
            "from pathlib import Path\n"
            "def dotenv_values(path, encoding='utf-8-sig', interpolate=False):\n"
            "    result = {}\n"
            "    for line in Path(path).read_text(encoding=encoding).splitlines():\n"
            "        if '=' in line and not line.lstrip().startswith('#'):\n"
            "            k, v = line.split('=', 1)\n"
            "            result[k.strip()] = v.strip()\n"
            "    return result\n",
        )

    env_path = tmp_path / "facility.env"
    env_path.write_text("FACILITY_INSTALL_DIR=E:/custom/esona_dir\n", encoding="utf-8")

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
        assert values == {"FACILITY_INSTALL_DIR": "E:/custom/esona_dir"}
    finally:
        for k in list(sys.modules):
            if k == "dotenv" or k.startswith("dotenv."):
                sys.modules.pop(k, None)
        sys.modules.update(saved_dotenv)


@pytest.mark.skipif(os.name != "nt", reason="Windows batch execution only")
def test_update_batch_logs_missing_python_when_py_unavailable(tmp_path):
    from scripts import build_bundle
    from tests.test_build_bundle import VALID_FACILITY_SETTINGS, _write_valid_settings

    wheels = tmp_path / "wheels_src"
    wheels.mkdir()
    target_dir = tmp_path / "facility_esona"
    target_dir.mkdir()
    settings_text = VALID_FACILITY_SETTINGS.replace(
        "FACILITY_INSTALL_DIR=C:\\esona",
        f"FACILITY_INSTALL_DIR={target_dir}",
    )
    output = tmp_path / "bundle_out"
    build_bundle.build_bundle(
        output,
        wheels_dir=wheels,
        settings_file=_write_valid_settings(tmp_path / "facility.env", settings_text),
    )

    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    (fake_bin / "py.cmd").write_bytes(b"@echo off\r\nexit /b 1\r\n")

    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    result = subprocess.run(
        ["cmd.exe", "/c", str(output / "update.bat")],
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
    assert not (output / "esona.log").exists()
    target_log = target_dir / "esona.log"
    assert target_log.is_file()
    assert "PythonNotFound" in target_log.read_text(encoding="utf-8")
    assert str(target_log) in result.stdout


def test_install_creates_installation_and_logs_result(tmp_path, monkeypatch):
    target_top = tmp_path / "facility_esona"
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="inst123",
        built_at="2026-12-20 10:00:00",
        install_dir=target_top,
        app_files={"marker.py": "installed-app"},
        sql_files={"sample.sql": "SELECT 1;"},
    )
    (source_top / "system" / "batch" / "trial_start.bat").write_text("@echo off\r\n", encoding="ascii")
    (source_top / "system" / "launcher" / "launcher.py").write_text("# launcher\n", encoding="utf-8")

    monkeypatch.setattr(trial_setup, "prepare_python_packages", _stub_prepare_python_packages("inst-lib"))
    monkeypatch.setattr(trial_setup, "prepare_access_runtime", _stub_prepare_access_runtime("inst-access32"))

    code = update.run_install(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )

    assert code == 0
    assert (target_top / "esona.bat").is_file()
    assert "rem inst123" in (target_top / "esona.bat").read_text(encoding="ascii")
    assert (target_top / "README.md").is_file()
    assert not (target_top / "install.bat").exists()
    assert not (target_top / "update.bat").exists()
    assert not (target_top / update.INSTALL_MARKER_NAME).exists()

    target_system = target_top / "system"
    assert (target_system / "app" / "marker.py").read_text(encoding="utf-8") == "installed-app"
    assert (target_system / "sql" / "sample.sql").read_text(encoding="utf-8") == "SELECT 1;"
    assert (target_system / "batch" / "trial_start.bat").is_file()
    assert (target_system / "launcher" / "launcher.py").is_file()
    assert (target_system / "lib" / "pkg_marker.txt").read_text(encoding="utf-8") == "inst-lib"
    assert (target_system / "runtime" / "access32" / "access_marker.txt").read_text(encoding="utf-8") == "inst-access32"
    assert "git:inst123" in (target_system / "version.txt").read_text(encoding="utf-8")

    log_text = (target_top / "esona.log").read_text(encoding="utf-8")
    assert "inst123" in log_text
    assert str(target_top) in log_text


def test_install_stops_without_modifying_when_already_installed(tmp_path, capsys):
    target_top = _make_bundle(
        tmp_path / "facility_esona",
        git_rev="old1111",
        built_at="2026-12-01 10:00:00",
        app_files={"keep.py": "existing"},
        installed=True,
    )
    (target_top / "system" / ".env").write_text("KEEP=1\n", encoding="utf-8")
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-20 10:00:00",
        install_dir=target_top,
        app_files={"keep.py": "overwritten"},
    )

    code = update.run_install(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )
    stdout = capsys.readouterr().out

    assert code != 0
    assert "update.bat" in stdout
    assert (target_top / "system" / "app" / "keep.py").read_text(encoding="utf-8") == "existing"
    assert (target_top / "system" / ".env").read_text(encoding="utf-8") == "KEEP=1\n"
    assert "git:old1111" in (target_top / "system" / "version.txt").read_text(encoding="utf-8")
    log_text = (target_top / "esona.log").read_text(encoding="utf-8")
    assert "update.bat" in log_text


def test_install_stops_without_modifying_when_target_is_file_or_non_empty_dir(tmp_path):
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="new2222",
        built_at="2026-12-20 10:00:00",
    )

    file_target = tmp_path / "existing_file"
    file_target.write_text("do-not-touch", encoding="utf-8")
    file_code = update.run_install(
        source_top=source_top,
        source_system=source_top / "system",
        target_override=file_target,
        assume_yes=True,
    )
    assert file_code != 0
    assert file_target.is_file()
    assert file_target.read_text(encoding="utf-8") == "do-not-touch"

    non_empty_dir = tmp_path / "non_empty"
    non_empty_dir.mkdir()
    (non_empty_dir / "other.txt").write_text("keep-me", encoding="utf-8")
    dir_code = update.run_install(
        source_top=source_top,
        source_system=source_top / "system",
        target_override=non_empty_dir,
        assume_yes=True,
    )
    assert dir_code != 0
    assert (non_empty_dir / "other.txt").read_text(encoding="utf-8") == "keep-me"
    assert not (non_empty_dir / "esona.log").exists()
    assert not (non_empty_dir / "esona.bat").exists()

    # 印ファイルが無い限り、esona.log や .esona-update-staging だけが入ったフォルダも拒否する。
    for leftover_name in ("esona.log", update.STAGING_DIR_NAME):
        leftover_dir = tmp_path / f"leftover_{leftover_name}"
        leftover_dir.mkdir()
        target_item = leftover_dir / leftover_name
        if leftover_name == update.STAGING_DIR_NAME:
            target_item.mkdir()
        else:
            target_item.write_text("existing-log\n", encoding="utf-8")
        leftover_code = update.run_install(
            source_top=source_top,
            source_system=source_top / "system",
            target_override=leftover_dir,
            assume_yes=True,
        )
        assert leftover_code != 0
        assert not (leftover_dir / "esona.bat").exists()
        if leftover_name == "esona.log":
            assert target_item.read_text(encoding="utf-8") == "existing-log\n"


def test_install_resumes_after_midway_failure_and_removes_marker_on_success(tmp_path, monkeypatch):
    target_top = tmp_path / "facility_esona"
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="inst456",
        built_at="2026-12-20 10:00:00",
        install_dir=target_top,
        app_files={"marker.py": "complete-app"},
    )
    monkeypatch.setattr(trial_setup, "prepare_python_packages", _stub_prepare_python_packages("inst-lib"))
    monkeypatch.setattr(trial_setup, "prepare_access_runtime", _stub_prepare_access_runtime("inst-access32"))

    real_replace = os.replace
    should_fail = True

    def fail_on_version(src, dst, *args, **kwargs):
        if should_fail and Path(dst) == target_top / "system" / "version.txt":
            raise OSError("simulated midway failure")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(update.os, "replace", fail_on_version)

    first_code = update.run_install(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )
    assert first_code != 0
    assert (target_top / update.INSTALL_MARKER_NAME).is_file()
    assert (target_top / "esona.bat").is_file()
    assert (target_top / "system" / "app" / "marker.py").is_file()
    assert not (target_top / "system" / "version.txt").exists()
    assert "OSError" in (target_top / "esona.log").read_text(encoding="utf-8")

    # 途中まで配置された状態で再実行すると、印を認識して最後まで導入を完了し印を消す。
    should_fail = False
    retry_code = update.run_install(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=True,
    )
    assert retry_code == 0
    assert not (target_top / update.INSTALL_MARKER_NAME).exists()
    assert "git:inst456" in (target_top / "system" / "version.txt").read_text(encoding="utf-8")
    assert (target_top / "system" / "app" / "marker.py").read_text(encoding="utf-8") == "complete-app"


def test_install_cancel_at_prompt_creates_nothing(tmp_path, monkeypatch):
    target_top = tmp_path / "facility_esona"
    source_top = _make_bundle(
        tmp_path / "incoming_bundle",
        git_rev="inst789",
        built_at="2026-12-20 10:00:00",
        install_dir=target_top,
    )
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")

    code = update.run_install(
        source_top=source_top,
        source_system=source_top / "system",
        assume_yes=False,
    )

    assert code == 0
    assert not target_top.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows batch execution only")
def test_install_batch_real_execution_installs_and_rejects_reinstall(tmp_path):
    from scripts import build_bundle
    from tests.test_build_bundle import VALID_FACILITY_SETTINGS, _write_valid_settings

    wheels = tmp_path / "wheels_src"
    wheels.mkdir()
    target_dir = tmp_path / "facility_esona"
    settings_text = VALID_FACILITY_SETTINGS.replace(
        "FACILITY_INSTALL_DIR=C:\\esona",
        f"FACILITY_INSTALL_DIR={target_dir}",
    )
    bundle = tmp_path / "bundle_out"
    build_bundle.build_bundle(
        bundle,
        wheels_dir=wheels,
        settings_file=_write_valid_settings(tmp_path / "facility.env", settings_text),
    )

    # 実バンドルで install.bat -> py -3.12 -> update.py --install -> batch_message.ps1 を通すため、
    # pip ダウンロード/展開だけ軽量スタブを sitecustomize で差し替える。
    bundle_lib = bundle / "system" / "lib"
    bundle_lib.mkdir(exist_ok=True)
    (bundle_lib / "sitecustomize.py").write_text(
        "import trial_setup\n"
        "def _stub_pkgs(*, lib_dir, wheels_dir, requirements_file, force=False):\n"
        "    lib_dir.mkdir(parents=True, exist_ok=True)\n"
        "    (lib_dir / 'pkg_marker.txt').write_text('real-bat-lib', encoding='utf-8')\n"
        "def _stub_access(runtime_root=None, wheels_dir=None):\n"
        "    runtime_root.mkdir(parents=True, exist_ok=True)\n"
        "    (runtime_root / 'access_marker.txt').write_text('real-bat-access', encoding='utf-8')\n"
        "trial_setup.prepare_python_packages = _stub_pkgs\n"
        "trial_setup.prepare_access_runtime = _stub_access\n",
        encoding="utf-8",
    )

    install_result = subprocess.run(
        ["cmd.exe", "/c", str(bundle / "install.bat"), "--yes"],
        cwd=bundle,
        input="\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert install_result.returncode == 0, install_result.stdout + install_result.stderr
    assert (target_dir / "esona.bat").is_file()
    assert (target_dir / "system" / "batch" / "trial_start.bat").is_file()
    assert not (target_dir / "install.bat").exists()
    assert not (target_dir / "update.bat").exists()
    log_text = (target_dir / "esona.log").read_text(encoding="utf-8")
    assert str(target_dir) in log_text
    assert str(target_dir / "esona.log") in install_result.stdout

    # インストール先の system\batch\trial_start.bat は ..\..\esona.bat を見て ESONA_LOG_DIR をルートに保つ。
    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    (fake_bin / "py.cmd").write_bytes(b"@echo off\r\nexit /b 1\r\n")
    trial_result = subprocess.run(
        ["cmd.exe", "/c", str(target_dir / "system" / "batch" / "trial_start.bat")],
        cwd=target_dir,
        input="\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"},
        timeout=15,
        check=False,
    )
    assert trial_result.returncode == 1
    assert "PythonNotFound" in (target_dir / "esona.log").read_text(encoding="utf-8")

    # 既に導入済みの状態でもう一度 install.bat を開くと、何も変えず update.bat を案内して止まる。
    (target_dir / "system" / ".env").write_text("KEEP_ENV=1\n", encoding="utf-8")
    reinstall_result = subprocess.run(
        ["cmd.exe", "/c", str(bundle / "install.bat"), "--yes"],
        cwd=bundle,
        input="\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert reinstall_result.returncode != 0
    assert "update.bat" in reinstall_result.stdout
    assert (target_dir / "system" / ".env").read_text(encoding="utf-8") == "KEEP_ENV=1\n"
    assert "update.bat" in (target_dir / "esona.log").read_text(encoding="utf-8")
