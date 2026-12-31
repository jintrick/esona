"""利用者一覧で切り替えられる対象と、その予定の読み取り方法。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app import importer, nursing_care_schedule, resident_picker
from app.calendars import japan_today


@dataclass(frozen=True)
class Target:
    key: str
    label: str
    all_value: str
    floor_choices: bool = False
    extra_group_factory: Callable[[Target], resident_picker.ExtraGroup] | None = None
    service_codes: tuple[str, ...] = ()


def _weekday_group(target: Target) -> resident_picker.ExtraGroup:
    """当月の予定から「すべて」と曜日別の選択肢を作る。"""
    weekdays = importer.fetch_service_weekdays(japan_today().replace(day=1), target.service_codes)
    return resident_picker.ExtraGroup(target.label, (
        resident_picker.ExtraOption(target.key, "すべて", frozenset(ptid for ptid, _day in weekdays)),
        *(
            resident_picker.ExtraOption(
                f"{target.key}-{weekday}", nursing_care_schedule.WEEKDAYS[weekday],
                frozenset(ptid for ptid, day in weekdays if day == weekday),
            )
            for weekday in range(1, 7)
        ),
    ))


TARGETS = (
    Target("residents", "入所", "", floor_choices=True),
    Target("daycare", "デイケア", "daycare", extra_group_factory=_weekday_group,
           service_codes=importer.DAYCARE_SERVICE_CODES),
    Target("visit", "訪問", "visit", extra_group_factory=_weekday_group,
           service_codes=importer.HOME_VISIT_SERVICE_CODES),
)
TARGET_KEYS = frozenset(target.key for target in TARGETS)


@dataclass(frozen=True)
class PickerSelection:
    floor_target: Target | None
    extra_groups: tuple[resident_picker.ExtraGroup, ...]
    fallback_value: str


def selected_targets(keys: frozenset[str] | set[str] | tuple[str, ...] | None) -> tuple[Target, ...]:
    """有効なキーだけを定義順で返す。未選択や未知キーだけなら全対象を返す。"""
    if not keys:
        return TARGETS
    selected = tuple(target for target in TARGETS if target.key in keys)
    return selected or TARGETS


def picker_selection(keys: frozenset[str] | set[str] | tuple[str, ...] | None) -> PickerSelection:
    """設定キーを、フロア選択と対象ごとの選択肢へ変換する。"""
    selected = selected_targets(keys)
    floor_target = next((target for target in selected if target.floor_choices), None)
    extra_groups = tuple(
        target.extra_group_factory(target)
        for target in selected if target.extra_group_factory is not None
    )
    return PickerSelection(floor_target, extra_groups, selected[0].all_value)
