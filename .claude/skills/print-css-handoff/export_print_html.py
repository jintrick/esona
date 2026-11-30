"""esona の印刷画面を、架空の値だけで描いて単独で開ける HTML に書き出す（スキル print-css-handoff の道具）。

使い方: .venv/Scripts/python .claude/skills/print-css-handoff/export_print_html.py <出力フォルダ>
帳票ごとに print-<帳票キー>.html と、送迎票つきの print-admission-transport.html を書き出す。
CSS は <style> に埋め込み、スクリプトは外す。
i-MEDIC の問い合わせはすべて架空の値に差し替え、独自データ用DBは使い捨てのものを作って最後に消す。
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))

# 施設の値は架空の値で上書きする（.env は既にある環境変数を上書きしない）。
FAKE_ENV = {"FACILITY_NAME": "見本施設", "SPECIFIED_DISEASE_DOCTOR_NAME": "見本 医師"}
os.environ.update(FAKE_ENV)
TEMP_DB = f"resona_app_test_export_{uuid.uuid4().hex[:8]}"
os.environ["APP_DB_NAME"] = TEMP_DB

import psycopg2  # noqa: E402
import psycopg2.sql  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, db  # noqa: E402
from app.doctype import FORMS  # noqa: E402
from app.main import app, summary_url  # noqa: E402

PTID = 80999991
RECORD_ID = "99001"
BASIC = {
    "ptid": PTID, "pt_name": "見本 太郎", "pt_kana": "ﾐﾎﾝ ﾀﾛｳ", "pt_birthday": dt.date(1940, 4, 1), "age": 86,
    "sex_code": "1", "address": "見本県見本市見本町1-2-3", "kaigodo_name": "要介護3", "kaigodo_cd": "23",
    "kaigodo_from": dt.date(2026, 1, 1), "kaigodo_until": dt.date(2027, 12, 31), "kaigodo_in_effect": True,
    "keyperson_name": "見本 花子", "keyperson_relationship": "長女", "keyperson_tel1": "000-0000-0000",
    "keyperson_tel2": None, "admission_date": dt.date(2026, 12, 1), "discharge_date": None,
}
RECORD = {
    "ptid": PTID, "rireki_id": RECORD_ID, "admission_category": "新", "date_s": dt.date(2026, 12, 1),
    "admission_time": "13:00", "discharge_date": dt.date(2026, 12, 8), "discharge_time": "10:00",
    "room_name": "301", "before_kbn": "2", "before_kkn_name": "見本病院",
}
UNKNOWN_QUERIES: set[str] = set()


def fake_query(sql_file, **params):
    if sql_file == "summary_basic.sql":
        return [dict(BASIC)]
    if sql_file == "admission_record.sql":
        return [dict(RECORD)] if str(params.get("record_id")) == RECORD["rireki_id"] else []
    if sql_file == "visit_resident.sql":
        return [{"ptid": PTID, "pt_name": BASIC["pt_name"], "identity_record_date": dt.date(2026, 11, 1),
                 "byoutou_name": "3F", "floor_record_date": dt.date(2026, 11, 1)}]
    UNKNOWN_QUERIES.add(sql_file)
    return []


setattr(db, "imedic_query", fake_query)


import contextlib  # noqa: E402


@contextlib.contextmanager
def _no_imedic_cursor():
    yield None  # 開発用DBにはつながない


setattr(db, "imedic_cursor", _no_imedic_cursor)
setattr(db, "run_sql", lambda cur, sql_file, **params: fake_query(sql_file, **params))

LONG = ("見本の記入です。長い文を書いたときの見え方を示すため、複数の行にわたる文を入れています。"
        "\n改行のあとの2行目です。日中は車椅子で過ごし、食事は自力で摂取できます。"
        "\n3行目です。夜間はトイレ誘導が必要です。")


def sample_data(schema) -> dict:
    data: dict = {"written_on": "2026-12-01", "writer": "見本 花子"}
    for f in schema.fields:
        k, kind = f.key, f.kind
        if kind == "calculated":
            continue
        if kind == "textarea":
            v = LONG
        elif kind in ("text", "suggest"):
            v = f"見本の{f.label}" if f.label else "見本"
        elif kind == "choice":
            opts = [o for o in f.options if o]
            v = opts[1] if len(opts) > 1 else (opts[0] if opts else "")
        elif kind == "multi":
            v = [o for o in f.options if o][:2]
        elif kind == "check":
            v = "1"
        elif kind == "number":
            v = "3"
        elif kind == "date":
            v = "2026-12-01"
        elif kind == "time":
            v = (f.time_slots[0] if f.time_slots else "10:00")
        elif kind == "month":
            v = "2026-12"
        else:
            continue
        if isinstance(v, str) and f.maxlen:
            v = v[: f.maxlen]
        data[k] = v
    return data


def standalone(html: str) -> str:
    def inline(m):
        href = m.group(1).split("?")[0]
        rel = href.split("/static/", 1)[1]
        css = (ROOT / "app" / "static" / rel).read_text(encoding="utf-8")
        return f"<style>\n/* ===== app/static/{rel} ===== */\n{css}\n</style>"
    html = re.sub(r'<link rel="stylesheet" href="([^"]+)">', inline, html)
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)
    return html


def admin():
    s = config.app_db()
    conn = psycopg2.connect(host=s.host, port=s.port, user=s.user, password=s.password, dbname="postgres", connect_timeout=10)
    conn.autocommit = True
    return conn


def main() -> int:
    conn = admin()
    with conn.cursor() as cur:
        cur.execute(psycopg2.sql.SQL("CREATE DATABASE {}").format(psycopg2.sql.Identifier(TEMP_DB)))
    conn.close()
    written = []
    try:
        db.init_app_db()
        client = TestClient(app)
        for key, schema in FORMS.items():
            if key == "admission":
                continue
            r = client.post(summary_url(key, PTID), data=sample_data(schema), follow_redirects=False)
            if r.status_code not in (302, 303):
                (OUT / f"error-{key}.html").write_text(r.text, encoding="utf-8"); print(f"[{key}] status {r.status_code}")
                continue
            page = client.get(r.headers["location"])
            path = OUT / f"print-{key}.html"
            path.write_text(standalone(page.text), encoding="utf-8")
            written.append(path.name)
        adm = FORMS["admission"]
        for name, transport in (("print-admission.html", "家族"), ("print-admission-transport.html", "公用車")):
            # 公用車の方はショートステイ・要介護4にして、加算の欄も出す。家族の方は新規入所で加算なし。
            short_stay = transport == "公用車"
            RECORD["rireki_id"] = "99002" if short_stay else "99001"
            RECORD["admission_category"] = "S" if short_stay else "新"
            BASIC.update(kaigodo_cd="24" if short_stay else "23", kaigodo_name="要介護4" if short_stay else "要介護3")
            data = sample_data(adm)
            if not short_stay:
                for f in adm.fields:
                    if f.kind == "check":
                        data.pop(f.key, None)
            data.update({"admission_transport": transport, "discharge_transport": transport, "_external_summary_id": ""})
            for side, d, t in (("pickup", "2026-12-01", "09:30"), ("dropoff", "2026-12-08", "10:00")):
                data[f"{side}_departure_date"] = d
                data[f"{side}_departure_time"] = t
            r = client.post(f"/calendars/admissions/records/{PTID}/{RECORD["rireki_id"]}?calendar_dialog=1", data=data)
            if r.status_code != 200:
                (OUT / f"error-admission-{transport}.html").write_text(r.text, encoding="utf-8"); print(f"[admission] status {r.status_code}")
                continue
            page = client.get(summary_url("admission", PTID, r.json()["summary_id"], "print"))
            (OUT / name).write_text(standalone(page.text), encoding="utf-8")
            written.append(name)
    finally:
        conn = admin()
        with conn.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()", (TEMP_DB,))
            cur.execute(psycopg2.sql.SQL("DROP DATABASE IF EXISTS {}").format(psycopg2.sql.Identifier(TEMP_DB)))
        conn.close()
    print("written:", written)
    print("i-MEDIC queries answered with no rows:", sorted(UNKNOWN_QUERIES))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
