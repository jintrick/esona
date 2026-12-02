"""Read fixed Access tables through the bundled 32-bit Python process."""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import decimal
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent.parent
ACCESS_PYTHON = HERE / "runtime" / "access32" / "python.exe"
ACCESS_DRIVERS = (
    "Microsoft Access Driver (*.mdb, *.accdb)",
    "Microsoft Access Driver (*.mdb)",
)
REQUEST_TIMEOUT_SECONDS = 300


class AccessReadError(RuntimeError):
    """A safe, user-readable error from the isolated Access reader."""


def _encode_value(value: Any) -> Any:
    if isinstance(value, dt.datetime):
        return {"__esona_type__": "datetime", "value": value.isoformat()}
    if isinstance(value, dt.date):
        return {"__esona_type__": "date", "value": value.isoformat()}
    if isinstance(value, dt.time):
        return {"__esona_type__": "time", "value": value.isoformat()}
    if isinstance(value, decimal.Decimal):
        return {"__esona_type__": "decimal", "value": str(value)}
    if isinstance(value, bytes):
        return {"__esona_type__": "bytes", "value": base64.b64encode(value).decode("ascii")}
    if isinstance(value, list):
        return [_encode_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _encode_value(item) for key, item in value.items()}
    return value


def _decode_value(value: Any) -> Any:
    if isinstance(value, list):
        return [_decode_value(item) for item in value]
    if isinstance(value, dict):
        kind = value.get("__esona_type__")
        encoded = value.get("value")
        if kind == "datetime":
            return dt.datetime.fromisoformat(encoded)
        if kind == "date":
            return dt.date.fromisoformat(encoded)
        if kind == "time":
            return dt.time.fromisoformat(encoded)
        if kind == "decimal":
            return decimal.Decimal(encoded)
        if kind == "bytes":
            return base64.b64decode(encoded, validate=True)
        return {key: _decode_value(item) for key, item in value.items()}
    return value


def _driver_name(pyodbc: Any) -> str:
    installed = set(pyodbc.drivers())
    for name in ACCESS_DRIVERS:
        if name in installed:
            return name
    raise AccessReadError(
        "32ビットの Microsoft Access ODBC ドライバーがありません。"
        "*.mdb に対応するドライバーを確認してください。"
    )


def _read_table(connection: Any, spec: dict[str, Any]) -> list[dict[str, Any]]:
    table = spec["table"]
    schema_columns = spec["schema_columns"]
    select_columns = spec["select_columns"]
    cursor = connection.cursor()
    columns = {row.column_name for row in cursor.columns(table=table)}
    missing = set(schema_columns) - columns
    if missing:
        names = "、".join(sorted(missing))
        raise AccessReadError(f"Accessの{table}テーブルに必要な列がありません: {names}")
    quoted_columns = ['"' + column.replace('"', '""') + '"' for column in select_columns]
    selected = ", ".join(quoted_columns)
    quoted_table = table.replace('"', '""')
    cursor.execute(f'SELECT {selected} FROM "{quoted_table}"')
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def _validate_specs(specs: Any) -> list[dict[str, Any]]:
    if not isinstance(specs, list) or not specs:
        raise AccessReadError("Accessの読み取り指定が正しくありません。")
    validated = []
    for spec in specs:
        if not isinstance(spec, dict):
            raise AccessReadError("Accessの読み取り指定が正しくありません。")
        table = spec.get("table")
        schema_columns = spec.get("schema_columns")
        select_columns = spec.get("select_columns")
        if (not isinstance(table, str) or not table
                or not isinstance(schema_columns, list) or not schema_columns
                or not isinstance(select_columns, list) or not select_columns
                or any(not isinstance(column, str) or not column
                       for column in schema_columns + select_columns)
                or not set(select_columns).issubset(schema_columns)):
            raise AccessReadError("Accessの読み取り指定が正しくありません。")
        validated.append({
            "table": table,
            "schema_columns": schema_columns,
            "select_columns": select_columns,
        })
    return validated


def _pyodbc_sqlstate(error: BaseException) -> str | None:
    first = error.args[0] if getattr(error, "args", ()) else None
    if isinstance(first, str) and len(first.strip()) == 5 and first.strip().isalnum():
        return first.strip()
    return None


