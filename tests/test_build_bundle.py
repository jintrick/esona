"""Tests for scripts/build_bundle.py offline bundle assembly."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from scripts import build_bundle


def test_build_bundle_places_only_batches_and_readme_at_top_and_excludes_dev_files(tmp_path):
    wheels = tmp_path / "wheels_src"
    wheels.mkdir()
    (wheels / "pip-24.0-py3-none-any.whl").write_bytes(b"wheel")
    (wheels / "python-3.12.10-embed-win32.zip").write_bytes(b"zip")

    output = tmp_path / "bundle_out"
    output.mkdir()
    (output / "admission_import.bat").write_text("old batch", encoding="ascii")
    build_bundle.build_bundle(output, wheels_dir=wheels)

    top_entries = {p.name for p in output.iterdir()}
    assert top_entries == {
        "trial_start.bat",
        "access_import.bat",
        "access_probe.bat",
        "README.md",
        "system",
    }
    for bat_name in ("trial_start.bat", "access_import.bat", "access_probe.bat"):
        raw = (output / bat_name).read_bytes()
        assert raw.isascii()
        assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")

    system = output / "system"
    system_entries = {p.name for p in system.iterdir()}
    assert system_entries == {
        "app",
        "sql",
        "wheels",
        "trial_setup.py",
        "requirements.txt",
        ".env.example",
        "version.txt",
    }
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
    build_bundle.build_bundle(output, wheels_dir=wheels)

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
            ["cmd.exe", "/c", str(output / bat_name)],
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
            assert "Python 3.12" not in result.stdout
        else:
            assert str(output / "esona.log") in result.stdout

    log_text = (output / "esona.log").read_text(encoding="utf-8")
    assert len(re.findall(r"=== \S+ \d{2}:\d{2}:\d{2} ", log_text)) == 3
    assert log_text.count("[エラー] Python 3.12 が見つかりません。") == 2
    assert log_text.count("[エラー] アプリの起動に必要な環境が見つかりません。") == 1
    assert log_text.count("失敗段階: Python 3.12 の確認") == 2
    assert log_text.count("失敗段階: Python runtime discovery") == 1
    assert log_text.count("エラー種別: PythonNotFound") == 3
    assert "アプリ起動" in log_text
    assert "Access帳票移行" in log_text
