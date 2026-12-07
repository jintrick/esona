"""Structured form validation errors and their shared presentation rows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(frozen=True)
class FormError:
    message: str
    fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class SummaryRow:
    message: str
    field: str | None
    label: str | None
    page: str | None


def messages_by_field(errors: Sequence[FormError]) -> dict[str, list[str]]:
    messages: dict[str, list[str]] = {}
    for error in errors:
        for field in error.fields:
            messages.setdefault(field, []).append(error.message)
    return messages


def summary_rows(
    errors: Sequence[FormError],
    labels: Mapping[str, str],
    *,
    page_of: Mapping[str, str] | None = None,
) -> list[SummaryRow]:
    rows: list[SummaryRow] = []
    for error in errors:
        field = error.fields[0] if error.fields else None
        rows.append(SummaryRow(
            message=error.message,
            field=field,
            label=labels.get(field) if field else None,
            page=page_of.get(field) if page_of and field else None,
        ))
    return rows
