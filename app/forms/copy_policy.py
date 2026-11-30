"""Apply shared carry-over defaults and a form's explicit overrides."""

from __future__ import annotations

from app.forms.definition import FormDefinition
from app.forms.form_schema import FieldDefinition


def carry_mode(form: FormDefinition, definition: FieldDefinition) -> str:
    explicit = form.carry_overrides.get(definition.key)
    if explicit is not None:
        return explicit
    return (
        "none"
        if definition.kind == "calculated"
        else "offer"
        if definition.kind == "textarea"
        else "copy"
    )
