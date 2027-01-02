"""esona の印刷画面を、帳票ごとの見本ファイルだけで描いて単独で開ける HTML に書き出す（スキル css-handoff の道具）。

使い方: .venv/Scripts/python .claude/skills/css-handoff/export_print_html.py <出力フォルダ>
見本の値ファイル（.claude/skills/css-handoff/sample-values/<帳票キー>.json）がある帳票だけを
print-<帳票キー>.html として書き出し、ファイルの無い帳票は書き出さずに名前を出す。
CSS は <style> に埋め込み、スクリプトは外す。帳票ごとの print-<帳票キー>.css だけは埋め込まず、
HTML と同じフォルダにコピーしてリンクする（上書きして再読み込みすれば見た目を確かめられる）。
i-MEDIC の問い合わせはすべて見本ファイルの値に差し替え、独自データ用DBは使い捨てのものを作って最後に消す。
別の帳票の保存済みの値を写す帳票（saved_form_copy）は、写し元の帳票の見本と同じ利用者IDにする。
写し元を先に保存してから写し先を書き出すので、写し元の見本の値が写し先に写る。
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any

from html_export import ROOT, standalone  # noqa: E402

SAMPLE_VALUES_DIR = Path(__file__).resolve().parent / "sample-values"
sys.path.insert(0, str(ROOT))

TEMP_DB = f"esona_app_test_export_{uuid.uuid4().hex[:8]}"
os.environ["APP_DB_NAME"] = TEMP_DB

import psycopg2  # noqa: E402
import psycopg2.sql  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, db, wizard_store  # noqa: E402
from app.calendars import CALENDARS, ImedicCalendarDefinition  # noqa: E402
from app.doctype import FORM_DEFINITIONS  # noqa: E402
from app.forms.definition import FormDefinition  # noqa: E402
from app.main import app, summary_url  # noqa: E402

_CURRENT_IMEDIC: dict[str, Any] = {}
_UNKNOWN_QUERIES: set[str] = set()


def fake_query(sql_file: str, **params: Any) -> list[dict[str, Any]]:
    basic = _CURRENT_IMEDIC.get("basic") or {}
    if sql_file == "summary_basic.sql":
        return [dict(basic)] if basic else []
    if sql_file == "summary_diseases.sql":
        return [dict(row) for row in _CURRENT_IMEDIC.get("diseases", ())]
    if sql_file == "summary_import.sql":
        import_row = _CURRENT_IMEDIC.get("import_row")
        return [dict(import_row)] if import_row else []
    if sql_file == "discharge_info_event.sql":
        discharge_date = basic.get("discharge_date")
        return [{"event_date": discharge_date}] if discharge_date else []
    if sql_file == "discharge_info_context.sql":
        context = _CURRENT_IMEDIC.get("context")
        return [dict(context)] if context else []
    if sql_file == "discharge_info_hospitalizations.sql":
        hospitalizations = _CURRENT_IMEDIC.get("hospitalizations")
        return [dict(hospitalizations)] if hospitalizations else []
    if sql_file == "admission_record.sql":
        # ptids と record_ids は同じ長さで、同じ位置どうしが1組。見本の予定の組があれば、その行を返す。
        record = _CURRENT_IMEDIC.get("record")
        if not record:
            return []
        wanted = (str(record.get("ptid")), str(record.get("rireki_id")))
        pairs = zip(params.get("ptids") or (), params.get("record_ids") or ())
        if any((str(ptid), str(rid)) == wanted for ptid, rid in pairs):
            return [{**record, "record_id": str(record["rireki_id"])}]
        return []
    if sql_file == "daycare_start_imports.sql":
        record = _CURRENT_IMEDIC.get("record")
        if not record:
            return []
        wanted = (str(record.get("ptid")), str(record.get("rireki_id")))
        pairs = zip(params.get("ptids") or (), params.get("record_ids") or ())
        if any((str(ptid), str(rid)) == wanted for ptid, rid in pairs):
            return [{**record, "record_id": str(record["rireki_id"]), "is_cancelled": bool(record.get("is_cancelled"))}]
        return []
    if sql_file == "daycare_end_imports.sql":
        record = _CURRENT_IMEDIC.get("record")
        if not record:
            return []
        wanted = (str(record.get("ptid")), str(record.get("rireki_id")))
        pairs = zip(params.get("ptids") or (), params.get("record_ids") or ())
        if any((str(ptid), str(rid)) == wanted for ptid, rid in pairs):
            return [{**record, "record_id": str(record["rireki_id"])}]
        return []
    if sql_file == "daycare_start_schedule.sql":
        record = _CURRENT_IMEDIC.get("record")
        schedule = _CURRENT_IMEDIC.get("schedule") or {}
        if not record:
            return []
        weekday_numbers = {"月": 1, "火": 2, "水": 3, "木": 4, "金": 5, "土": 6}
        use_days = schedule.get("use_weekdays") or ()
        bath_days = set(schedule.get("imedic_bathing_weekdays") or ())
        return [
            {
                "ptid": int(record["ptid"]),
                "start_date": record["date_s"],
                "weekday": weekday_numbers[w],
                "has_bathing": w in bath_days,
            }
            for w in use_days if w in weekday_numbers
        ]
    if sql_file == "discharge_record.sql":
        record = _CURRENT_IMEDIC.get("record")
        if record and (str(record.get("ptid")), str(record.get("rireki_id"))) == (
            str(params.get("ptid")), str(params.get("record_id")),
        ):
            return [dict(record)]
        return []
    if sql_file == "summary_basic_batch.sql":
        # 利用者IDと基準日の組ごとに1行。見本の利用者の組だけ、基本情報の行に組の印を付けて返す。
        rows = []
        for ptid, as_of in zip(params.get("ptids") or (), params.get("as_of_dates") or ()):
            if basic and int(ptid) == int(basic["ptid"]):
                rows.append({**basic, "key_ptid": int(ptid), "key_as_of_date": as_of})
        return rows
    if sql_file == "daily_log_counts.sql":
        counts = _CURRENT_IMEDIC.get("daily_log_counts")
        return [dict(counts)] if counts else []
    if sql_file == "visit_resident.sql":
        visit = _CURRENT_IMEDIC.get("visit") or basic
        return [dict(visit)] if visit else []
    if sql_file == "visit_catalog.sql":
        return [dict(row) for row in _CURRENT_IMEDIC.get("visit_catalog", ())]
    _UNKNOWN_QUERIES.add(sql_file)
    return []


@contextlib.contextmanager
def _no_imedic_cursor():
    yield None  # 開発用DBにはつながない


setattr(db, "imedic_query", fake_query)
setattr(db, "imedic_cursor", _no_imedic_cursor)
setattr(db, "run_sql", lambda cur, sql_file, **params: fake_query(sql_file, **params))


def _load_sample(key: str, form: FormDefinition) -> dict[str, Any]:
    path = SAMPLE_VALUES_DIR / f"{key}.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"[{key}] 見本ファイルの形式が不正です（JSONオブジェクトが必要です）: {path}")

    facility = raw.get("facility")
    if not isinstance(facility, dict):
        raise ValueError(f"[{key}] facility がありません: {path}")
    missing_facility = [k for k in ("name", "tel", "fax") if facility.get(k) is None]
    if missing_facility:
        raise ValueError(f"[{key}] facility に値の無い項目があります: {', '.join(missing_facility)}")

    imedic = raw.get("imedic")
    if form.subject == "floor_day":
        # フロアと日付の帳票は利用者に結びつかない。フロアの設定・フロア・日付と、人数の行を見本に持つ。
        target = raw.get("daily_log")
        if not isinstance(target, dict) or not all(target.get(k) for k in ("floors", "floor", "date")):
            raise ValueError(f"[{key}] daily_log の floors・floor・date がありません: {path}")
        if not isinstance(imedic, dict) or not isinstance(imedic.get("daily_log_counts"), dict):
            raise ValueError(f"[{key}] imedic.daily_log_counts がありません: {path}")
    else:
        basic = imedic.get("basic") if isinstance(imedic, dict) else None
        if not isinstance(basic, dict) or basic.get("ptid") is None:
            raise ValueError(f"[{key}] imedic.basic.ptid がありません: {path}")

    fields = raw.get("fields")
    if not isinstance(fields, dict):
        raise ValueError(f"[{key}] fields がありません: {path}")
    missing_fields = [
        field.key
        for field in form.schema.fields
        if field.kind != "calculated" and (field.key not in fields or fields[field.key] is None)
    ]
    missing_fields += [
        f"{field.key}.{item.key}"
        for field in form.schema.fields if field.kind == "rows"
        for row in fields.get(field.key) or ({},)
        for item in field.row_fields if row.get(item.key) is None
    ]
    if missing_fields:
        raise ValueError(f"[{key}] 値の無い入力項目があります: {', '.join(missing_fields)}")

    return raw


def _apply_facility_env(facility: dict[str, Any]) -> None:
    os.environ["FACILITY_NAME"] = str(facility["name"])
    os.environ["FACILITY_TEL"] = str(facility["tel"])
    os.environ["FACILITY_FAX"] = str(facility["fax"])
    os.environ["SPECIFIED_DISEASE_DOCTOR_NAME"] = str(facility.get("doctor_name") or "")


def _post_payload(form: FormDefinition, fields: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}

    def add(name: str, field: Any, value: Any) -> None:
        if field.kind == "rows":
            if not isinstance(value, list):
                raise ValueError(f"[{form.key}] {name} は配列で指定してください")
            for index, row in enumerate(value):
                for item in field.row_fields:
                    add(f"{name}-{index}-{item.key}", item, row[item.key])
        elif field.kind == "check":
            if bool(value):
                payload[name] = "1"
        elif field.kind == "multi":
            if not isinstance(value, list):
                raise ValueError(f"[{form.key}] {name} は配列で指定してください")
            payload[name] = [str(item) for item in value]
        elif field.kind == "time" and field.time_toggle_label:
            text = str(value)
            if text:
                payload[f"{name}_enabled"] = "1"
                payload[name] = text
        else:
            payload[name] = str(value)

    for field in form.schema.fields:
        if field.kind != "calculated":
            add(field.key, field, fields[field.key])
    return payload


def admin():
    s = config.app_db()
    conn = psycopg2.connect(
        host=s.host, port=s.port, user=s.user, password=s.password,
        dbname="postgres", connect_timeout=10,
    )
    conn.autocommit = True
    return conn


def _wizard_id_of(html: str) -> str | None:
    match = re.search(r'name="_wizard_id" value="([^"]+)"', html)
    return match.group(1) if match else None


def _export_wizard_record(
    client: TestClient, out_dir: Path, key: str, form: FormDefinition, ptid: int, record_id: str,
    payload: dict[str, Any],
) -> str | None:
    """ウィザードで入力する予定の帳票を、画面と同じ順に1ページずつ答えて保存し、印刷画面の URL を返す。失敗なら None。"""
    calendar = next(
        calendar for calendar in CALENDARS.values()
        if isinstance(calendar, ImedicCalendarDefinition) and key in calendar.all_form_keys()
    )
    event_type = calendar.event_type_for_form(key)
    base = (
        f"/calendars/{calendar.key}/records/{ptid}/{record_id}?event_type={event_type}&calendar_dialog=1"
        if event_type
        else f"/calendars/{calendar.key}/records/{ptid}/{record_id}?calendar_dialog=1"
    )

    def fail(response) -> None:
        (out_dir / f"error-{key}.html").write_text(response.text, encoding="utf-8")
        print(f"[{key}] status {response.status_code}", file=sys.stderr)

    opened = client.get(base)
    wizard_id = _wizard_id_of(opened.text)
    browser_id = client.cookies.get("esona_browser_session")
    if opened.status_code != 200 or not wizard_id or not browser_id:
        fail(opened)
        return None
    answers = {**payload, "_wizard_id": wizard_id, "_external_summary_id": ""}
    while True:
        session = wizard_store.get_readonly(wizard_id, browser_id, form.key)
        if session is None:
            print(f"[{key}] 入力の途中の状態が見つかりません", file=sys.stderr)
            return None
        action = "next" if session["payload"]["stage"] == "page" else "confirm"
        response = client.post(base, data={**answers, "_wizard_action": action})
        if response.status_code != 200:
            fail(response)
            return None
        if action == "confirm":
            return response.json()["print_url"] or summary_url(key, ptid, response.json()["summary_id"], "print")


def _write_print_page(client: TestClient, out_dir: Path, key: str, url: str) -> str | None:
    """印刷画面を取得して書き出す。200 以外（一覧へのリダイレクトを含む）は失敗として扱い None。"""
    page = client.get(url, follow_redirects=False)
    if page.status_code != 200:
        (out_dir / f"error-{key}.html").write_text(page.text, encoding="utf-8")
        print(f"[{key}] status {page.status_code}", file=sys.stderr)
        return None
    path = out_dir / f"print-{key}.html"
    linked_css = f"css/pages/print-{key}.css"
    path.write_text(standalone(page.text, linked_css=linked_css), encoding="utf-8")
    shutil.copyfile(ROOT / "app" / "static" / linked_css, out_dir / f"print-{key}.css")
    return path.name


def _print_url_after_save(location: str) -> str:
    """保存後のリダイレクト先（入力画面の URL と #saved）から、印刷画面の URL を作る。"""
    return location.split("#", 1)[0] + "/print"


