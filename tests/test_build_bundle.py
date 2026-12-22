"""Tests for scripts/build_bundle.py offline bundle assembly."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import datetime as dt
from pathlib import Path

import pytest

from scripts import build_bundle

pytestmark = pytest.mark.slow

VALID_FACILITY_SETTINGS = (
    'DAILY_LOG_FLOORS=\'{"A": ["w1"]}\'\n'
    "FACILITY_NAME=架空施設\n"
    "FACILITY_TEL=000-0000-0000\n"
    "FACILITY_FAX=000-0000-0001\n"
    "SPECIFIED_DISEASE_DOCTOR_NAME=架空医師\n"
    "ACCESS_DATABASE_NAME=sample.mdb\n"
    "FACILITY_INSTALL_DIR=C:\\esona\n"
)


def _write_valid_settings(path: Path, text: str = VALID_FACILITY_SETTINGS) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_dated_bundle_uses_configured_parent_and_preserves_previous_bundle(tmp_path, monkeypatch):
    settings = _write_valid_settings(
        tmp_path / "facility.env",
        VALID_FACILITY_SETTINGS + f"BUNDLE_OUTPUT_PARENT='{tmp_path / 'USB 出力'}'\n",
    )
    parent = tmp_path / "USB 出力"
    parent.mkdir()
    monkeypatch.setattr(build_bundle, "_find_facility_settings", lambda *_args, **_kwargs: settings)

    def assemble(output, **_kwargs):
        (output / "payload.txt").write_text(f"bundle {output.name}", encoding="utf-8")
        return output

    monkeypatch.setattr(build_bundle, "build_bundle", assemble)
    first = build_bundle.build_dated_bundle(
        repo_root=tmp_path, main_workspace=tmp_path / "workspace",
        open_output=False, now=dt.datetime(2026, 12, 21, 10, 0, 0),
    )
    first_data = (first / "payload.txt").read_text(encoding="utf-8")
    second = build_bundle.build_dated_bundle(
        repo_root=tmp_path, main_workspace=tmp_path / "workspace",
        open_output=False, now=dt.datetime(2026, 12, 21, 10, 0, 1),
    )

    assert first.parent == second.parent == parent
    assert second != first
    assert (first / "payload.txt").read_text(encoding="utf-8") == first_data
    assert re.fullmatch(r"esona_\d{8}-\d{6}", second.name)


def test_dated_bundle_without_parent_setting_uses_shared_workspace_sibling(tmp_path, monkeypatch):
    settings = _write_valid_settings(tmp_path / "facility.env")
    monkeypatch.setattr(build_bundle, "_find_facility_settings", lambda *_args, **_kwargs: settings)
    main_workspace = tmp_path / "shared" / "esona"

    output = build_bundle.build_dated_bundle(
        repo_root=build_bundle.REPO_ROOT,
        main_workspace=main_workspace,
        open_output=False,
        now=dt.datetime(2026, 12, 21, 10, 0, 0),
    )

    assert output.parent == main_workspace.parent / "esona_bundle"
    assert re.fullmatch(r"esona_\d{8}-\d{6}", output.name)
    assert (output / "README.md").is_file()
    assert (output / "system" / "facility.env").read_bytes() == settings.read_bytes()


def test_dated_bundle_stops_on_missing_parent_or_existing_name_without_touching_output(
    tmp_path, monkeypatch,
):
    parent = tmp_path / "missing USB"
    settings = _write_valid_settings(
        tmp_path / "facility.env", VALID_FACILITY_SETTINGS + f"BUNDLE_OUTPUT_PARENT='{parent}'\n",
    )
    monkeypatch.setattr(build_bundle, "_find_facility_settings", lambda *_args, **_kwargs: settings)
    now = dt.datetime(2026, 12, 21, 10, 0, 0)
    with pytest.raises(build_bundle.FacilitySettingsError) as error:
        build_bundle.build_dated_bundle(
            repo_root=tmp_path, main_workspace=tmp_path / "workspace", open_output=False, now=now,
        )
    assert str(parent) in str(error.value)
    assert not parent.exists()

    parent.mkdir()
    settings.write_text(
        VALID_FACILITY_SETTINGS + f"BUNDLE_OUTPUT_PARENT='{parent}'\n", encoding="utf-8",
    )
    existing = parent / "esona_20261221-100000"
    existing.mkdir()
    marker = existing / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        build_bundle.build_dated_bundle(
            repo_root=tmp_path, main_workspace=tmp_path / "workspace", open_output=False, now=now,
        )
    assert marker.read_text(encoding="utf-8") == "keep"
    assert sorted(path.name for path in parent.iterdir()) == [existing.name]


def test_build_bundle_places_only_batches_and_readme_at_top_and_excludes_dev_files(tmp_path):
    wheels = tmp_path / "wheels_src"
    wheels.mkdir()
    (wheels / "pip-24.0-py3-none-any.whl").write_bytes(b"wheel")
    (wheels / "python-3.12.10-embed-win32.zip").write_bytes(b"zip")

    output = tmp_path / "bundle_out"
    output.mkdir()
    (output / "admission_import.bat").write_text("old batch", encoding="ascii")
    (output / "esona.bat").write_text("old top entry batch", encoding="ascii")
    settings = _write_valid_settings(tmp_path / "facility.env")
    build_bundle.build_bundle(output, wheels_dir=wheels, settings_file=settings)

    for required_top in ("install.bat", "update.bat", "README.md", "system"):
        assert (output / required_top).exists()
    assert not (output / "esona.bat").exists()
    assert not (output / "admission_import.bat").exists()
    for bat_name in (*build_bundle.FACILITY_BATCHES,):
        raw = (output / "system" / "batch" / bat_name).read_bytes()
        assert raw.isascii()
        assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    for top_bat in ("install.bat", "update.bat"):
        top_raw = (output / top_bat).read_bytes()
        assert top_raw.isascii()
        assert b"\r\n" in top_raw and b"\n" not in top_raw.replace(b"\r\n", b"")

    system = output / "system"
    assert (system / "esona.bat").is_file()
    assert (system / "wheels" / "python-3.12.10-embed-win32.zip").is_file()
    assert (system / "app" / "batch_log.py").is_file()
    assert (system / "sql" / "admission_import_candidates.sql").is_file()
    assert not (system / "app" / "data").exists()
    assert not list(system.rglob("__pycache__"))
    for forbidden in (
        "app_start.bat", "postgre_start.bat", "postgre_stop.bat",
        "access_anonymize.bat", "trial_setup.bat", "tests", "tools",
        "scripts", "docs", "package.json", "eslint.config.js", ".env",
    ):
        assert not (output / forbidden).exists()
        assert not (system / forbidden).exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows batch execution only")
def test_batches_log_timestamped_error_and_keep_trial_setup_screen_user_friendly(tmp_path):
    wheels = tmp_path / "wheels_src"
    wheels.mkdir()
    output = tmp_path / "bundle_out"
    build_bundle.build_bundle(
        output, wheels_dir=wheels, settings_file=_write_valid_settings(tmp_path / "facility.env"),
    )
    # system\batch\*.bat はインストール先（ルートに esona.bat がある配置）で動かす前提のため配置を合わせる。
    shutil.copy2(output / "system" / "esona.bat", output / "esona.bat")

    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    (fake_bin / "py.cmd").write_bytes(b"@echo off\r\nexit /b 1\r\n")

    current_path = os.environ.get("PATH", "")
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{current_path}",
    }

    for bat_name in ("trial_start.bat", "access_import.bat", "access_probe.bat"):
        result = subprocess.run(
            ["cmd.exe", "/c", str(output / "system" / "batch" / bat_name)],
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
        assert "esona.log" in result.stdout
        if bat_name == "trial_start.bat":
            assert str(output / "esona.log") not in result.stdout
        else:
            assert str(output / "esona.log") in result.stdout

    log_text = (output / "esona.log").read_text(encoding="utf-8")
    assert len(re.findall(r"=== \S+ \d{2}:\d{2}:\d{2} ", log_text)) == 3
    assert log_text.count("PythonNotFound") == 3


def test_resolve_wheels_dir_uses_repo_or_shared_worktree_without_bundle_fallback(monkeypatch, tmp_path):
    repository_root = tmp_path / "esona"
    worktree_root = repository_root / ".gh-maestro" / "worktrees" / "issue-32"
    worktree_root.mkdir(parents=True)
    (tmp_path / "esona_bundle" / "wheels").mkdir(parents=True)
    monkeypatch.setenv("ESONA_WHEELS_DIR", str(tmp_path / "esona_bundle" / "wheels"))
    monkeypatch.setattr(build_bundle, "shared_repository_root", lambda _root: repository_root)

    with pytest.raises(FileNotFoundError):
        build_bundle._resolve_wheels_dir(None, repo_root=worktree_root)

    shared_wheels = repository_root / "wheels"
    shared_wheels.mkdir(parents=True)
    assert build_bundle._resolve_wheels_dir(None, repo_root=worktree_root) == shared_wheels

    local_wheels = worktree_root / "wheels"
    local_wheels.mkdir()
    assert build_bundle._resolve_wheels_dir(None, repo_root=worktree_root) == local_wheels


def test_facility_settings_discovery_ignores_environment_variable(monkeypatch, tmp_path):
    repo_root = tmp_path / "repo"
    local_settings = repo_root / "site" / "facility.env"
    local_settings.parent.mkdir(parents=True)
    local_settings.touch()
    monkeypatch.setenv("ESONA_FACILITY_SETTINGS", str(tmp_path / "other.env"))

    assert build_bundle._find_facility_settings(None, repo_root=repo_root) == local_settings


def test_build_bundle_cli_rebuilds_cleanly_without_leaving_old_files(tmp_path):
    wheels = tmp_path / "wheels_src"
    wheels.mkdir()
    (wheels / "pip-24.0-py3-none-any.whl").write_bytes(b"wheel")

    output = tmp_path / "bundle_out"
    output.mkdir()
    (output / "stale.txt").write_text("old", encoding="utf-8")

    build_script = Path(__file__).resolve().parent.parent / "scripts" / "build_bundle.py"
    settings = _write_valid_settings(tmp_path / "facility.env")
    env = {
        **os.environ,
        "ESONA_WHEELS_DIR": str(tmp_path / "ignored-wheels"),
        "ESONA_FACILITY_SETTINGS": str(tmp_path / "ignored-settings"),
    }
    result = subprocess.run(
        [sys.executable, str(build_script), "--output", str(output), "--wheels", str(wheels),
         "--settings-file", str(settings), "--clean"],
        cwd=build_script.parent.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0
    assert (output / "system" / "batch" / "trial_start.bat").is_file()
    assert not (output / "stale.txt").exists()
    assert not (output / "make_bundle.bat").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows batch execution only")
def test_make_bundle_bat_from_worktree_outputs_beside_main_repo(tmp_path):
    import shutil
    import sys

    main_repo = tmp_path / "esona"
    worktree = main_repo / ".gh-maestro" / "worktrees" / "wt"
    main_repo.mkdir(parents=True)

    subprocess.run(["git", "init", str(main_repo)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(main_repo), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(main_repo), "config", "user.name", "Test"],
        check=True,
        capture_output=True,
    )
    (main_repo / "README.md").write_text("init", encoding="utf-8")
    subprocess.run(["git", "-C", str(main_repo), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(main_repo), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(main_repo), "worktree", "add", "-b", "wt-branch", str(worktree)],
        check=True,
        capture_output=True,
    )

    real_python = Path(__file__).resolve().parent.parent.parent.parent.parent / ".venv" / "Scripts" / "python.exe"
    venv_target = real_python.parent.parent if real_python.is_file() else Path(sys.executable).parent.parent
    subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(main_repo / ".venv"), str(venv_target)],
        check=True,
        capture_output=True,
    )

    (worktree / "scripts").mkdir(parents=True, exist_ok=True)
    src_bat = Path(__file__).resolve().parent.parent / "scripts" / "make_bundle.bat"
    shutil.copy2(src_bat, worktree / "scripts" / "make_bundle.bat")

    recorded_file = tmp_path / "recorded_output.txt"
    (worktree / "scripts" / "build_bundle.py").write_text(
        "import datetime, sys\n"
        "from pathlib import Path\n"
        "if '--dated' not in sys.argv: raise SystemExit('missing --dated')\n"
        "workspace = Path(sys.argv[sys.argv.index('--main-workspace') + 1])\n"
        "output = workspace.parent / 'esona_bundle' / ('esona_' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))\n"
        f"Path(r'{recorded_file}').write_text(str(output), encoding='utf-8')\n",
        encoding="utf-8",
    )

    env = dict(os.environ)
    for name in ("ESONA_FACILITY_SETTINGS", "ESONA_WHEELS_DIR", "ESONA_BUNDLE_NO_OPEN"):
        env.pop(name, None)
    env["ESONA_BUNDLE_OUTPUT"] = str(tmp_path / "must-not-be-used")
    ignored_output = Path(env["ESONA_BUNDLE_OUTPUT"])
    ignored_output.mkdir()
    (ignored_output / "keep.txt").write_text("keep", encoding="utf-8")
    result = subprocess.run(
        ["cmd.exe", "/c", str(worktree / "scripts" / "make_bundle.bat"), "--no-open"],
        cwd=worktree,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0
    output = Path(recorded_file.read_text(encoding="utf-8"))
    assert output.parent == main_repo.parent / "esona_bundle"
    assert re.fullmatch(r"esona_\d{8}-\d{6}", output.name)
    assert (ignored_output / "keep.txt").read_text(encoding="utf-8") == "keep"


@pytest.mark.skipif(os.name != "nt", reason="Windows batch execution only")
def test_make_bundle_bat_pauses_with_reason_on_failure(tmp_path):
    main_repo = tmp_path / "repo"
    main_repo.mkdir()
    _link_test_venv(main_repo / ".venv")
    bat_path = _setup_dummy_make_bundle(main_repo, tmp_path / "unused-output.txt")
    (main_repo / "scripts" / "build_bundle.py").write_text(
        "print('BUILD_FAILURE_MARKER')\nraise SystemExit(7)\n", encoding="utf-8",
    )

    proc = subprocess.Popen(
        ["cmd.exe", "/c", str(bat_path), "--no-open"],
        cwd=main_repo,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_bundle_entry_environment(),
    )
    with pytest.raises(subprocess.TimeoutExpired):
        proc.wait(timeout=1.5)

    stdout, stderr = proc.communicate(input="\n", timeout=10)
    assert proc.returncode == 1
    assert "BUILD_FAILURE_MARKER" in stdout


def _link_test_venv(target_venv_dir: Path) -> None:
    import sys

    real_python = Path(__file__).resolve().parent.parent.parent.parent.parent / ".venv" / "Scripts" / "python.exe"
    venv_target = real_python.parent.parent if real_python.is_file() else Path(sys.executable).parent.parent
    subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(target_venv_dir), str(venv_target)],
        check=True,
        capture_output=True,
    )


def _setup_dummy_make_bundle(repo_or_worktree: Path, recorded_file: Path) -> Path:
    import shutil

    scripts_dir = repo_or_worktree / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    src_bat = Path(__file__).resolve().parent.parent / "scripts" / "make_bundle.bat"
    dst_bat = scripts_dir / "make_bundle.bat"
    shutil.copy2(src_bat, dst_bat)
    (scripts_dir / "build_bundle.py").write_text(
        "import datetime, sys\n"
        "from pathlib import Path\n"
        "if '--dated' not in sys.argv: raise SystemExit('missing --dated')\n"
        "workspace = Path(sys.argv[sys.argv.index('--main-workspace') + 1])\n"
        "output = workspace.parent / 'esona_bundle' / ('esona_' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))\n"
        f"Path(r'{recorded_file}').write_text(str(output), encoding='utf-8')\n",
        encoding="utf-8",
    )
    return dst_bat


def _bundle_entry_environment() -> dict[str, str]:
    env = dict(os.environ)
    for name in ("ESONA_FACILITY_SETTINGS", "ESONA_WHEELS_DIR", "ESONA_BUNDLE_NO_OPEN"):
        env.pop(name, None)
    return env


@pytest.mark.skipif(os.name != "nt", reason="Windows batch execution only")
def test_make_bundle_bat_double_click_without_git_in_path_uses_repo_venv(tmp_path):
    main_repo = tmp_path / "parent" / "work" / "esona"
    main_repo.mkdir(parents=True)
    _link_test_venv(main_repo / ".venv")

    recorded_file = tmp_path / "recorded_output.txt"
    bat_path = _setup_dummy_make_bundle(main_repo, recorded_file)

    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    env = _bundle_entry_environment()
    env["PATH"] = f"{system_root}\\System32;{system_root}"

    result = subprocess.run(
        ["cmd.exe", "/c", str(bat_path), "--no-open"],
        cwd=bat_path.parent,
        input="\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    output = Path(recorded_file.read_text(encoding="utf-8"))
    assert output.parent == main_repo.parent / "esona_bundle"
    assert output.name.startswith("esona_")


@pytest.mark.skipif(os.name != "nt", reason="Windows batch execution only")
def test_make_bundle_bat_from_worktree_without_git_in_path_outputs_beside_main_repo(tmp_path):
    main_repo = tmp_path / "parent" / "work" / "esona"
    worktree = main_repo / ".gh-maestro" / "worktrees" / "wt"
    worktree.mkdir(parents=True)
    _link_test_venv(main_repo / ".venv")

    recorded_file = tmp_path / "recorded_output.txt"
    bat_path = _setup_dummy_make_bundle(worktree, recorded_file)

    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    env = _bundle_entry_environment()
    env["PATH"] = f"{system_root}\\System32;{system_root}"

    result = subprocess.run(
        ["cmd.exe", "/c", str(bat_path), "--no-open"],
        cwd=bat_path.parent,
        input="\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    output = Path(recorded_file.read_text(encoding="utf-8"))
    assert output.parent == main_repo.parent / "esona_bundle"
    assert output.name.startswith("esona_")


def test_build_bundle_includes_given_facility_settings_byte_for_byte(tmp_path):
    wheels = tmp_path / "wheels_src"
    wheels.mkdir()
    (wheels / "pip-24.0-py3-none-any.whl").write_bytes(b"wheel")
    settings = _write_valid_settings(tmp_path / "facility.env", "\ufeff" + VALID_FACILITY_SETTINGS)

    output = tmp_path / "bundle_out"
    build_bundle.build_bundle(output, wheels_dir=wheels, settings_file=settings)

    assert (output / "system" / "facility.env").read_bytes() == settings.read_bytes()


def _broken_settings(tmp_path: Path, case: str) -> Path:
    path = tmp_path / "facility.env"
    if case == "missing_file":
        return tmp_path / "no-such-facility.env"
    if case == "not_utf8":
        path.write_bytes(b"\xff\xfe\x00bad")
        return path
    text = VALID_FACILITY_SETTINGS
    if case == "missing_key":
        text = "\n".join(line for line in text.splitlines() if not line.startswith("FACILITY_NAME=")) + "\n"
    elif case == "empty_value":
        text = text.replace("FACILITY_TEL=000-0000-0000", "FACILITY_TEL=")
    elif case == "missing_install_dir":
        text = "\n".join(line for line in text.splitlines() if not line.startswith("FACILITY_INSTALL_DIR=")) + "\n"
    elif case == "empty_install_dir":
        text = text.replace("FACILITY_INSTALL_DIR=C:\\esona", "FACILITY_INSTALL_DIR=")
    elif case == "floors_not_json":
        text = text.replace('DAILY_LOG_FLOORS=\'{"A": ["w1"]}\'', "DAILY_LOG_FLOORS=not-json")
    elif case == "floors_empty":
        text = text.replace('DAILY_LOG_FLOORS=\'{"A": ["w1"]}\'', "DAILY_LOG_FLOORS='{}'")
    return _write_valid_settings(path, text)


@pytest.mark.parametrize(
    ("case", "named_in_message"),
    [
        ("missing_file", "path"),
        ("not_utf8", "path"),
        ("missing_key", "FACILITY_NAME"),
        ("empty_value", "FACILITY_TEL"),
        ("missing_install_dir", "FACILITY_INSTALL_DIR"),
        ("empty_install_dir", "FACILITY_INSTALL_DIR"),
        ("floors_not_json", "DAILY_LOG_FLOORS"),
        ("floors_empty", "DAILY_LOG_FLOORS"),
    ],
)
def test_build_bundle_stops_before_touching_output_when_facility_settings_are_broken(
    tmp_path, monkeypatch, capsys, case, named_in_message,
):
    wheels = tmp_path / "wheels_src"
    wheels.mkdir()
    (wheels / "pip-24.0-py3-none-any.whl").write_bytes(b"wheel")
    settings = _broken_settings(tmp_path, case)

    output = tmp_path / "bundle_out"
    output.mkdir()
    (output / "previous.txt").write_text("keep", encoding="utf-8")

    code = build_bundle.main([
        "--output", str(output), "--wheels", str(wheels), "--settings-file", str(settings), "--clean",
    ])

    assert code == 1
    assert (output / "previous.txt").read_text(encoding="utf-8") == "keep"
    assert not (output / "system").exists()
    expected = str(settings) if named_in_message == "path" else named_in_message
    assert expected in capsys.readouterr().err


def test_facility_install_dir_is_not_copied_into_dot_env(tmp_path, monkeypatch):
    from facility import trial_setup

    system_dir = tmp_path / "system"
    system_dir.mkdir()
    settings = _write_valid_settings(system_dir / "facility.env")
    env_file = system_dir / ".env"
    monkeypatch.setattr(trial_setup, "FACILITY_SETTINGS", settings)
    monkeypatch.setattr(trial_setup, "ENV", env_file)

    missing = trial_setup.missing_facility_settings()
    assert "FACILITY_NAME" in missing
    assert "FACILITY_INSTALL_DIR" not in missing
