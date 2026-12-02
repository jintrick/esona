"""Shared batch workflow for all Access-to-form migrations."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


def _load_development_environment(app_root: Path) -> None:
    if (app_root / ".env").is_file():
        return
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=app_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    if completed.returncode != 0 or not completed.stdout.strip():
        return
    common_dir = Path(completed.stdout.strip())
    if not common_dir.is_absolute():
        common_dir = (app_root / common_dir).resolve()
    env_file = common_dir.parent / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)


_load_development_environment(Path(__file__).resolve().parent.parent)

from app import access_reader, batch_log, db, importer, store
from app.doctype import FORM_DEFINITIONS
from app.forms.access_migration import AccessMigration


def _migrations() -> tuple[AccessMigration, ...]:
    return tuple(
        form.access_migration
        for form in FORM_DEFINITIONS.values()
        if form.access_migration is not None
    )


def _read_specs(migrations: tuple[AccessMigration, ...]) -> list[dict[str, Any]]:
    by_name: dict[str, dict[str, Any]] = {}
    for migration in migrations:
        tables = {table.name: table for table in migration.tables}
        primary = tables.get(migration.primary_table)
        if primary is None:
            raise RuntimeError(f"{migration.description}の主表が対応表にありません。")
        primary_columns = set(primary.schema_columns)
        required_columns = {
            migration.patient_number_column,
            migration.access_id_column,
            migration.created_at_column,
            migration.updated_at_column,
            migration.written_on_column,
        }
        required_columns.update(rule.column for rule in migration.exclusions)
        missing_columns = required_columns - primary_columns
        if missing_columns:
            raise RuntimeError(f"{migration.description}の対応表に必要なAccess列がありません。")
        required_migration_keys = {"access_source_id"}
        if migration.conflict_target == "all_unique_constraints":
            required_migration_keys.update({"external_record_ptid", "external_record_id"})
        if not required_migration_keys.issubset(migration.migrated_by):
            raise RuntimeError(f"{migration.description}の移行済み判定が対応表にありません。")
        for join in migration.joins:
            related = tables.get(join.table)
            if (join.source_key not in primary_columns or related is None
                    or join.related_key not in related.schema_columns
                    or join.latest_by not in related.schema_columns):
                raise RuntimeError(f"{migration.description}の関連表の対応表が正しくありません。")
        for table in migration.tables:
            spec = {
                "table": table.name,
                "schema_columns": list(table.schema_columns),
                "select_columns": list(table.select_columns),
            }
            previous = by_name.get(table.name)
            if previous is not None and previous != spec:
                raise RuntimeError(f"Access表「{table.name}」の読取定義が帳票間で一致しません。")
            by_name[table.name] = spec
    return list(by_name.values())


def _patient_numbers(migrations: tuple[AccessMigration, ...], tables: dict[str, list[dict[str, Any]]]) -> list[int]:
    from app.access_import import _ptid

    numbers = set()
    for migration in migrations:
        for row in tables[migration.primary_table]:
            try:
                numbers.add(_ptid(row.get(migration.patient_number_column)))
            except ValueError:
                continue
    return sorted(numbers)


def _count_rejections(rejections: dict[str, Any]) -> dict[str, int]:
    return {
        reason: len(count) if isinstance(count, (list, tuple, set)) else int(count)
        for reason, count in rejections.items()
    }


def _format_result(
    migration: AccessMigration,
    preview: dict[str, Any],
    imported_count: int,
    skipped_on_insert: int,
    log: batch_log.BatchLogger | None,
) -> None:
    say = log.say if log is not None else print
    rejects = _count_rejections(preview.get("rejects", {}))
    if waiting := int(preview.get("waiting", 0)):
        waiting_reason = next(
            (rule.reason for rule in migration.exclusions), "その他の除外",
        )
        rejects[waiting_reason] = rejects.get(waiting_reason, 0) + waiting
    excluded = sum(rejects.values())
    skipped = int(preview.get("already_imported", 0)) + skipped_on_insert
    total = int(preview["total"])
    say(
        f"{migration.primary_table}: 対象 {total}件 / 移した {imported_count}件 / "
        f"移行済みで飛ばした {skipped}件 / 移さない {excluded}件"
    )
    for reason, count in sorted(rejects.items()):
        say(f"  {reason}: {count}件")
    if invalid_times := preview.get("invalid_times"):
        for field, count in sorted(invalid_times.items()):
            say(f"  時刻として読めない{field}: {count}件（空欄で移行）")


def run(
    path: Path,
    log: batch_log.BatchLogger | None = None,
    *,
    migrations: tuple[AccessMigration, ...] | None = None,
) -> int:
    """Read one Access file, resolve all mapped forms, then import their records."""
    selected = _migrations() if migrations is None else migrations
    if not selected:
        raise RuntimeError("Access移行の対応表が登録されていません。")

    def stage(name: str) -> None:
        if log is not None:
            log.set_stage(name)

    stage("Accessファイルの読み取り")
    read_specs = _read_specs(selected)
    table_names = [spec["table"] for spec in read_specs]
    table_rows = access_reader.read_tables(path, read_specs)
    tables = dict(zip(table_names, table_rows, strict=True))

    stage("i-MEDICの照合（利用者番号変換表）")
    try:
        patient_matches = importer.fetch_access_patient_matches(_patient_numbers(selected, tables))
    except Exception as error:
        raise RuntimeError(
            "i-MEDICの利用者番号変換表（tbl_ptcnv）を読み取れませんでした。"
            "権限と接続を確認してください。何も書き込みません。"
        ) from error

    prepared: list[tuple[AccessMigration, Any, Any, dict[str, Any]]] = []
    all_source_ids: set[str] = set()
    external_ids_by_form: dict[str, list[tuple[int, str]]] = {}
    for migration in selected:
        stage(f"{migration.description}のAccess行整理")
        primary_rows = tables[migration.primary_table]
        related = {
            table.name: tables[table.name]
            for table in migration.tables
            if table.name != migration.primary_table
        }
        plan = migration.plan_rows(primary_rows, related, patient_matches)
        stage(f"{migration.description}のi-MEDIC照合")
        lookup = migration.resolve_imedic(plan, patient_matches)
        source_ids = migration.existing_source_ids(plan, primary_rows)
        all_source_ids.update(source_ids)
        external_ids_by_form[migration.form_type] = migration.existing_external_keys(plan, lookup)
        prepared.append((migration, plan, lookup, {"source_ids": source_ids}))

    stage("独自データ用DBの表の更新")
    try:
        db.init_app_db()
    except Exception as error:
        raise RuntimeError(
            "独自データ用DBの準備または表の更新に失敗しました。接続設定と権限を確認してください。"
        ) from error

    stage("既存移行履歴の確認")
    try:
        existing_source_ids = store.access_source_ids(sorted(all_source_ids))
        existing_external_by_form = {
            form_type: store.existing_external_record_keys(form_type, keys)
            for form_type, keys in external_ids_by_form.items()
            if keys
        }
    except Exception as error:
        raise RuntimeError("独自データ用DBで移行履歴を確認できませんでした。接続設定と権限を確認してください。") from error

    for migration, plan, lookup, source_info in prepared:
        preview = migration.prepare_rows(
            plan,
            lookup,
            existing_source_ids.intersection(source_info["source_ids"]),
            existing_external_by_form.get(migration.form_type, set()),
        )
        stage(f"{migration.description}の保存データ準備")
        try:
            rows_to_save = migration.saved_rows(preview)
        except Exception as error:
            raise RuntimeError(f"{migration.description}を移行するデータの準備に失敗しました。保存は開始していません。") from error

        imported_count = 0
        if rows_to_save:
            stage(f"{migration.description}の独自データ用DBへの保存")
            try:
                imported_count = store.import_access_rows(
                    rows_to_save,
                    migration.form_type,
                    conflict_target=migration.conflict_target,
                )
            except Exception as error:
                raise RuntimeError(f"{migration.description}を独自データ用DBへ保存できませんでした。") from error
        _format_result(
            migration,
            preview,
            imported_count,
            len(rows_to_save) - imported_count,
            log,
        )
    return 0


def _wheels_directory(app_root: Path) -> Path:
    configured = os.environ.get("ESONA_WHEELS_DIR", "").strip()
    if configured:
        return Path(configured)
    local = app_root / "wheels"
    if local.is_dir():
        return local

    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=app_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        completed = None
    if completed is not None and completed.returncode == 0:
        common_dir = Path(completed.stdout.strip())
        repository_root = common_dir.parent
        bundled = repository_root.parent / "esona_bundle" / "wheels"
        if bundled.is_dir():
            return bundled
    raise FileNotFoundError("Access読み取り用の32ビット Python と pyodbc の wheels が見つかりません。")


def _prepare_access_runtime() -> None:
    from trial_setup import prepare_access_runtime

    app_root = access_reader.HERE
    prepare_access_runtime(app_root / "runtime" / "access32", _wheels_directory(app_root))


def _choose_access_file() -> Path | None:
    from app.access_import import choose_access_file

    return choose_access_file("受診予定と入所記録が入ったAccessファイルを選んでください")


def main(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    def run_with_runtime(path: Path, log: batch_log.BatchLogger) -> int:
        _prepare_access_runtime()
        return run(path, log)

    return batch_log.run_batch(
        description="Accessの受診予定と入所記録を一括で移行します",
        batch_label="Access帳票移行",
        argv=argv,
        choose_file_fn=_choose_access_file,
        run_fn=run_with_runtime,
        log_path=log_path,
        app_root=access_reader.HERE,
    )


if __name__ == "__main__":
    sys.exit(main())
