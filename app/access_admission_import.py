"""Compatibility entry points backed entirely by the shared Access migration engine."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path
from typing import Any

from app import access_import, batch_log
from app.access_migration import _candidate_map, _candidate_reasons
from app.doctype import FORM_DEFINITIONS

FORM_TYPE = "admission"
FORM = FORM_DEFINITIONS[FORM_TYPE]
JST = access_import.JST
MIGRATION = FORM.access_migration
if MIGRATION is None:
    raise RuntimeError("入所記録のAccess移行対応表がありません。")
TABLE = MIGRATION.primary_table
RIDES_TABLE = next(join.table for join in MIGRATION.joins)


def normalize_access_row(row: dict[str, Any], ride: dict[str, Any] | None = None) -> dict[str, Any]:
    """Convert through the form's declaration and the shared row interpreter."""
    from app.access_migration import normalize_row

    normalized = normalize_row(FORM, MIGRATION, row, {RIDES_TABLE: ride})
    normalized.pop("ptid", None)
    normalized.pop("record_key", None)
    normalized.pop("invalid_times", None)
    normalized.pop("access_id", None)
    return normalized


def _plan_access_rows(
    rows: list[dict[str, Any]], rides: list[dict[str, Any]],
    patient_matches: dict[int, list[int]], **_compatibility_options: Any,
) -> dict[str, Any]:
    from app.access_migration import plan_migration

    plan = plan_migration(FORM, MIGRATION, rows, {RIDES_TABLE: rides}, patient_matches)
    for record in plan["records"]:
        record["admission_date"] = dt.date.fromisoformat(record["values"]["admission_date"])
    return plan


def prepare_import(
    plan: dict[str, Any], candidates: dict[tuple[int, dt.date, bool], list[str]],
    existing_source_ids: set[str], existing_external_keys: set[tuple[int, str]],
    reasons: dict[tuple[int, dt.date, bool], str] | None = None,
) -> dict[str, Any]:
    """Build a shared preview; persistence rows are assembled by the common engine."""
    from app.access_migration import _prepare_preview

    return _prepare_preview(
        MIGRATION, plan, {"candidates": candidates, "reasons": reasons or {}},
        existing_source_ids, existing_external_keys,
    )


def run(path: Path, log: batch_log.BatchLogger | None = None) -> int:
    from app.access_migration import run as run_shared_migration

    return run_shared_migration(path, log, forms=(FORM,))


def main(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    from app.access_migration import main as run_shared_batch

    return run_shared_batch(argv, log_path=log_path)


if __name__ == "__main__":
    sys.exit(main())
