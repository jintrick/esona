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
        "text", "choice", "boolean", "date", "month", "time", "time_text",
        "datetime_date", "datetime_time",
    ] = "text"
    required: bool = False
    max_length: int | None = None
    allowed_values: tuple[str, ...] = ()
    unknown_choice: Literal["reject", "clear", "other"] = "reject"
    unknown_field: str | None = None
    invalid_time_label: str | None = None
    label: str | None = None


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
class AccessLookup:
    """Select an existing shared i-MEDIC import path for mapped rows."""

    kind: Literal["resident", "admission_history"] = "resident"
    date_field: str | None = None
    cancelled_column: str | None = None


@dataclass(frozen=True)
class AccessMigration:
    """Data-only Access mapping interpreted by the shared migration runner."""

    primary_table: str
    patient_number_column: str
    access_id_column: str
    tables: tuple[AccessTable, ...]
    columns: tuple[AccessColumn, ...]
    exclusions: tuple[AccessExclusion, ...] = ()
    joins: tuple[AccessJoin, ...] = ()
    duplicate_rule: AccessDuplicateRule = AccessDuplicateRule(fields=("access_id",))
    lookup: AccessLookup = AccessLookup()
    access_id_type: Literal["text", "integer"] = "text"
    created_at_column: str = ""
    updated_at_column: str = ""
    required_timestamps: tuple[str, ...] = ()
    reject_created_after_updated: bool = False
    validation_reasons: tuple[tuple[str, str], ...] = ()
    validation_fallback_reason: str = "帳票項目不正"
    source_label: str = ""
