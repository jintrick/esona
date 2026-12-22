"""曜日ごとの看護処置の割り当てを独自DBに保存する。"""

from collections import Counter

from app import db
from app.db.optimistic_lock import advance_version

# 保存済みのIDは、画面上の順序を変える場合も変更しない。
PROCEDURES = {
    1: "点滴",
    2: "褥瘡処置",
    3: "皮膚剥離処置",
    4: "胃ろう",
    5: "腎膀胱瘻",
    6: "インシュリン",
    7: "血糖チェック",
    8: "人工肛門",
    9: "酸素吸入",
    10: "吸引",
    11: "ペースメーカー",
    12: "骨折治療中",
    13: "尿道カテーテル留置",
}
WEEKDAYS = dict(enumerate(("月", "火", "水", "木", "金", "土", "日"), start=1))

Assignments = set[tuple[int, int]]


def _read(cur, weekday: int, residents: set[int]) -> Assignments:
    cur.execute(
        """
        SELECT ptid, procedure_id FROM nursing_care_assignment
        WHERE weekday = %s AND ptid = ANY(%s)
        """,
        (weekday, list(residents)),
    )
    return {(row["ptid"], row["procedure_id"]) for row in cur.fetchall()}


def read_assignments(weekday: int, ward: str, residents: set[int]) -> tuple[int, Assignments]:
    with db.app_cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(v.version, 0) AS version, a.ptid, a.procedure_id
            FROM (VALUES (%s, %s)) AS scope(weekday, ward)
            LEFT JOIN nursing_care_schedule_version v USING (weekday, ward)
            LEFT JOIN nursing_care_assignment a
                ON a.weekday = scope.weekday AND a.ptid = ANY(%s)
            """,
            (weekday, ward, list(residents)),
        )
        rows = cur.fetchall()
        return rows[0]["version"], {
            (row["ptid"], row["procedure_id"]) for row in rows if row["ptid"] is not None
        }


def save_assignments(
    weekday: int, ward: str, residents: set[int], selected: Assignments, *,
    expected_version: int | None,
) -> None:
    with db.app_cursor() as cur:
        cur.execute(
            "INSERT INTO nursing_care_schedule_version (weekday, ward) VALUES (%s, %s) "
            "ON CONFLICT (weekday, ward) DO NOTHING",
            (weekday, ward),
        )
        advance_version(cur, "nursing_care_schedule_version", {"weekday": weekday, "ward": ward}, expected_version)
        # 曜日の記録を先に更新し、先行する保存の完了後に割り当ての差分を読む。
        cur.execute(
            """
            INSERT INTO nursing_care_schedule_save (weekday, saved_at)
            VALUES (%s, clock_timestamp())
            ON CONFLICT (weekday) DO UPDATE SET saved_at = clock_timestamp()
            """,
            (weekday,),
        )
        stored = _read(cur, weekday, residents)
        cur.executemany(
            """
            DELETE FROM nursing_care_assignment
            WHERE weekday = %s AND ptid = %s AND procedure_id = %s
            """,
            [(weekday, ptid, procedure) for ptid, procedure in stored - selected],
        )
        cur.executemany(
            """
            INSERT INTO nursing_care_assignment (weekday, ptid, procedure_id)
            VALUES (%s, %s, %s)
            """,
            [(weekday, ptid, procedure) for ptid, procedure in selected - stored],
        )


def residents_on_ward(people: list[dict], ward: str) -> list[dict]:
    """病棟の在所者。看護処置状況の画面と、施設業務日誌の初期値が同じ数え方を使う。"""
    return [person for person in people if person["in_residence"] and person["ward_name"] == ward]


def count_floor_procedures(weekday: int, people: list[dict], wards: tuple[str, ...]) -> dict[int, int]:
    """フロア（病棟の集まり）の、曜日ごとの処置の人数。割り当てが無い処置は 0。

    在所者は1つの病棟にだけ属するので、病棟ごとの数の合計がそのままフロアの人数になる。
    """
    ptids = {person["ptid"] for ward in wards for person in residents_on_ward(people, ward)}
    with db.app_cursor() as cur:
        assignments = _read(cur, weekday, ptids)
    counts = Counter(procedure for _, procedure in assignments)
    return {procedure: counts.get(procedure, 0) for procedure in PROCEDURES}
