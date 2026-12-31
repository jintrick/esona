"""利用者一覧で切り替えられる対象と、その予定の読み取り方法。"""
from __future__ import annotations

from dataclasses import dataclass

from app import importer, nursing_care_schedule, resident_picker
from app.calendars import japan_today


@dataclass(frozen=True)
class Target:
    key: str
    label: str
    service_codes: tuple[str, ...] = ()


TARGETS = (
    Target("residents", "入所"),
    Target("daycare", "デイケア", importer.DAYCARE_SERVICE_CODES),
    Target("visit", "訪問", importer.HOME_VISIT_SERVICE_CODES),
)
TARGET_KEYS = frozenset(target.key for target in TARGETS)


def selected_targets(keys: frozenset[str] | set[str] | tuple[str, ...] | None) -> tuple[Target, ...]:
    """有効なキーだけを定義順で返す。未選択や未知キーだけなら全対象を返す。"""
    if not keys:
        return TARGETS
    selected = tuple(target for target in TARGETS if target.key in keys)
    return selected or TARGETS


def weekday_group(target: Target) -> resident_picker.ExtraGroup:
    """対象の当月予定から「すべて」と曜日別の選択肢を作る。"""
    weekdays = importer.fetch_service_weekdays(
        japan_today().replace(day=1), target.service_codes,
    )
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
