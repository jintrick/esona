"""送迎予定表の予定の条件と、日ごとの組み立て。

保存済みの帳票、i-MEDIC、リハ送迎の設定を、呼ぶたびに読む。条件の説明は docs/summary_field_mapping.md の「16. 送迎予定表」。
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from app import importer, rehab_transport, store
from app.doctype.visit.visit import OFFICIAL_CAR
from app.forms.transport_ticket import PUBLIC_CAR


def _saved_floor(values: Mapping[str, Any]) -> str:
    return str(values.get("resident_floor") or "")


def _room_floor(values: Mapping[str, Any]) -> str:
    match = re.match(r"[0-9]", str(values.get("room_name") or ""))
    return f"{match[0]}F" if match else ""


@dataclass(frozen=True)
class TransportRule:
    purpose: str
    form_key: str
    method_field: str
    method_value: str
    date_field: str
    time_field: str
    floor: Callable[[Mapping[str, Any]], str]
    # 出発日と比べる i-MEDIC の日付の列（transport_schedules.sql）と、その呼び名。受診は i-MEDIC に無い。
    imedic_date: str = ""
    imedic_label: str = ""


# 並びは、出発時刻が同じ予定の表示順でもある。リハ送迎は、これらの後に並べる。
RULES: tuple[TransportRule, ...] = (
    TransportRule("受診", "visit", "transport", OFFICIAL_CAR, "visit_date", "departure_time", _saved_floor),
    TransportRule("迎え", "admission", "admission_transport", PUBLIC_CAR,
                  "pickup_departure_date", "pickup_departure_time", _room_floor, "admission_date", "入所日"),
    TransportRule("送り", "admission", "discharge_transport", PUBLIC_CAR,
                  "dropoff_departure_date", "dropoff_departure_time", _room_floor, "discharge_date", "退所日"),
    TransportRule("送り", "discharge_contact", "discharge_transport", PUBLIC_CAR,
                  "dropoff_departure_date", "dropoff_departure_time", _saved_floor, "discharge_date", "退所日"),
)


@dataclass(frozen=True)
class DateMismatch:
    departure_date: dt.date
    imedic_label: str
    imedic_date: dt.date


@dataclass(frozen=True)
class TransportRecord:
    """予定の元の帳票。"""

    form_key: str
    ptid: int
    summary_id: int
    external_record_id: str | None


@dataclass(frozen=True)
class TransportEntry:
    purpose: str
    departure_time: str
    # 利用者の欄の文。帳票の予定では利用者名。
    resident_text: str
    floor: str
    # 元の帳票。帳票の無いリハ送迎は None。
    record: TransportRecord | None = None
    mismatch: DateMismatch | None = None


def _date(value: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value or ""))
    except ValueError:
        return None


def _entry(rule: TransportRule, record: Mapping[str, Any], mismatch: DateMismatch | None = None) -> TransportEntry:
    values = record["field_values"]
    return TransportEntry(
        purpose=rule.purpose, departure_time=str(values.get(rule.time_field) or ""),
        resident_text=str(values.get("resident_name") or ""), floor=rule.floor(values), mismatch=mismatch,
        record=TransportRecord(
            rule.form_key, int(record["ptid"]), int(record["id"]), record.get("external_record_id"),
        ),
    )


def _external_key(record: Mapping[str, Any]) -> tuple[int, str] | None:
    ptid, record_id = record.get("external_record_ptid"), record.get("external_record_id")
    return None if ptid is None or record_id is None else (int(ptid), str(record_id))


def read_days(start: dt.date, day_count: int) -> list[tuple[dt.date, list[TransportEntry]]]:
    """start から day_count 日分の予定。各日は出発時刻の昇順で、時刻が空の予定は末尾。"""
    end = start + dt.timedelta(days=day_count)
    # 値は (規則の順, 同じ時刻・規則の中の順, 予定)
    days: dict[dt.date, list[tuple[int, int, TransportEntry]]] = {
        start + dt.timedelta(days=offset): [] for offset in range(day_count)
    }

    def add(day: dt.date | None, order: int, entry: TransportEntry, position: int) -> None:
        if day in days:
            days[day].append((order, position, entry))

    # 保存済みの出発日が期間内の記録。受診はこれで確定し、入所・退所は予定の ID だけを使う。
    saved_keys: set[tuple[int, str]] = set()
    for order, rule in enumerate(RULES):
        records = store.list_by_date_field(
            rule.form_key, rule.method_field, rule.method_value, rule.date_field, start, end,
        )
        for record in records:
            if not rule.imedic_date:
                add(_date(record["field_values"].get(rule.date_field)), order, _entry(rule, record), int(record["id"]))
            elif (key := _external_key(record)) is not None:
                saved_keys.add(key)

    schedules = importer.fetch_transport_schedules(start, end, sorted(saved_keys))
    records = store.list_by_external_keys(
        sorted({rule.form_key for rule in RULES if rule.imedic_date}), list(schedules),
    )
    # 公用車の退所連絡票がある予定は、表示できない場合も、入所連絡票の送りを表示しない。
    contacted = {
        _external_key(record)
        for rule in RULES if rule.form_key == "discharge_contact"
        for record in records
        if record["form_type"] == rule.form_key and record["field_values"].get(rule.method_field) == rule.method_value
    }
    for order, rule in enumerate(RULES):
        if not rule.imedic_date:
            continue
        for record in records:
            if record["form_type"] != rule.form_key or record["field_values"].get(rule.method_field) != rule.method_value:
                continue
            key = _external_key(record)
            schedule = schedules[key]
            saved = _date(record["field_values"].get(rule.date_field))
            current = schedule[rule.imedic_date]
            if rule.form_key == "admission" and rule.imedic_date == "discharge_date":
                # 長期入所の送りは、出発日が保存されていても、i-MEDIC の退所日が未定なら表示しない。
                if key in contacted or (not schedule["is_short_stay"] and (saved is None or current is None)):
                    continue
            if rule.form_key == "discharge_contact" and (schedule["is_short_stay"] or current is None):
                continue
            if saved is None or current is None or saved == current:
                add(saved or current, order, _entry(rule, record), int(record["id"]))
                continue
            entry = _entry(rule, record, DateMismatch(saved, rule.imedic_label, current))
            add(saved, order, entry, int(record["id"]))
            add(current, order, entry, int(record["id"]))

    _version, rehab_settings = rehab_transport.read_settings()
    for position, setting in enumerate(rehab_settings):
        entry = TransportEntry(
            purpose=setting.purpose, departure_time=setting.departure_time.strftime("%H:%M"),
            resident_text=setting.resident_text or "", floor="",
        )
        for day in days:
            if day.isoweekday() == setting.weekday:
                add(day, len(RULES), entry, position)

    def sort_key(item: tuple[int, int, TransportEntry]) -> tuple[bool, str, int, int]:
        order, position, entry = item
        return (not entry.departure_time, entry.departure_time.zfill(5), order, position)

    return [(day, [entry for *_, entry in sorted(items, key=sort_key)]) for day, items in days.items()]
