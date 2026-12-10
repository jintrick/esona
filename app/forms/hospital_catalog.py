"""Hospital and department suggestions from i-MEDIC, shared by forms that enter a visit destination."""

from __future__ import annotations

from typing import Any


def hospital_department_suggestions(hospital_key: str, department_key: str) -> dict[str, Any]:
    """Input context with i-MEDIC's hospital and department lists for the given field keys.

    Departments are suggested from every hospital, and narrowed to the chosen hospital's
    departments by ``suggestion_maps`` once a hospital is entered.
    """
    from app import importer

    hospitals, specialties = importer.fetch_visit_catalog()
    return {
        "suggestions": {
            hospital_key: hospitals,
            department_key: sorted({item for choices in specialties.values() for item in choices}),
        },
        "suggestion_maps": {hospital_key: {department_key: specialties}},
    }
