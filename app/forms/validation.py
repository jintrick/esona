"""Structured validation issues for form input and cross-field checks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class ValidationIssue:
    field_keys: tuple[str, ...]
    message: str


class ValidationErrors:
    def __init__(self, issues: Iterable[ValidationIssue] = ()) -> None:
        self.issues = list(issues)

    def add_field(self, field_key: str, message: str) -> None:
        self.add_fields((field_key,), message)

    def add_field_if_unclaimed(self, field_key: str, message: str) -> None:
        if not self.has_field(field_key):
            self.add_field(field_key, message)

    def add_fields(self, field_keys: Iterable[str], message: str) -> None:
        unique_keys = tuple(dict.fromkeys(field_keys))
        if not unique_keys:
            raise ValueError("A field validation issue must target at least one field")
        self.issues.append(ValidationIssue(unique_keys, message))

    def add_global(self, message: str) -> None:
        self.issues.append(ValidationIssue((), message))

    def extend(self, other: ValidationErrors) -> None:
        self.issues.extend(other.issues)

    def extend_unclaimed(self, other: ValidationErrors) -> None:
        claimed = self.field_keys
        for issue in other.issues:
            if not issue.field_keys:
                self.issues.append(issue)
                continue
            if not any(key in claimed for key in issue.field_keys):
                self.issues.append(issue)
                claimed.update(issue.field_keys)

    def replace_fields(self, other: ValidationErrors) -> None:
        replaced = other.field_keys
        self.issues = [
            issue for issue in self.issues
            if not any(key in replaced for key in issue.field_keys)
        ] + list(other.issues)

    def for_fields(self, field_keys: set[str]) -> ValidationErrors:
        selected: list[ValidationIssue] = []
        for issue in self.issues:
            fields = tuple(key for key in issue.field_keys if key in field_keys)
            if fields:
                selected.append(ValidationIssue(fields, issue.message))
        return ValidationErrors(selected)

    def without_fields(self, field_keys: set[str]) -> ValidationErrors:
        selected: list[ValidationIssue] = []
        for issue in self.issues:
            fields = tuple(key for key in issue.field_keys if key not in field_keys)
            if not issue.field_keys:
                selected.append(issue)
            elif fields:
                selected.append(ValidationIssue(fields, issue.message))
        return ValidationErrors(selected)

    @property
    def field_keys(self) -> set[str]:
        return {key for issue in self.issues for key in issue.field_keys}

    @property
    def ordered_field_keys(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            key for issue in self.issues for key in issue.field_keys
        ))

    def has_field(self, field_key: str) -> bool:
        return any(field_key in issue.field_keys for issue in self.issues)

    def message_for_field(self, field_key: str) -> str | None:
        return next(
            (issue.message for issue in self.issues if field_key in issue.field_keys),
            None,
        )

    def summary_rows(self, labels: dict[str, str]) -> list[dict[str, str | None]]:
        rows: list[dict[str, str | None]] = []
        for issue in self.issues:
            if not issue.field_keys:
                rows.append({"key": None, "label": None, "message": issue.message})
                continue
            for field_key in issue.field_keys:
                rows.append({
                    "key": field_key,
                    "label": labels.get(field_key),
                    "message": issue.message,
                })
        return rows

    def __bool__(self) -> bool:
        return bool(self.issues)
