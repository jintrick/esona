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
_LOCK_NAMESPACE = 136

Assignments = set[tuple[int, int]]


class AssignmentConflict(Exception):
    """表示後に、同じ対象者の割り当てが変わった。"""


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
    weekday: int, residents: set[int], original: Assignments, selected: Assignments,
) -> None:
    with db.app_cursor() as cur:
        # 転棟前後の画面からでも、同じ曜日の差分は直列に適用する。
        cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (_LOCK_NAMESPACE, weekday))
        stored = _read(cur, weekday, residents)
        if stored == selected:
            return
        if stored != original:
            raise AssignmentConflict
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
