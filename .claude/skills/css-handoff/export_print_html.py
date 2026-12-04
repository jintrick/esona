"""esona の印刷画面を、帳票ごとの見本ファイルだけで描いて単独で開ける HTML に書き出す（スキル css-handoff の道具）。

使い方: .venv/Scripts/python .claude/skills/css-handoff/export_print_html.py <出力フォルダ>
見本の値ファイル（.claude/skills/css-handoff/sample-values/<帳票キー>.json）がある帳票だけを
print-<帳票キー>.html として書き出し、ファイルの無い帳票は書き出さずに名前を出す。
CSS は <style> に埋め込み、スクリプトは外す。
i-MEDIC の問い合わせはすべて見本ファイルの値に差し替え、独自データ用DBは使い捨てのものを作って最後に消す。
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
SAMPLE_VALUES_DIR = Path(__file__).resolve().parent / "sample-values"
sys.path.insert(0, str(ROOT))

TEMP_DB = f"resona_app_test_export_{uuid.uuid4().hex[:8]}"
os.environ["APP_DB_NAME"] = TEMP_DB

import psycopg2  # noqa: E402
import psycopg2.sql  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, db  # noqa: E402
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
        record = _CURRENT_IMEDIC.get("record")
        if record and str(params.get("record_id")) == str(record.get("rireki_id")):
            return [dict(record)]
        return []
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
    for field in form.schema.fields:
        if field.kind == "calculated":
            continue
        value = fields[field.key]
        if field.kind == "check":
            if bool(value):
                payload[field.key] = "1"
            continue
        if field.kind == "multi":
            if not isinstance(value, list):
                raise ValueError(f"[{form.key}] {field.key} は配列で指定してください")
            payload[field.key] = [str(item) for item in value]
            continue
        if field.kind == "time" and field.time_toggle_label:
            text = str(value)
            if text:
                payload[f"{field.key}_enabled"] = "1"
                payload[field.key] = text
            continue
        payload[field.key] = str(value)
    return payload


def standalone(html: str) -> str:
    def inline(m: re.Match[str]) -> str:
        href = m.group(1).split("?")[0]
        rel = href.split("/static/", 1)[1]
        css = (ROOT / "app" / "static" / rel).read_text(encoding="utf-8")
        return f"<style>\n/* ===== app/static/{rel} ===== */\n{css}\n</style>"

    html = re.sub(r'<link rel="stylesheet" href="([^"]+)">', inline, html)
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)
    return html


def admin():
    s = config.app_db()
    conn = psycopg2.connect(
        host=s.host, port=s.port, user=s.user, password=s.password,
        dbname="postgres", connect_timeout=10,
    )
    conn.autocommit = True
    return conn


def _export_form(client: TestClient, out_dir: Path, key: str, form: FormDefinition, sample: dict[str, Any]) -> str | None:
    _apply_facility_env(sample["facility"])
    _CURRENT_IMEDIC.clear()
    _CURRENT_IMEDIC.update(sample["imedic"])
    ptid = int(sample["imedic"]["basic"]["ptid"])
    payload = _post_payload(form, sample["fields"])

    if form.fetch_external_import is not None:
        record = sample["imedic"].get("record") or {}
        record_id = record.get("rireki_id")
        if not record_id:
            raise ValueError(f"[{key}] imedic.record.rireki_id がありません")
        payload["_external_summary_id"] = ""
        response = client.post(
            f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1",
            data=payload,
        )
        if response.status_code != 200:
            (out_dir / f"error-{key}.html").write_text(response.text, encoding="utf-8")
            print(f"[{key}] status {response.status_code}", file=sys.stderr)
            return None
        page = client.get(summary_url(key, ptid, response.json()["summary_id"], "print"))
    else:
        response = client.post(summary_url(key, ptid), data=payload, follow_redirects=False)
        if response.status_code not in (302, 303):
            (out_dir / f"error-{key}.html").write_text(response.text, encoding="utf-8")
            print(f"[{key}] status {response.status_code}", file=sys.stderr)
            return None
        page = client.get(response.headers["location"])

    path = out_dir / f"print-{key}.html"
    path.write_text(standalone(page.text), encoding="utf-8")
    return path.name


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
