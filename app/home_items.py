"""ホームに置ける項目の一覧（グループごとに表示する項目を、ここから選ぶ）。

カレンダーと帳票は、それぞれの登録（CALENDARS・FORM_DEFINITIONS）から組み立てる。ほかの画面とお知らせはここで定義する。

項目のキーは独自データ用DB（home_group_item.item_key）に保存される識別子である。
変えない。別の項目に使い回さない。変える必要がある場合は、app/db/migrations.py で旧キーを名指しして移す。
一覧から無くなったキーは、表示せず、DB には残す。
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from app.calendars import CALENDARS
from app.doctype import FORM_DEFINITIONS


@dataclass(frozen=True)
class HomeSection:
    key: str
    title: str
    icon: str = ""


# ホームに表示する区分と順序。
SECTIONS: tuple[HomeSection, ...] = (
    HomeSection("notice", "お知らせ"),
    HomeSection("calendar", "カレンダー", "calendar"),
    HomeSection("form", "帳票", "document"),
    HomeSection("journal", "日誌", "document"),
    HomeSection("daycare", "デイケア", "document"),
    HomeSection("resident", "利用者", "person"),
    HomeSection("tool", "ツール", "document"),
    HomeSection("floor_tool", "フロアツール", "document"),
    HomeSection("setting", "設定"),
)


@dataclass(frozen=True)
class HomeItem:
    """href はリンク、picker_url は利用者を選ぶポップアップ、template は差し込む部分テンプレート。どれか1つを持つ。"""

    key: str
    title: str
    section: str
    href: str = ""
    picker_url: str = ""
    template: str = ""


def home_items() -> tuple[HomeItem, ...]:
    """区分の順に、全部の項目を返す。"""
    calendars = tuple(
        HomeItem(f"calendar:{calendar.key}", calendar.title, "calendar", href=f"/calendars/{calendar.key}")
        for calendar in CALENDARS.values()
    )
    # 帳票のボタンは、利用者を選ぶポップアップ（/{slug}/pick の断片）を開く。カレンダーからだけ作る帳票は出さない。
    forms = tuple(
        HomeItem(f"form:{key}", form.schema.title, "form", picker_url=f"/{form.slug}/pick")
        for key, form in FORM_DEFINITIONS.items()
        if form.show_in_dashboard and not form.created_from_calendar
    )
    return (
        HomeItem("notice:daycare_absence", "お知らせ（休み連絡の未処理件数）", "notice",
                 template="_home_notice_daycare_absence.html"),
        *calendars,
        *forms,
        HomeItem("page:daily_log", "施設業務日誌", "journal", href="/daily_log/"),
        HomeItem("page:nursing_care_schedule", "看護処置状況", "journal", href="/nursing-care-schedule/"),
        HomeItem("page:daycare_absence", "デイケア休み連絡", "daycare", href="/daycare-absence/"),
        HomeItem("page:residents", "利用者一覧", "resident", href="/residents/"),
        HomeItem("page:weights", "体重推移表", "resident", href="/weights/"),
        HomeItem("page:icon_settings", "ページアイコン設定", "setting", href="/settings/icons"),
        HomeItem("page:home_group_settings", "グループの設定", "setting", href="/settings/home-groups"),
        HomeItem("page:rehab_transport_settings", "リハ送迎の設定", "setting", href="/settings/rehab-transport"),
        HomeItem("page:home_intro_settings", "ホームの説明文の設定", "setting", href="/settings/home-intro"),
        HomeItem("tool:creatinine_clearance", "クレアチニンクリアランスの計算", "tool",
                 href="/tools/creatinine-clearance/"),
        HomeItem("tool:bmi", "BMIの計算", "tool", href="/tools/bmi/"),
        HomeItem("tool:prescriptions", "処方薬の一覧", "tool", href="/tools/prescriptions/"),
        HomeItem("tool:ryoyoroku", "療養録（完全版）の印刷", "tool", href="/tools/ryoyoroku/"),
        HomeItem("floor_tool:vitals", "検温表の印刷", "floor_tool", href="/floor-tools/vitals/"),
    )


def sections_for(item_keys: Collection[str] | None) -> list[tuple[HomeSection, list[HomeItem]]]:
    """区分と、その区分の項目。None は全部の項目。項目が無い区分は返さない。一覧に無いキーは無視する。"""
    items = [item for item in home_items() if item_keys is None or item.key in item_keys]
    grouped = [(section, [item for item in items if item.section == section.key]) for section in SECTIONS]
    return [(section, members) for section, members in grouped if members]
