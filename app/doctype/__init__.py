"""Register form definitions used by the shared application routes."""

from app.doctype.kango.kango import FORM as KANGO_FORM
from app.doctype.kaigo.kaigo import FORM as KAIGO_FORM
from app.doctype.specified_disease.specified_disease import FORM as SPECIFIED_DISEASE_FORM
from app.doctype.visit.visit import FORM as VISIT_FORM
from app.doctype.admission.admission import FORM as ADMISSION_FORM
from app.doctype.waiting_list.waiting_list import FORM as WAITING_LIST_FORM
from app.doctype.discharge_info.discharge_info import FORM as DISCHARGE_INFO_FORM
from app.doctype.discharge_guidance.discharge_guidance import FORM as DISCHARGE_GUIDANCE_FORM
from app.forms.input_layout import resolve as resolve_input_layout
from app.forms.print_layout import validate_print_group_labels
from app.forms.saved_form_copy import validate_saved_form_copies


def register_form_definitions(forms):
    """Validate wizard layouts, form copies and print groups before routes use the definitions."""
    definitions = {}
    for form in forms:
        if form.wizard:
            resolve_input_layout(
                form.schema,
                form.input_sections,
                show_diseases=form.show_diseases,
                show_resident_basic=form.show_resident_basic,
                note=form.input_note,
                scripts=form.input_scripts,
                wizard=True,
                wizard_review_fields=form.wizard_review_fields,
            )
        definitions[form.key] = form
    validate_saved_form_copies(definitions)
    validate_print_group_labels(definitions)
    return definitions

FORM_DEFINITIONS = register_form_definitions(
    (KANGO_FORM, KAIGO_FORM, SPECIFIED_DISEASE_FORM, VISIT_FORM, ADMISSION_FORM, WAITING_LIST_FORM, DISCHARGE_INFO_FORM,
     DISCHARGE_GUIDANCE_FORM)
)
FORMS = {key: form.schema for key, form in FORM_DEFINITIONS.items()}
FORM_SLUGS = {form.slug: key for key, form in FORM_DEFINITIONS.items()}
SLUG_OF = {key: form.slug for key, form in FORM_DEFINITIONS.items()}

__all__ = ["FORM_DEFINITIONS", "FORM_SLUGS", "FORMS", "SLUG_OF", "register_form_definitions"]