def _read_tables(path: str, specs: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    try:
        import pyodbc
    except ImportError as error:
        raise AccessReadError(
            "32ビットの Access 読み取り部品がありません。先に trial_start.bat を実行してください。"
        ) from error

    driver = _driver_name(pyodbc)
    try:
        connection = pyodbc.connect(
            f"DRIVER={{{driver}}};DBQ={path};", readonly=True, timeout=10,
        )
    except pyodbc.Error as error:
        state = _pyodbc_sqlstate(error)
        suffix = f"（SQLSTATE={state}）" if state else ""
        raise AccessReadError(
            f"Accessを読み取り専用で開けませんでした{suffix}。ファイル形式と32ビット ODBC ドライバーを確認してください。"
        ) from error
    try:
        try:
            return [_read_table(connection, spec) for spec in specs]
        except AccessReadError:
            raise
        except pyodbc.Error as error:
            state = _pyodbc_sqlstate(error)
            suffix = f"（SQLSTATE={state}）" if state else ""
            raise AccessReadError(f"Accessのテーブルを読み取れませんでした{suffix}。") from error
    finally:
        connection.close()


def read_tables(path: Path, specs: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Run table reads in the bundled runtime and restore ODBC value types."""
    if not ACCESS_PYTHON.is_file():
        raise AccessReadError(
            "32ビット Python がありません。持ち込んだ一式から trial_start.bat を実行してください。"
        )

    request = {"path": str(path.resolve()), "tables": specs}
    try:
        completed = subprocess.run(
            [str(ACCESS_PYTHON), "-X", "utf8", "-m", "app.access_reader", "--read"],
            input=json.dumps(request, ensure_ascii=False).encode("utf-8"),
            capture_output=True,
            cwd=HERE,
            timeout=REQUEST_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise AccessReadError("Accessの読み取りに時間がかかりすぎたため中断しました。") from error
    except OSError as error:
        raise AccessReadError("32ビット Python を起動できませんでした。trial_start.bat を確認してください。") from error

    try:
        output = completed.stdout
        if isinstance(output, bytes):
            output = output.decode("utf-8")
        response = json.loads(output)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, AttributeError) as error:
        raise AccessReadError("32ビット Python から正しい読み取り結果を受け取れませんでした。") from error
    if completed.returncode != 0:
        message = response.get("error") if isinstance(response, dict) else None
        if not isinstance(message, str):
            message = "32ビット Python で Access を読み取れませんでした。"
        raise AccessReadError(message)

    tables = response.get("tables") if isinstance(response, dict) else None
    if not isinstance(tables, list) or len(tables) != len(specs):
        raise AccessReadError("32ビット Python から正しい読み取り結果を受け取れませんでした。")
    try:
        decoded = _decode_value(tables)
    except (ValueError, TypeError, KeyError, decimal.InvalidOperation, binascii.Error) as error:
        raise AccessReadError("32ビット Python から正しい読み取り結果を受け取れませんでした。") from error
    for rows, spec in zip(decoded, specs, strict=True):
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or set(row) != set(spec["select_columns"])
            for row in rows
        ):
            raise AccessReadError("32ビット Python から正しい読み取り結果を受け取れませんでした。")
    return decoded


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    try:
        request = json.load(sys.stdin)
        if not isinstance(request, dict) or not isinstance(request.get("path"), str):
            raise AccessReadError("Accessの読み取り指定が正しくありません。")
        specs = _validate_specs(request.get("tables"))
        result = {"tables": _encode_value(_read_tables(request["path"], specs))}
        response = json.dumps(result, ensure_ascii=False)
        status = 0
    except AccessReadError as error:
        response = json.dumps({"error": str(error)}, ensure_ascii=False)
        status = 1
    except Exception:
        response = json.dumps({"error": "Accessの読み取り中にエラーが発生しました。"}, ensure_ascii=False)
        status = 1
    sys.stdout.write(response)
    return status


if __name__ == "__main__" and "--read" in sys.argv:
    raise SystemExit(main())
