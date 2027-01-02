"""Declarative Access source mappings attached to form definitions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class AccessTable:
    name: str
    schema_columns: tuple[str, ...]
    select_columns: tuple[str, ...]


@dataclass(frozen=True)
class AccessColumn:
    """Map one Access column to a form field using a shared converter."""

    column: str
    field: str
    table: str | None = None
    converter: Literal[
        "text", "number", "choice", "boolean", "date", "date_text", "month", "time", "time_text",
        "datetime_date", "datetime_time",
    ] = "text"
    required: bool = False
    max_length: int | None = None
    allowed_values: tuple[str, ...] = ()
    unknown_choice: Literal["reject", "clear", "other"] = "reject"
    unknown_field: str | None = None
    invalid_time_label: str | None = None
    label: str | None = None
    # converter="choice" で、選択肢に一致しないとき、含む文字から選択肢に直す（含む文字 → 選択肢。先に当たったもの）。
    choice_containing: tuple[tuple[str, str], ...] = ()
    # converter="boolean" で、真偽値を表す文字列（(真のとき, 偽のとき)）に変換する。
    boolean_labels: tuple[str, str] = ()


@dataclass(frozen=True)
class AccessRows:
    """Access の列の組を、可変行の1行ずつにする。

    field は帳票の可変行の項目。rows の1要素が1行分で、各 AccessColumn の field は行の欄のキー。
    何も値が無い組は行にしない。
    """

    field: str
    rows: tuple[tuple[AccessColumn, ...], ...]


@dataclass(frozen=True)
class AccessChoiceGroup:
    """Build a form choice from legacy checkbox columns using shared rules."""

    field: str
    checks: tuple[tuple[str, str], ...]
    multiple: bool = False
    summary_column: str | None = None
    summary_aliases: tuple[tuple[str, str], ...] = ()
    default_value: str | None = None
    unknown_choice: Literal["reject", "allow", "other"] = "reject"
    unknown_field: str | None = None


@dataclass(frozen=True)
class AccessSplitColumn:
    """Split a stored pair such as blood pressure into its form fields."""

    column: str
    fields: tuple[str, str]
    separator: str = "/"
    invalid_reason: str = ""


@dataclass(frozen=True)
class AccessTimeParts:
    """Combine stored hour and minute columns into one HH:MM field."""

    hour_column: str
    minute_column: str
    field: str
    invalid_reason: str = ""


@dataclass(frozen=True)
class AccessDiseaseGroup:
    """Restore numbered current or past diseases from a saved Access summary."""

    kind: Literal["current", "past"]
    names: tuple[str, ...]
    onset_dates: tuple[str, ...]


@dataclass(frozen=True)
class AccessExclusion:
    column: str
    value: Any
    reason: str


@dataclass(frozen=True)
class AccessJoin:
    table: str
    primary_key: str
    related_key: str
    latest_by: str


@dataclass(frozen=True)
class AccessDuplicateRule:
    fields: tuple[str, ...]
    order_by: tuple[str, ...] = ()
    mode: Literal["reject_all", "keep_latest"] = "reject_all"
    phase: Literal["source", "mapped"] = "mapped"
    reason: str = "重複で古い方"


@dataclass(frozen=True)
class AccessWeekdayBits:
    """Access の曜日別整数列のビットフラグから multi 選択肢リストを組み立てる。"""

    columns: tuple[tuple[str, str], ...]
    field: str
    bit: int
    only_when: tuple[str, tuple[str, ...]] | None = None


@dataclass(frozen=True)
class AccessLookup:
    """Select an existing shared i-MEDIC import path for mapped rows."""

    kind: Literal["resident", "admission_history", "daycare_history", "daycare_end_history", "floor_day"] = "resident"
    date_field: str | None = None
    cancelled_column: str | None = None
    # floor_day（利用者ではなくフロアと日付の記録）のフロアの項目。i-MEDIC の利用者は照合しない。
    floor_field: str | None = None


@dataclass(frozen=True)
class AccessMigration:
    """Data-only Access mapping interpreted by the shared migration runner."""

    primary_table: str
    patient_number_column: str
    access_id_column: str
    tables: tuple[AccessTable, ...]
    columns: tuple[AccessColumn, ...]
    choice_groups: tuple[AccessChoiceGroup, ...] = ()
    weekday_bits: tuple[AccessWeekdayBits, ...] = ()
    split_columns: tuple[AccessSplitColumn, ...] = ()
    time_parts: tuple[AccessTimeParts, ...] = ()
    disease_groups: tuple[AccessDiseaseGroup, ...] = ()
    row_groups: tuple[AccessRows, ...] = ()
    exclusions: tuple[AccessExclusion, ...] = ()
    joins: tuple[AccessJoin, ...] = ()
    duplicate_rule: AccessDuplicateRule = AccessDuplicateRule(fields=("access_id",))
    lookup: AccessLookup = AccessLookup()
    access_id_type: Literal["text", "integer"] = "text"
    source_id_prefix: str = ""
    created_at_column: str = ""
    updated_at_column: str = ""
    required_timestamps: tuple[str, ...] = ()
    reject_created_after_updated: bool = False
    validation_reasons: tuple[tuple[str, str], ...] = ()
    validation_fallback_reason: str = "帳票項目不正"
    source_label: str = ""
    # True の帳票は、必須でない欄の値が読めないとき、行を移さないのではなく、その欄だけを空にして数える。
    # 過去の記録を残すことを優先するサマリーで使う。
    clear_unreadable_optional: bool = False

    @property
    def source_columns(self) -> tuple[str, ...]:
        columns = [
            self.patient_number_column,   # floor_day の帳票では空（利用者の列が無い）
            self.access_id_column,
            self.created_at_column,
            self.updated_at_column,
        ]
        if self.lookup.cancelled_column:
            columns.append(self.lookup.cancelled_column)
        columns.extend(join.primary_key for join in self.joins)
        columns.extend(rule.column for rule in self.exclusions)
        columns.extend(
            source.column
            for source in self.columns
            if (source.table or self.primary_table) == self.primary_table
        )
        columns.extend(
            source.column
            for group in self.row_groups
            for row in group.rows
            for source in row
            if (source.table or self.primary_table) == self.primary_table
        )
        for group in self.choice_groups:
            columns.extend(column for column, _value in group.checks)
            if group.summary_column:
                columns.append(group.summary_column)
        for group in self.weekday_bits:
            columns.extend(column for column, _value in group.columns)
        columns.extend(source.column for source in self.split_columns)
        for parts in self.time_parts:
            columns.extend((parts.hour_column, parts.minute_column))
        for group in self.disease_groups:
            columns.extend(group.names)
            columns.extend(group.onset_dates)
        return tuple(dict.fromkeys(column for column in columns if column))
