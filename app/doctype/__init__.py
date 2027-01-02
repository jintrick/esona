"""Register form definitions used by the shared application routes."""

from app.doctype.kango.kango import FORM as KANGO_FORM
from app.doctype.kaigo.kaigo import FORM as KAIGO_FORM
from app.doctype.specified_disease.specified_disease import FORM as SPECIFIED_DISEASE_FORM
from app.doctype.visit.visit import FORM as VISIT_FORM
from app.doctype.admission.admission import FORM as ADMISSION_FORM
from app.doctype.waiting_list.waiting_list import FORM as WAITING_LIST_FORM
from app.doctype.discharge_info.discharge_info import FORM as DISCHARGE_INFO_FORM
from app.doctype.discharge_guidance.discharge_guidance import FORM as DISCHARGE_GUIDANCE_FORM
from app.doctype.discharge_contact.discharge_contact import FORM as DISCHARGE_CONTACT_FORM
from app.doctype.nurse_info.nurse_info import FORM as NURSE_INFO_FORM
from app.doctype.daily_log.daily_log import FORM as DAILY_LOG_FORM
from app.doctype.daycare_start.daycare_start import FORM as DAYCARE_START_FORM
from app.doctype.daycare_end.daycare_end import FORM as DAYCARE_END_FORM
from app.forms.input_layout import resolve as resolve_input_layout
from app.forms.row_values import validate_row_forms
from app.forms.saved_form_copy import validate_saved_form_copies


def register_form_definitions(forms):
    """Validate wizard layouts before making their definitions available to routes."""
    definitions = {}
    for form in forms:
        if form.subject == "floor_day":
            if form.fetch_floor_day_import is None:
                raise ValueError(f"フロアと日付の帳票には取り込み関数が要ります: {form.key}")
            if form.show_in_dashboard or form.show_in_resident:
                raise ValueError(f"フロアと日付の帳票は利用者の入口に出せません: {form.key}")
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
    validate_row_forms(definitions)
    validate_saved_form_copies(definitions)
    return definitions

FORM_DEFINITIONS = register_form_definitions(
    (KANGO_FORM, KAIGO_FORM, SPECIFIED_DISEASE_FORM, VISIT_FORM, ADMISSION_FORM, WAITING_LIST_FORM, DISCHARGE_INFO_FORM,
     DISCHARGE_GUIDANCE_FORM, DISCHARGE_CONTACT_FORM, NURSE_INFO_FORM, DAILY_LOG_FORM, DAYCARE_START_FORM,
     DAYCARE_END_FORM)
)
FORMS = {key: form.schema for key, form in FORM_DEFINITIONS.items()}
# 利用者ごとの帳票のURLを作る一覧。フロアと日付の帳票は入口が別（/daily_log/）なので入れない。
FORM_SLUGS = {form.slug: key for key, form in FORM_DEFINITIONS.items() if form.subject == "resident"}
SLUG_OF = {key: form.slug for key, form in FORM_DEFINITIONS.items()}

__all__ = ["FORM_DEFINITIONS", "FORM_SLUGS", "FORMS", "SLUG_OF", "register_form_definitions"]