def _export_form(client: TestClient, out_dir: Path, key: str, form: FormDefinition, sample: dict[str, Any]) -> str | None:
    _apply_facility_env(sample["facility"])
    _CURRENT_IMEDIC.clear()
    _CURRENT_IMEDIC.update(sample["imedic"])
    payload = _post_payload(form, sample["fields"])

    if form.subject == "floor_day":
        target = sample["daily_log"]
        os.environ["DAILY_LOG_FLOORS"] = json.dumps(target["floors"], ensure_ascii=False)
        response = client.post(
            "/daily_log/new", params={"floor": target["floor"], "date": target["date"]},
            data=payload, follow_redirects=False,
        )
        if response.status_code not in (302, 303):
            (out_dir / f"error-{key}.html").write_text(response.text, encoding="utf-8")
            print(f"[{key}] status {response.status_code}", file=sys.stderr)
            return None
        return _write_print_page(client, out_dir, key, _print_url_after_save(response.headers["location"]))

    ptid = int(sample["imedic"]["basic"]["ptid"])

    if form.fetch_external_import is not None:
        record = sample["imedic"].get("record") or {}
        record_id = record.get("rireki_id")
        if not record_id:
            raise ValueError(f"[{key}] imedic.record.rireki_id がありません")
        print_url = _export_wizard_record(client, out_dir, key, form, ptid, str(record_id), payload)
        if print_url is None:
            return None
    else:
        response = client.post(summary_url(key, ptid), data=payload, follow_redirects=False)
        if response.status_code not in (302, 303):
            (out_dir / f"error-{key}.html").write_text(response.text, encoding="utf-8")
            print(f"[{key}] status {response.status_code}", file=sys.stderr)
            return None
        print_url = _print_url_after_save(response.headers["location"])

    return _write_print_page(client, out_dir, key, print_url)


