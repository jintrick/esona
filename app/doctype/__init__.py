"""Register form definitions used by the shared application routes."""

from dataclasses import replace

from app.doctype.kango.kango import FORM as KANGO_FORM
from app.doctype.kaigo.kaigo import FORM as KAIGO_FORM
from app.doctype.specified_disease.specified_disease import FORM as SPECIFIED_DISEASE_FORM
from app.doctype.visit.visit import FORM as VISIT_FORM
from app.doctype.admission.admission import FORM as ADMISSION_FORM
from app.doctype.waiting_list.waiting_list import FORM as WAITING_LIST_FORM
from app.doctype.visit.access_migration import MIGRATION as VISIT_ACCESS_MIGRATION
from app.doctype.admission.access_migration import MIGRATION as ADMISSION_ACCESS_MIGRATION

VISIT_FORM = replace(VISIT_FORM, access_migration=VISIT_ACCESS_MIGRATION)
ADMISSION_FORM = replace(ADMISSION_FORM, access_migration=ADMISSION_ACCESS_MIGRATION)

FORM_DEFINITIONS = {
    form.key: form
    for form in (KANGO_FORM, KAIGO_FORM, SPECIFIED_DISEASE_FORM, VISIT_FORM, ADMISSION_FORM, WAITING_LIST_FORM)
}
FORMS = {key: form.schema for key, form in FORM_DEFINITIONS.items()}
FORM_SLUGS = {form.slug: key for key, form in FORM_DEFINITIONS.items()}
SLUG_OF = {key: form.slug for key, form in FORM_DEFINITIONS.items()}

__all__ = ["FORM_DEFINITIONS", "FORM_SLUGS", "FORMS", "SLUG_OF"]
