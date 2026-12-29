"""体重推移表の一覧の行と、1人のカード（履歴・期間・グラフ）を作る（docs/summary_field_mapping.md 15章）。

値の読み取りは app/importer.py（fetch_body_measurements・fetch_weight_history）が行う。ここは計算と表示用の値だけを作る。
計算は旧 Excel（legacy/excel/体重推移アプリ/weight_monthly_app_v4.html）に合わせる:
  - 体重・前回との差は小数第1位まで（四捨五入）。差の計算は、丸めた体重どうしで行う。
  - 増加には「+」を付ける。
  - BMI は小数第2位まで。体重と身長が両方あるときだけ出す。
  - 差がプラスなら rise、マイナスなら fall とする（色の区別は CSS と data 属性で行う）。旧 Excel と異なり、1kg 未満の差も区別する。
"""
from __future__ import annotations

import calendar
import datetime as dt
import math
from collections.abc import Mapping, Sequence
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Any

ONE_PLACE = Decimal("0.1")
TWO_PLACES = Decimal("0.01")

# 期間: 1か月は最新の測定日から30日前まで（旧アプリと同じ31日間）。3・6・12か月は最新の測定の月を含む月の初めから。
PERIODS: tuple[tuple[str, str], ...] = (("1m", "1か月"), ("3m", "3か月"), ("6m", "6か月"), ("1y", "1年"), ("all", "全期間"))
MONTHS = {"3m": 3, "6m": 6, "1y": 12}

# グラフの座標系（旧アプリと同じ。viewBox の幅・高さと余白）
CHART_W, CHART_H = 520, 180
PAD_L, PAD_R, PAD_T, PAD_B = 50, 18, 18, 40


def _round(value: Decimal, unit: Decimal) -> Decimal:
    return value.quantize(unit, rounding=ROUND_HALF_UP)


def round_weight(weight: Decimal) -> Decimal:
    """体重を小数第1位へ四捨五入する（体重推移表の表示と同じ丸め）。"""
    return _round(weight, ONE_PLACE)


def _change(diff: Decimal | None) -> str:
    if not diff:
        return ""
    return "rise" if diff > 0 else "fall"


def _diff_text(diff: Decimal | None) -> str:
    if diff is None:
        return ""
    return f"+{diff}" if diff > 0 else str(diff)


def _bmi(weight_1: Decimal | None, height: Decimal | None) -> Decimal | None:
    """丸めた体重と身長から BMI を出す。どちらか無ければ None。"""
    if weight_1 is None or not height:
        return None
    return _round(weight_1 / ((height / Decimal(100)) ** 2), TWO_PLACES)


def _room_bed(person: Mapping[str, Any]) -> str:
    room = person.get("room") or ""
    bed = person.get("bed") or ""
    return f"{room}-{bed}" if bed else room


def _one_month_before(today: dt.date) -> dt.date:
    """1か月前の同じ日。同じ日が無い月は、その月の末日（3/31 → 2/28、うるう年は 2/29）。"""
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return dt.date(year, month, min(today.day, calendar.monthrange(year, month)[1]))


def is_stale(measured_on: str, today: dt.date) -> bool:
    """測定日が1か月以上前（1か月前の同じ日を含む）なら True。測定日が無ければ False。"""
    if not measured_on:
        return False
    return dt.date.fromisoformat(measured_on) <= _one_month_before(today)


def build_rows(people: Sequence[Mapping[str, Any]], measurements: Mapping[int, Mapping[str, Any]],
               today: dt.date) -> list[dict[str, Any]]:
    """名簿の全員を1人1行で返す。在所中の人が先、退所した人が後。

    在所中の人の中は前回との差の大きさの大きい順（同じ大きさは受け取った順、差が出せない人は最後に受け取った順）。
    退所した人は測定が渡されない前提で、測定の欄は空にする（体重は一覧では読まない）。退所した人の中は受け取った順。
    measurements は fetch_body_measurements の結果（在所中の人の分だけ渡す）。測定が無い人も行は出し、測定の欄は空にする。
    today は画面を開いた日（測定が1か月以上前かどうかの判定に使う）。
    diff_size は並べ替えの値（差の絶対値）。表示の diff は符号付きのまま。
    """
    rows: list[dict[str, Any]] = []
    for person in people:
        measured = measurements.get(person["ptid"], {})
        weight = measured.get("weight")
        previous = measured.get("previous_weight")
        height = measured.get("height")

        weight_1 = _round(weight, ONE_PLACE) if weight is not None else None
        previous_1 = _round(previous, ONE_PLACE) if previous is not None else None
        diff = weight_1 - previous_1 if weight_1 is not None and previous_1 is not None else None
        bmi = _bmi(weight_1, height)

        rows.append({
            "ptid": person["ptid"],
            "in_residence": bool(person["in_residence"]),
            "discharge_date": person.get("discharge_date") or "",
            "resident_number": person.get("resident_number") or "",
            "name": person.get("name") or "",
            "kana": person.get("kana") or "",
            "ward": person.get("ward_name") or "",
            "room_bed": _room_bed(person),
            "sex": person.get("sex") or "",
            "weight": str(weight_1) if weight_1 is not None else "",
            "weight_date": measured.get("weight_date") or "",
            "stale": is_stale(measured.get("weight_date") or "", today),
            "diff": _diff_text(diff),
            "diff_size": str(abs(diff)) if diff is not None else "",
            "change": _change(diff),
            "bmi": str(bmi) if bmi is not None else "",
        })
    # 在所中を先に。在所中の中は差の大きさの大きい順（差が出せない人は最後）。
    # Python の sort は安定なので、同じ大きさや差なし、退所した人の中は受け取った順を保つ。
    rows.sort(key=lambda r: (not r["in_residence"], r["diff_size"] == "",
                             -Decimal(r["diff_size"]) if r["diff_size"] else Decimal(0)))
    return rows


