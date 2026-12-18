"""入所SSカレンダーで管理する待機者の帳票定義。"""

from app.forms.definition import FormDefinition, FormHooks
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section
from app.importer import WaitingListImportKey, fetch_waiting_list_import


FIELDS = (
    FieldDefinition("resident_id", "ID", "calculated"),
    FieldDefinition("resident_name", "氏名", "calculated"),
    FieldDefinition("admission_category", "区分", "calculated"),
    FieldDefinition("notes", "備考", "textarea", rows=2),
)

SCHEMA = FormSchema("waiting_list", "待機者", "2026-12-01", FIELDS)

INPUT_SECTIONS = (
    Section("", (
        Group(
            "利用者",
            (Control("resident_id"), Control("resident_name"), Control("admission_category")),
            header=True,
            key="resident",
        ),
        Group("備考", (Control("notes"),), key="notes"),
    ), key="fields"),
)


def _copy_message(values):
    category = values.get("admission_category") or ""
    resident_id = values.get("resident_id") or ""
    resident_name = values.get("resident_name") or ""
    notes = values.get("notes") or ""
    return (
        f"入所連絡:[{category}・待機]\n"
        f"[ID]{resident_id}\n"
        f"[氏名]{resident_name}\n"
        f"[備考]{notes}"
    )


FORM = FormDefinition(
    schema=SCHEMA,
    slug="waiting_list",
    show_in_dashboard=False,
    show_in_resident=False,
    printable=False,
    calendar_only_creation=True,
    input_sections=INPUT_SECTIONS,
    print_sections=(),
    show_resident_basic=False,
    fetch_import=fetch_waiting_list_import,
    source_keys={
        "resident_id": WaitingListImportKey.RESIDENT_ID,
        "resident_name": WaitingListImportKey.RESIDENT_NAME,
        "admission_category": WaitingListImportKey.CATEGORY,
    },
    hooks=FormHooks(copy_message=_copy_message),
    copy_message_title="掲示板に貼る連絡文",
    copy_message_note="保存済みの内容から作成した連絡文です。",
    copy_message_byte_limit=400,
)
