"""行を追加・削除できる入力欄に渡すデータ（docs/ui-guidelines.md 6.11）。

画面の部品は `ui.form_rows`（app/templates/_ui.html）と app/static/js/form-rows.js。
送信された値の読み取り・検証・保存は、使う側が書く。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

# 追加用の空の行の番号。form-rows.js が、行を足すときに実際の番号へ置き換える。
_BLANK_INDEX = "__index__"


@dataclass(frozen=True)
class FormRow:
    """1行分の値と誤り。キーは欄のキー（番号を付ける前のもの）。"""

    values: Mapping[str, Any] = field(default_factory=dict)
    errors: Mapping[str, Sequence[str]] = field(default_factory=dict)


class RowField:
    """欄の定義のキーだけを、行の番号を付けたもの（`名前-番号-欄のキー`）に替えて見せる。"""

    def __init__(self, definition: Any, key: str, value: Any, errors: Sequence[str]) -> None:
        self.definition = definition
        self.key = key
        self.value = value
        self.errors = errors

    def __getattr__(self, name: str) -> Any:
        return getattr(self.definition, name)


@dataclass(frozen=True)
class FormRows:
    """`ui.form_rows` に渡すもの。

    name は項目名の先頭に付く。英小文字・数字・`_` だけを使い、同じ画面の中で重ならないこと（検査はしない）。
    fields は `FieldDefinition` か `InputField` の並び。rows が空なら、行は出ず追加ボタンだけになる。
    """

    name: str
    fields: Sequence[Any]
    rows: Sequence[FormRow] = ()
    # 行に持たせる hidden の欄のキー。値は FormRow の values から取る。
    hidden_keys: tuple[str, ...] = ()
    # 行を並べ替える「上へ」「下へ」を置く。
    movable: bool = False
    # 削除した行を戻す手段を、削除の知らせで使う側に渡す。
    restorable: bool = False

    def _row(self, index: int | str, row: FormRow) -> dict[str, Any]:
        key = f"{self.name}-{index}"
        return {
            "key": key,
            "movable": self.movable,
            "hidden": [(f"{key}-{name}", row.values.get(name)) for name in self.hidden_keys],
            "fields": [
                RowField(item, f"{key}-{item.key}", row.values.get(item.key), row.errors.get(item.key, ()))
                for item in self.fields
            ],
        }

    @property
    def numbered(self) -> list[dict[str, Any]]:
        return [self._row(index, row) for index, row in enumerate(self.rows)]

    @property
    def blank(self) -> dict[str, Any]:
        return self._row(_BLANK_INDEX, FormRow())
