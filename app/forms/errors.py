"""Validation errors grouped by the fields they describe."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Iterable


@dataclass(eq=False)
class FormErrors:
    field_errors: dict[str, list[str]] = field(default_factory=dict)
    non_field_errors: list[str] = field(default_factory=list)

    def add_error(self, field_key: str | None, message: str) -> None:
        if field_key is None:
            self.non_field_errors.append(message)
        else:
            self.field_errors.setdefault(field_key, []).append(message)

    def extend(self, errors: FormErrors) -> None:
        for field_key, messages in errors.field_errors.items():
            self.field_errors.setdefault(field_key, []).extend(messages)
        self.non_field_errors.extend(errors.non_field_errors)

    def __bool__(self) -> bool:
        return bool(self.field_errors or self.non_field_errors)

    def __len__(self) -> int:
        return sum(map(len, self.field_errors.values())) + len(self.non_field_errors)

    def __iter__(self) -> Iterator[str]:
        return iter(self.field_errors)

    def __contains__(self, field_key: object) -> bool:
        return field_key in self.field_errors

    def __getitem__(self, field_key: str) -> str:
        return self.field_errors[field_key][0]

    def items(self):
        return ((key, messages[0]) for key, messages in self.field_errors.items())

    def __eq__(self, other: object) -> bool:
        if isinstance(other, FormErrors):
            return self.field_errors == other.field_errors and self.non_field_errors == other.non_field_errors
        if isinstance(other, Mapping):
            return not self.non_field_errors and {key: values[0] for key, values in self.field_errors.items()} == dict(other)
        return NotImplemented

    @classmethod
    def from_mapping(cls, errors: dict[str, str] | None) -> FormErrors:
        result = cls()
        for field_key, message in (errors or {}).items():
            result.add_error(None if field_key == "_form" else field_key, message)
        return result

    @classmethod
    def combine(cls, *groups: Iterable[tuple[str, str]]) -> FormErrors:
        result = cls()
        for group in groups:
            for field_key, message in group:
                result.add_error(field_key, message)
        return result
