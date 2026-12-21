"""施設へ配布するバンドルに含まれるファイル・フォルダの正本定義。"""
from __future__ import annotations

ENTRY_BATCH = "esona.bat"
INSTALL_BATCH = "install.bat"
UPDATE_BATCH = "update.bat"
FACILITY_BATCHES = (
    "production_start.bat",
    "trial_start.bat",
    "access_import.bat",
    "access_probe.bat",
    "imedic_check.bat",
    "imedic_switch.bat",
    "rename_app_db.bat",
    "backup_setup.bat",
    "restore.bat",
)
FACILITY_SYSTEM_FILES = (
    "trial_setup.py",
    "imedic_check.py",
    "imedic_switch.py",
    "rename_app_db.py",
    "backup_setup.py",
    "restore.py",
    "update.py",
)
SYSTEM_FILES = ("requirements.txt", ".env.example")
SYSTEM_DIRS = ("app", "sql")

BUNDLE_TOP_FILES = (INSTALL_BATCH, UPDATE_BATCH, "README.md")
INSTALL_TOP_FILES = (ENTRY_BATCH, "README.md")
SYSTEM_MANAGED_DIRS = (*SYSTEM_DIRS, "batch", "launcher", "wheels")
SYSTEM_MANAGED_FILES = (ENTRY_BATCH, *FACILITY_SYSTEM_FILES, *SYSTEM_FILES, "facility.env", "version.txt")
