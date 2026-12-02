"""Declarations and callbacks for importing records from a legacy Access table."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Literal


@dataclass(frozen=True)
class AccessTable:
    name: str
    schema_columns: tuple[str, ...]
    select_columns: tuple[str, ...]


@dataclass(frozen=True)
class AccessExclusion:
    column: str
    value: Any
    reason: str


@dataclass(frozen=True)
class AccessJoin:
    table: str
    source_key: str
    related_key: str
    latest_by: str


@dataclass(frozen=True)
class AccessDuplicateRule:
    fields: tuple[str, ...]
    order_by: tuple[str, ...] = ()
    mode: Literal["reject_all", "keep_latest"] = "reject_all"


@dataclass(frozen=True)
class AccessMigration:
    """The Access-specific mapping and row rules for one saved form."""

    form_type: str
    primary_table: str
    patient_number_column: str
    access_id_column: str
    tables: tuple[AccessTable, ...]
    exclusions: tuple[AccessExclusion, ...]
    joins: tuple[AccessJoin, ...]
    duplicate_rule: AccessDuplicateRule
    migrated_by: tuple[str, ...]
    created_at_column: str
    updated_at_column: str
    written_on_column: str
    conflict_target: str
    plan_rows: Callable[[list[dict[str, Any]], dict[str, list[dict[str, Any]]], dict[int, list[int]]], Any]
    resolve_imedic: Callable[[Any, dict[int, list[int]]], Any]
    existing_source_ids: Callable[[Any, list[dict[str, Any]]], list[str]]
    existing_external_keys: Callable[[Any, Any], list[tuple[int, str]]]
    prepare_rows: Callable[[Any, Any, set[str], set[tuple[int, str]]], dict[str, Any]]
    saved_rows: Callable[[dict[str, Any]], list[dict[str, Any]]]
    description: str

