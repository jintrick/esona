"""描いた HTML の入力欄の値を読む。

BeautifulSoup はブラウザの「フォームの値」を計算しないので、その規則だけをここに置く。
欄の選択は各テストが CSS セレクタで行う。
"""
from __future__ import annotations

from bs4 import Tag

_NOT_VALUE_INPUT_TYPES = {"submit", "button", "reset", "image"}


def has_no_print_hidden_attribute(node: Tag) -> bool:
    """要素と祖先の data-print-hidden 属性だけを確認する。"""
    return all(current.get("data-print-hidden") != "true"
               for current in (node, *node.parents) if isinstance(current, Tag))


def _is_disabled_option(option: Tag) -> bool:
    group = option.find_parent("optgroup")
    return option.has_attr("disabled") or (group is not None and group.has_attr("disabled"))


def _option_value(option: Tag) -> str:
    if option.has_attr("value"):
        return option["value"]
    return " ".join(option.get_text().split())


def _select_values(select: Tag) -> list[str]:
    options = select.find_all("option")
    selected = [option for option in options if option.has_attr("selected")]
    if not selected and not select.has_attr("multiple"):
        # selected が無い単一選択は、ブラウザと同じく最初の disabled でない option が選ばれる
        selected = [option for option in options if not _is_disabled_option(option)][:1]
    return [_option_value(option) for option in selected]


def _input_type(control: Tag) -> str:
    return (control.get("type") or "text").lower()


def control_value(control: Tag) -> str:
    """1つの入力欄そのものの値。radio・checkbox の checked は見ない（`field_values` が扱う）。"""
    if control.name == "textarea":
        # HTML は開始タグ直後の改行1つを値に含めない
        return control.get_text().removeprefix("\n")
    if control.name == "select":
        values = _select_values(control)
        return values[0] if values else ""
    return control.get("value", "")


def field_values(root: Tag, name: str) -> list[str]:
    """`root` の中で、その name の入力欄が送る値を文書順に並べる。

    画面に出ている値を読むため、disabled の欄も除かない。
    """
    values: list[str] = []
    for control in _controls(root, name):
        if control.name == "select":
            values.extend(_select_values(control))
        elif control.name == "input" and _input_type(control) in {"radio", "checkbox"}:
            if control.has_attr("checked"):
                values.append(control.get("value", "on"))
        else:
            values.append(control_value(control))
    return values


def field_value(root: Tag, name: str) -> str | None:
    """その name の欄の値1つ。欄が無ければ None、何も選ばれていなければ ""。

    値が2つ以上ある場合は、どの欄を読むか曖昧なので失敗させる（`root` を狭めて呼ぶ）。
    """
    if not _controls(root, name):
        return None
    values = field_values(root, name)
    assert len(values) <= 1, f'name="{name}" の値が複数あります: {values}'
    return values[0] if values else ""


def _controls(root: Tag, name: str) -> list[Tag]:
    return [
        control for control in root.find_all(["input", "textarea", "select"], attrs={"name": name})
        if not (control.name == "input" and _input_type(control) in _NOT_VALUE_INPUT_TYPES)
    ]
