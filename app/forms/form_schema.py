"""帳票の項目データ定義。

JSON Schema / UI Schema の責務分離にならい、項目の型・選択肢・制約を保持する。
参考: https://rjsf-team.github.io/react-jsonschema-form/docs/api-reference/uiSchema/
入力配置と印刷配置は帳票ごとの定義に置く。
"""

from __future__ import annotations

from dataclasses import dataclass, field


def time_slots(start: str, end: str, step_minutes: int) -> tuple[str, ...]:
    """start から end まで step_minutes 分間隔の時刻（HH:MM）。選べる時刻を限る入力欄に使う。"""
    first = int(start[:2]) * 60 + int(start[3:5])
    last = int(end[:2]) * 60 + int(end[3:5])
    return tuple(f"{minutes // 60:02d}:{minutes % 60:02d}" for minutes in range(first, last + 1, step_minutes))


ALL_DAY_TIME_SLOTS = time_slots("00:00", "23:59", 1)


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

    def __post_init__(self) -> None:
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


