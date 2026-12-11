"""曜日ごとの看護処置の割り当てを独自DBに保存する。"""

from app import db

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


def read_assignments(weekday: int, residents: set[int]) -> Assignments:
    if not residents:
        return set()
    with db.app_cursor() as cur:
        return _read(cur, weekday, residents)


def save_assignments(
    weekday: int, residents: set[int], selected: Assignments,
) -> None:
    with db.app_cursor() as cur:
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
