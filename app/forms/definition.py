"""Shared types for saved forms and their optional business hooks."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Literal

from app.forms.form_schema import FormSchema, row_error_key
from app.forms.errors import FormErrors
from app.forms.access_migration import AccessMigration
from app.forms.input_layout import Section
from app.forms.print_layout import PrintDocument, PrintForm, PrintNode, PrintPart
from app.forms.printing import (
    expand_rows, format_callout_value, format_header_value, render_print_part,
)

if TYPE_CHECKING:
    from app.forms.saved_form_copy import SavedFormCopy


@dataclass(frozen=True)
class CopyMessageView:
    message: str | None = None
    notice: str | None = None


@dataclass(frozen=True)
class FormHooks:
    initialize: Callable[[dict[str, Any], dict[str, str], dict[str, Any] | None], None] | None = None
    # 保存データ・外部取り込みを含めて常に成り立つべき検証（日付の整合など）。
    validate: Callable[[dict[str, Any]], FormErrors | dict[str, str]] | None = None
    # 入力画面からの登録・更新時だけ適用する検証（過去の外部取り込みでは断らない）。
    validate_input: Callable[[dict[str, Any]], FormErrors | dict[str, str]] | None = None
    # 送信値の整形。画面表示や既存の帳票値ではなく、新規・更新の保存入力に適用する。
    prepare_input: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    prepare_external_input: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None
    prepare_values: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    input_context: Callable[[], dict[str, Any]] | None = None
    # 入力値から、現在利用できない項目のキーを返す。
    inactive_fields: Callable[[dict[str, Any]], set[str]] | None = None
    # 入力値から、multi/choice 項目のうち操作できない選択肢（項目キー -> 選択肢の集合）を返す。
    disabled_options: Callable[[dict[str, Any]], dict[str, set[str]]] | None = None
    # 印刷テンプレートで使う、項目値から組み立てた表示値（キー → 値）。
    print_extras: Callable[[dict[str, Any]], dict[str, str]] | None = None
    dialog_title: Callable[[dict[str, Any]], str] | None = None
    # 保存済みの値から、職員がコピーして使う連絡文などを組み立てる。
    copy_message: Callable[[dict[str, Any]], str] | None = None
    # 保存状態や外部予定の状態に応じて、コピー領域の表示内容を決める。
    copy_message_view: Callable[[dict[str, Any], dict[str, Any], bool], CopyMessageView] | None = None


@dataclass(frozen=True)
class ExternalRecordGuidance:
    key: str
    label: str
    message: str


@dataclass(frozen=True)
class FormDefinition:
    schema: FormSchema
    slug: str = ""
    # ホームの項目の一覧（app/home_items.py）に含める。どのグループに表示するかはグループの設定で決める。
    show_in_dashboard: bool = True
    show_in_resident: bool = True
    printable: bool = True
    calendar_only_creation: bool = False
    print_title: str = ""
    print_title_field: str = ""
    print_callout_field: str = ""
    copy_message_title: str = ""
    copy_message_note: str = ""
    copy_message_byte_limit: int | None = None
    input_sections: tuple[Section, ...] | None = None
    wizard: bool = False
    wizard_review_fields: tuple[str, ...] = ()
    print_sections: tuple[PrintPart, ...] | None = None
    print_structure: tuple[PrintNode, ...] = ()
    print_document_identifier: str = ""
    print_complete_structure: bool = False
    # 値が無い項目について、記録の状態（dd[data-print-role="state"]）と参考値（dd[data-print-role="reference"]）を
    # 印刷に出すかどうか。取り込み元と記録日の注記は本設定によらず全帳票で印刷しない（ADR 0025）。
    print_empty_source_status: bool = True
    source_keys: dict[str, str] = field(default_factory=dict)
    # 以前の保存形式で項目がなければ、保存時の基本情報にある同じ値を使う。
    snapshot_basic_fallbacks: dict[str, str] = field(default_factory=dict)
    carry_overrides: dict[str, str] = field(default_factory=dict)
    hooks: FormHooks = field(default_factory=FormHooks)
    show_diseases: bool = False
    # 退所時情報提供書の既存定義との互換用。共通印刷は部品で指定する。
    show_keyperson: bool = False
    show_writer: bool = False
    show_resident_basic: bool = True
    input_note: str = ""
    input_scripts: tuple[str, ...] = ()
    # 全画面の入力画面のテンプレート。帳票専用の部品を足すときは、form.html を継承したものを指定する。
    input_template: str = "form.html"
    print_stylesheets: tuple[str, ...] = ()
    current_basic_fields: tuple[str, ...] = ()
    fetch_import: Callable[[int], Any] | None = None
    # Date-backed event forms resolve their event date, then fetch values valid on that date.
    fetch_import_event_date: Callable[[int], dt.date | None] | None = None
    fetch_import_at_date: Callable[[int, dt.date | None, dt.date], Any] | None = None
    # 予定など、利用者以外の識別子で外部データを読み込む帳票用。
    fetch_external_import: Callable[[int, str], Any] | None = None
    # 移行で多くの予定をまとめて読むときに使う。キーは (利用者ID, 外部の記録ID)。
    fetch_external_imports: Callable[[list[tuple[int, str]]], dict[tuple[int, str], Any]] | None = None
    fetch_external_state: Callable[[int, str], dict[str, Any]] | None = None
    external_record_guidance: tuple[ExternalRecordGuidance, ...] = ()
    access_migration: AccessMigration | None = None
    # 新規作成のときに、ほかの帳票の最新の保存済みの記録から写す項目の宣言。
    saved_form_copy: SavedFormCopy | None = None
    # 記録の対象。利用者ごとの帳票は "resident"、フロアと日付ごとの帳票は "floor_day"（ADR 0022）。
    subject: Literal["resident", "floor_day"] = "resident"
    # フロアと日付の帳票の取り込み。引数は フロア名・そのフロアとして数える病棟名・日付。
    fetch_floor_day_import: Callable[[str, tuple[str, ...], dt.date], Any] | None = None
    # フロアと日付の帳票の新規作成だけに入る初期値（i-MEDIC の取り込み値ではない。保存されるが出どころは記録しない）。
    fetch_floor_day_defaults: Callable[[tuple[str, ...], dt.date], dict[str, Any]] | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.schema, name)

    @property
    def created_from_calendar(self) -> bool:
        """カレンダーからだけ作る帳票か（入所連絡票・入所待機者・退所連絡票）。

        真なら、カレンダー以外（ダッシュボード・一覧・全画面）に作る操作や作る入口を出さない。
        保存済みの記録の表示・印刷・修正は、どの帳票でも同じに出す。
        """
        return self.calendar_only_creation or self.fetch_external_import is not None

    def initialize(self, values: dict[str, Any], origin: dict[str, str], operator: dict[str, Any] | None) -> None:
        if self.hooks.initialize is not None:
            self.hooks.initialize(values, origin, operator)

    def validate(self, values: dict[str, Any], *, include_input: bool = True) -> FormErrors:
        errors = FormErrors()
        if self.hooks.validate is not None:
            errors.extend(_as_form_errors(self.hooks.validate(values)))
        if include_input:
            for item in self.schema.fields:
                if item.kind == "multi":
                    _check_exclusive(errors, item.key, item, values.get(item.key))
                elif item.kind == "rows":
                    for index, row in enumerate(values.get(item.key) or ()):
                        for sub in item.row_fields:
                            if sub.kind == "multi":
                                _check_exclusive(errors, row_error_key(item.key, index, sub.key), sub, row.get(sub.key))
            if self.hooks.validate_input is not None:
                errors.extend(_as_form_errors(self.hooks.validate_input(values)))
        for key in errors.field_errors:
            if self.schema.field_for_error(key) is None:
                raise ValueError(f"検証エラーが存在しない項目を参照しています: {self.key}.{key}")
        return errors


    def prepare_values(self, values: dict[str, Any]) -> dict[str, Any]:
        if self.hooks.prepare_values is None:
            return values
        return self.hooks.prepare_values(values)

    def prepare_input(self, values: dict[str, Any]) -> dict[str, Any]:
        if self.hooks.prepare_input is None:
            return values
        return self.hooks.prepare_input(values)

    def prepare_external_input(
        self, values: dict[str, Any], external_state: dict[str, Any],
    ) -> dict[str, Any]:
        if self.hooks.prepare_external_input is None:
            return values
        return self.hooks.prepare_external_input(values, external_state)

    def build_copy_message_view(
        self, values: dict[str, Any], external_state: dict[str, Any], *, has_saved_record: bool,
    ) -> CopyMessageView:
        prepared_values = self.prepare_values(dict(values))
        if self.hooks.copy_message_view is not None:
            return self.hooks.copy_message_view(prepared_values, external_state, has_saved_record)
        if not has_saved_record or self.hooks.copy_message is None:
            return CopyMessageView()
        return CopyMessageView(message=self.hooks.copy_message(prepared_values))

    def input_context(self) -> dict[str, Any]:
        if self.hooks.input_context is None:
            return {}
        return self.hooks.input_context()

    def inactive_fields(self, values: dict[str, Any]) -> set[str]:
        if self.hooks.inactive_fields is None:
            return set()
        return self.hooks.inactive_fields(values)

    def disabled_options(self, values: dict[str, Any]) -> dict[str, set[str]]:
        if self.hooks.disabled_options is None:
            return {}
        return self.hooks.disabled_options(values)

    def apply_source_display_policy(self, provenance: dict[str, dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
        """取り込み元の宣言を、画面と印刷で使う補足表示に適用する（ADR 0011）。"""
        from app.importer import DATED_SOURCE_KEYS

        return {
            key: {**item, "show_source_text": self.source_keys.get(key) in DATED_SOURCE_KEYS}
            for key, item in (provenance or {}).items()
        }

    def build_print_document(self, form: PrintForm, values: dict[str, Any],
                             provenance: dict[str, dict[str, Any]] | None = None,
                             print_context: dict[str, Any] | None = None) -> PrintDocument:
        print_provenance = self.apply_source_display_policy(provenance) if self.print_empty_source_status else None
        print_values = dict(values)
        external_values = {}
        if form.sections:
            from app.forms.printing import resident_print_context
            external_values.update(resident_print_context({}, [], lambda disease: ""))
        external_values.update(print_context or {})
        if self.hooks.print_extras is not None:
            external_values.update(self.hooks.print_extras(values))
        print_values.update(external_values)
        if form.sections:
            print_values["_print_external_keys"] = set(external_values)

        row_values: dict[str, Any] = {}
        structure = expand_rows(self.print_structure, self.schema.all_fields, values, row_values)
        print_values.update(row_values)

        def visible_nodes(nodes: tuple[PrintNode, ...]) -> tuple[PrintNode, ...]:
            return tuple(
                replace(node, children=visible_nodes(node.children))
                for node in nodes
                if node.when is None or node.when(values)
            )

        header_value = format_header_value(form, values)
        callout_value = format_callout_value(form, values)
        parts = tuple(
            render_print_part(part, form.all_fields, print_values, print_provenance or {})
            for part in form.sections
        )
        return PrintDocument(
            parts=parts,
            structure=visible_nodes(structure),
            values=print_values,
            identifier=self.print_document_identifier,
            complete_structure=self.print_complete_structure,
            header_value=header_value,
            callout_value=callout_value,
        )


def _check_exclusive(errors: FormErrors, key: str, item: Any, value: Any) -> None:
    if not item.exclusive_options:
        return
    picked = list(dict.fromkeys(value or ()))
    conflicting = [option for option in picked if option in item.exclusive_options]
    if conflicting and len(picked) > 1:
        errors.add_error(key, f"「{'」「'.join(conflicting)}」とほかの選択肢は同時に選べません。")


def _as_form_errors(result: FormErrors | dict[str, str]) -> FormErrors:
    return result if isinstance(result, FormErrors) else FormErrors.from_mapping(result)
