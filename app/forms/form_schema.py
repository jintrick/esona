"""帳票の項目データ定義。

JSON Schema / UI Schema の責務分離にならい、項目の型・選択肢・制約を保持する。
参考: https://rjsf-team.github.io/react-jsonschema-form/docs/api-reference/uiSchema/
入力配置と印刷配置は帳票ごとの定義に置く。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


def time_slots(start: str, end: str, step_minutes: int) -> tuple[str, ...]:
    """start から end まで step_minutes 分間隔の時刻（HH:MM）。選べる時刻を限る入力欄に使う。"""
    first = int(start[:2]) * 60 + int(start[3:5])
    last = int(end[:2]) * 60 + int(end[3:5])
    return tuple(f"{minutes // 60:02d}:{minutes % 60:02d}" for minutes in range(first, last + 1, step_minutes))


ALL_DAY_TIME_SLOTS = time_slots("00:00", "23:59", 1)

# 可変行（kind="rows"）の項目キーと、行の欄のキーに使える文字。送信名と誤りのキーを
# `項目キー-行番号-欄のキー` にするため、区切りの "-" を含めない。
_ROW_KEY = re.compile(r"[a-z0-9_]+")
_ROW_ERROR_KEY = re.compile(r"([a-z0-9_]+)-(\d+)-([a-z0-9_]+)")


def row_error_key(name: str, index: int, field_key: str) -> str:
    """可変行の1つの欄を指すキー。誤りのキーと、送信名・画面の id に使う。"""
    return f"{name}-{index}-{field_key}"


def parse_row_error_key(key: str) -> tuple[str, int, str] | None:
    """row_error_key で作ったキーを (項目キー, 行番号, 欄のキー) に分ける。そうでなければ None。"""
    match = _ROW_ERROR_KEY.fullmatch(key)
    return (match[1], int(match[2]), match[3]) if match else None


@dataclass(frozen=True)
class TimeSlotRule:
    """別の項目（選択肢）の値によって、選べる時刻を変える決まり。"""

    field: str                                           # 選べる時刻を決める項目のキー
    slots_by_value: tuple[tuple[str, tuple[str, ...]], ...]   # その項目の値 → 選べる時刻

    @property
    def by_value(self) -> dict[str, tuple[str, ...]]:
        return dict(self.slots_by_value)


@dataclass(frozen=True)
class FieldDefinition:
    key: str
    label: str
    kind: str = "text"
    options: tuple[str, ...] = ()
    maxlen: int | None = None
    unit: str = ""
    suggestions: tuple[str, ...] = ()
    # 別の項目に値があるあいだは入力できなくする（その項目のキー）。
    inactive_when: str = ""
    # inactive_when の項目が、これらの値のときだけ入力できなくする（空なら、何か値があるとき）。
    inactive_values: tuple[str, ...] = ()
    # 複数行の入力欄の最初の行数（0 なら文字数の上限から決める）。指定すると、入れた文章に合わせて高さが伸びる。
    rows: int = 0
    # 時刻（kind="time"）の選べる時刻。指定すると、一覧から選ぶ形になる（`time_slots` で作る）。
    time_slots: tuple[str, ...] = ()
    # 別の項目の値によって選べる時刻を変える（time_slots は、どの値にも当てはまらないときの時刻）。
    time_slot_rule: TimeSlotRule | None = None
    # 入力画面上に出さず、ほかの項目の条件判定などに使う計算値。
    input_visible: bool = True
    # 有効にするチェックを合わせて表示する時刻欄。
    time_toggle_label: str = ""
    # 選択肢に当てはまらないときも、文字で入力できる選択欄。
    allow_custom_choice: bool = False
    # ほかの選択肢と同時に選べない選択肢（「なし」など）。kind="multi" でのみ指定する。
    exclusive_options: tuple[str, ...] = ()
    # 選択値は保持したまま、入力画面で別の文言を表示する。
    option_labels: tuple[tuple[str, str], ...] = ()
    # 可変行（kind="rows"）の1行分の欄。値は、行の辞書（欄のキー → 値）の並びになる。
    row_fields: tuple[FieldDefinition, ...] = ()
    # 指定したチェック項目のうち1つ以上が選択されているとき、計算表示欄に出す文言（(項目キーの組, 文言)）。
    any_checked_text: tuple[tuple[str, ...], str] | None = None

    def __post_init__(self) -> None:
        self._check_row_fields()
        if self.option_labels and self.kind not in {"choice", "multi"}:
            raise ValueError(f"option_labels は kind='choice' または 'multi' でのみ指定できます: {self.key}")
        label_values = [value for value, _label in self.option_labels]
        if len(label_values) != len(set(label_values)):
            raise ValueError(f"option_labels に同じ値が複数あります: {self.key}")
        missing_labels = [value for value in label_values if value not in self.options]
        if missing_labels:
            raise ValueError(
                f"option_labels の値が options にありません: {self.key} ({', '.join(missing_labels)})"
            )
        if not self.exclusive_options:
            return
        if self.kind != "multi":
            raise ValueError(f"exclusive_options は kind='multi' でのみ指定できます: {self.key}")
        missing = [option for option in self.exclusive_options if option not in self.options]
        if missing:
            raise ValueError(
                f"exclusive_options が options にありません: {self.key} ({', '.join(missing)})"
            )

    def _check_row_fields(self) -> None:
        if self.kind != "rows":
            if self.row_fields:
                raise ValueError(f"row_fields は kind='rows' でのみ指定できます: {self.key}")
            return
        if not self.row_fields:
            raise ValueError(f"kind='rows' には row_fields が必要です: {self.key}")
        keys = [item.key for item in self.row_fields]
        for key in (self.key, *keys):
            if not _ROW_KEY.fullmatch(key):
                raise ValueError(f"可変行のキーは英小文字・数字・_ だけにしてください: {self.key}.{key}")
        if len(keys) != len(set(keys)):
            raise ValueError(f"行の欄のキーが重複しています: {self.key}")
        for item in self.row_fields:
            # 行の中の部品は行のコンポーネントが初期化しないので、画面の動きが要る指定は使えない。
            if item.kind in ("rows", "calculated") or item.inactive_when or item.time_slot_rule:
                raise ValueError(f"可変行の中では使えない指定です: {self.key}.{item.key}")

    def row_field(self, key: str) -> FieldDefinition | None:
        return next((item for item in self.row_fields if item.key == key), None)

    def option_label(self, value: str) -> str:
        return dict(self.option_labels).get(value, value)


@dataclass(frozen=True)
class FormSchema:
    key: str
    title: str
    revised: str
    fields: tuple[FieldDefinition, ...]
    all_fields: dict[str, FieldDefinition] = field(init=False, compare=False)

    def __post_init__(self) -> None:
        by_key: dict[str, FieldDefinition] = {}
        for item in self.fields:
            if item.key in by_key:
                raise ValueError(f"項目キーが重複しています: {self.key}.{item.key}")
            by_key[item.key] = item
        object.__setattr__(self, "all_fields", by_key)

    def field_for_error(self, key: str) -> FieldDefinition | None:
        """誤りのキーが指す項目。可変行の欄のキー（`visit-0-room`）は、可変行の項目を返す。"""
        if key in self.all_fields:
            return self.all_fields[key]
        parsed = parse_row_error_key(key)
        if parsed is None:
            return None
        item = self.all_fields.get(parsed[0])
        if item is None or item.row_field(parsed[2]) is None:
            return None
        return item