def room_bed(person: Mapping[str, Any]) -> str:
    """カードの見出しに出す居室（例: 201-1）。無ければ空。"""
    return _room_bed(person)


def _period_start(latest: dt.date, key: str) -> dt.date | None:
    """期間の最初の日。全期間は None（すべて含む）。"""
    if key == "all":
        return None
    if key == "1m":
        return latest - dt.timedelta(days=30)
    months = MONTHS[key]
    index = latest.year * 12 + (latest.month - 1) - (months - 1)
    return dt.date(index // 12, index % 12 + 1, 1)


def _entries(history: Sequence[Mapping[str, Any]], height: Decimal | None) -> list[dict[str, Any]]:
    """全記録を、前回との差まで含めて古い順に並べる。期間で切る前の全体で前回を決める。"""
    entries: list[dict[str, Any]] = []
    for index, record in enumerate(history):
        weight = _round(record["weight"], ONE_PLACE)
        previous = history[index - 1] if index > 0 else None
        previous_weight = _round(previous["weight"], ONE_PLACE) if previous is not None else None
        diff = weight - previous_weight if previous_weight is not None else None
        entries.append({
            "date": dt.date.fromisoformat(record["date"]),
            "weight": weight,
            "previous_date": previous["date"] if previous is not None else "",
            "previous_weight": previous_weight,
            "diff": diff,
            "change": _change(diff),
            "bmi": _bmi(weight, height),
        })
    return entries


def _row(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "date": entry["date"].isoformat(),
        "weight": str(entry["weight"]),
        "previous_date": entry["previous_date"],
        "previous_weight": str(entry["previous_weight"]) if entry["previous_weight"] is not None else "",
        "diff": _diff_text(entry["diff"]),
        "change": entry["change"],
        "bmi": str(entry["bmi"]) if entry["bmi"] is not None else "",
    }


def _axis(values: Sequence[Decimal], base: Decimal) -> tuple[Decimal, Decimal]:
    """縦軸の下限と上限。基準（期間の最後の体重の10kg切り下げ）の上下10kg を基本に、はみ出す値があれば10kg単位で広げる。"""
    low = min(base - 10, (min(values) / 10).to_integral_value(rounding=ROUND_FLOOR) * 10)
    high = max(base + 10, math.ceil(max(values) / 10) * Decimal(10))
    return Decimal(low), Decimal(high)


def _labels(key: str, dates: Sequence[dt.date]) -> list[str]:
    """横軸の日付。点ごとに出す所と、月・年の変わり目だけ出す所を、期間の種類で分ける。"""
    labels: list[str] = []
    for index, day in enumerate(dates):
        before = dates[index - 1] if index > 0 else None
        if key in ("1m", "3m"):
            labels.append(f"{day.month}/{day.day}")
        elif key in ("6m", "1y"):
            changed = before is None or (before.year, before.month) != (day.year, day.month)
            labels.append(f"{day.month}月" if changed else "")
        else:
            changed = before is None or before.year != day.year
            labels.append(f"{day.year}/{day.month}" if changed else "")
    return labels


def _chart(key: str, period: Sequence[Mapping[str, Any]], latest: dt.date) -> dict[str, Any] | None:
    if not period:
        return None
    weights = [entry["weight"] for entry in period]
    base = (period[-1]["weight"] / 10).to_integral_value(rounding=ROUND_FLOOR) * 10
    low, high = _axis(weights, base)
    span = Decimal(CHART_H - PAD_T - PAD_B)
    width = CHART_W - PAD_L - PAD_R

    def x(index: int) -> float:
        if len(period) == 1:
            return PAD_L + width / 2
        return PAD_L + index * width / (len(period) - 1)

    def y(value: Decimal) -> float:
        return PAD_T + float((high - value) / (high - low) * span)

    labels = _labels(key, [entry["date"] for entry in period])
    points = []
    for index, entry in enumerate(period):
        day = entry["date"]
        points.append({
            "x": round(x(index), 1),
            "y": round(y(entry["weight"]), 1),
            "title": f"{day.year}/{day.month}/{day.day} {entry['weight']:.1f} kg",
            "selected": (day.year, day.month) == (latest.year, latest.month),
            "label": labels[index],
        })
    return {
        "width": CHART_W,
        "height": CHART_H,
        "axis_left": PAD_L,
        "axis_bottom": CHART_H - PAD_B,
        "axis_right": CHART_W - PAD_R,
        "axis_top": PAD_T,
        "top_value": f"{high:.1f}", "top_y": round(y(high), 1),
        "base_value": f"{base:.1f}", "base_y": round(y(base), 1),
        "bottom_value": f"{low:.1f}", "bottom_y": round(y(low), 1),
        "polyline": " ".join(f"{p['x']},{p['y']}" for p in points),
        "points": points,
    }


def is_latest_stale(person: Mapping[str, Any], latest: Mapping[str, Any] | None, today: dt.date) -> bool:
    """カードと印刷で、最新の測定に「1か月以上前」の札を付けるか。在所中の人だけが対象。"""
    return bool(person["in_residence"] and latest is not None and is_stale(latest["date"], today))


def build_card(history: Sequence[Mapping[str, Any]], height: Decimal | None) -> dict[str, Any]:
    """1人分のカード。history は fetch_weight_history の結果（測定日の古い順）、height は最新の身長。

    返す値:
      latest  : 最新の測定の行（期間によらない）。記録が無ければ None。
      ranges  : 期間の切り替えの選択肢（value・label）。
      periods : 期間ごとの {key, label, rows（新しい順）, chart（点が無ければ None）}。
    """
    entries = _entries(history, height)
    if not entries:
        return {"latest": None, "ranges": [{"value": k, "label": v} for k, v in PERIODS], "periods": [
            {"key": k, "label": v, "rows": [], "chart": None} for k, v in PERIODS]}
    latest = entries[-1]["date"]
    periods = []
    for key, label in PERIODS:
        start = _period_start(latest, key)
        period = [entry for entry in entries if start is None or entry["date"] >= start]
        periods.append({
            "key": key,
            "label": label,
            "rows": [_row(entry) for entry in reversed(period)],
            "chart": _chart(key, period, latest),
        })
    return {
        "latest": _row(entries[-1]),
        "ranges": [{"value": k, "label": v} for k, v in PERIODS],
        "periods": periods,
    }


PERIOD_KEYS: tuple[str, ...] = tuple(key for key, _ in PERIODS)
PRINT_KINDS: tuple[str, ...] = ("individual", "all", "summary")


def print_cards(people: Sequence[Mapping[str, Any]], histories: Mapping[int, Sequence[Mapping[str, Any]]],
                heights: Mapping[int, Decimal | None], *, period: str, today: dt.date) -> list[dict[str, Any]]:
    """印刷用のカードを、渡された順に利用者ごとに作る（ポップアップのカードと同じ build_card の結果を使う）。

    people    : 印刷する利用者（fetch_resident_directory の行）。渡された順に並ぶ。
    histories : fetch_weight_histories の結果。記録の無い利用者はキーが無い。
    heights   : 最新の身長（fetch_body_measurements の height）。
    period    : 選んだ期間（PERIOD_KEYS のどれか）。
    返す値: ptid・利用者ID（resident_number）・氏名（name）・居室（room）・ベッド（bed）・在所中か（in_residence）・
    1か月以上前か（stale）・最新（latest）・期間の切り替えの選択肢（ranges）・選んだ期間（period: rows・chart）。
    """
    cards: list[dict[str, Any]] = []
    for person in people:
        ptid = person["ptid"]
        card = build_card(histories.get(ptid, []), heights.get(ptid))
        latest = card["latest"]
        selected = next(p for p in card["periods"] if p["key"] == period)
        rows = selected["rows"]
        cards.append({
            "ptid": ptid,
            "resident_number": person.get("resident_number") or "",
            "name": person.get("name") or "",
            "room": person.get("room") or "",
            "bed": person.get("bed") or "",
            "in_residence": bool(person["in_residence"]),
            "stale": is_latest_stale(person, latest, today),
            "latest": latest,
            "ranges": card["ranges"],
            "period": selected,
        })
    return cards