def main() -> int:
    if len(sys.argv) < 2:
        print("使い方: .venv/Scripts/python .claude/skills/css-handoff/export_print_html.py <出力フォルダ>", file=sys.stderr)
        return 2

    out_dir = Path(sys.argv[1])
    samples: dict[str, dict[str, Any]] = {}
    skipped: list[str] = []

    for key, form in FORM_DEFINITIONS.items():
        if not form.printable:
            continue
        sample_path = SAMPLE_VALUES_DIR / f"{key}.json"
        if not sample_path.exists():
            skipped.append(f"{key} ({form.title})")
            continue
        try:
            samples[key] = _load_sample(key, form)
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 1

    for key, sample in samples.items():
        copy = FORM_DEFINITIONS[key].saved_form_copy
        if copy is None:
            continue
        source = samples.get(copy.source_form)
        if source is None:
            print(f"[{key}] 写し元の帳票 {copy.source_form} の見本ファイルがありません", file=sys.stderr)
            return 1
        if source["imedic"].get("basic", {}).get("ptid") != sample["imedic"].get("basic", {}).get("ptid"):
            print(f"[{key}] imedic.basic.ptid を写し元の帳票 {copy.source_form} の見本と同じにしてください", file=sys.stderr)
            return 1

    # 写し元の帳票を写し先より先に保存する（写し先の作成時に、保存済みの写し元から値を写すため）。
    def _order(key: str) -> int:
        copy = FORM_DEFINITIONS[key].saved_form_copy
        return 1 if copy is not None else 0

    samples = dict(sorted(samples.items(), key=lambda item: _order(item[0])))

    written: list[str] = []
    if samples:
        out_dir.mkdir(parents=True, exist_ok=True)
        conn = admin()
        with conn.cursor() as cur:
            cur.execute(psycopg2.sql.SQL("CREATE DATABASE {}").format(psycopg2.sql.Identifier(TEMP_DB)))
        conn.close()
        try:
            db.init_app_db()
            client = TestClient(app)
            for key, sample in samples.items():
                name = _export_form(client, out_dir, key, FORM_DEFINITIONS[key], sample)
                if name:
                    written.append(name)
        finally:
            conn = admin()
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                    (TEMP_DB,),
                )
                cur.execute(psycopg2.sql.SQL("DROP DATABASE IF EXISTS {}").format(psycopg2.sql.Identifier(TEMP_DB)))
            conn.close()

    print("written:", written)
    print("skipped (no sample-values file):", skipped)
    if _UNKNOWN_QUERIES:
        print("i-MEDIC queries answered with no rows:", sorted(_UNKNOWN_QUERIES))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
