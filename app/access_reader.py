"""Read fixed Access tables through the bundled 32-bit Python process."""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import decimal
import json
import re
import subprocess
import sys
from pathlib import Path
from collections.abc import Callable
from typing import Any

HERE = Path(__file__).resolve().parent.parent
ACCESS_PYTHON = HERE / "runtime" / "access32" / "python.exe"
ACCESS_DRIVERS = (
    "Microsoft Access Driver (*.mdb, *.accdb)",
    "Microsoft Access Driver (*.mdb)",
)
REQUEST_TIMEOUT_SECONDS = 300


class AccessReadError(RuntimeError):
    """A read failure with optional structured diagnostics for the batch logger."""

    def __init__(self, message: str, *, diagnostic: dict[str, Any] | None = None):
        super().__init__(message)
        self.diagnostic = diagnostic


def _diagnostic(
    error_type: str,
    stage: str,
    *,
    table: str | None = None,
    columns: list[str] | None = None,
    sqlstate: str | None = None,
    native_error: int | None = None,
) -> dict[str, Any]:
    return {
        "error_type": error_type,
        "sqlstate": sqlstate,
        "native_error": native_error,
        "stage": stage,
        "table": table,
        "columns": columns or [],
    }


def _odbc_diagnostic(
    error: BaseException,
    stage: str,
    *,
    table: str | None = None,
    columns: list[str] | None = None,
) -> dict[str, Any]:
    arguments = getattr(error, "args", ())
    first = arguments[0] if arguments else None
    sqlstate = None
    if isinstance(first, str):
        candidate = first.strip()
        if len(candidate) == 5 and candidate.isalnum():
            sqlstate = candidate
    message_arguments = arguments[1:] if sqlstate is not None else arguments
    odbc_text = " ".join(str(argument) for argument in message_arguments)
    native_error = None
    if odbc_text:
        match = re.search(r"\((-?\d+)\)(?:\s*\([^)]*\))?\s*$", odbc_text)
        if match:
            native_error = int(match.group(1))
    return _diagnostic(
        type(error).__name__, stage, table=table, columns=columns,
        sqlstate=sqlstate, native_error=native_error,
    )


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
    try:
        installed = set(pyodbc.drivers())
    except pyodbc.Error as error:
        raise AccessReadError(
            "Access ODBC ドライバーを確認できませんでした。",
            diagnostic=_odbc_diagnostic(error, "ODBCドライバーの確認"),
        ) from error
    for name in ACCESS_DRIVERS:
        if name in installed:
            return name
    raise AccessReadError(
        "32ビットの Microsoft Access ODBC ドライバーがありません。"
        "*.mdb に対応するドライバーを確認してください。",
        diagnostic=_diagnostic("AccessDriverNotFound", "ODBCドライバーの確認"),
    )


def _read_table(
    connection: Any, spec: dict[str, Any], odbc_error: type[BaseException] | None = None,
) -> list[dict[str, Any]]:
    table = spec["table"]
    schema_columns = spec["schema_columns"]
    select_columns = spec["select_columns"]
    try:
        cursor = connection.cursor()
        columns = {row.column_name for row in cursor.columns(table=table)}
    except Exception as error:
        if odbc_error is None or not isinstance(error, odbc_error):
            raise
        raise AccessReadError(
            "Accessの表・列定義を読み取れませんでした。",
            diagnostic=_odbc_diagnostic(
                error, "Access表の列定義確認", table=table, columns=schema_columns,
            ),
        ) from error
    missing = set(schema_columns) - columns
    if missing:
        raise AccessReadError(
            "Access表に必要な列がありません。",
            diagnostic=_diagnostic(
                "AccessColumnMissing", "Access表の列定義確認",
                table=table, columns=sorted(missing),
            ),
        )
    quoted_columns = ['"' + column.replace('"', '""') + '"' for column in select_columns]
    selected = ", ".join(quoted_columns)
    quoted_table = table.replace('"', '""')
    try:
        cursor.execute(f'SELECT {selected} FROM "{quoted_table}"')
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
    except Exception as error:
        if odbc_error is None or not isinstance(error, odbc_error):
            raise
        raise AccessReadError(
            "Accessの表データを読み取れませんでした。",
            diagnostic=_odbc_diagnostic(
                error, "Access表データの読み取り", table=table, columns=select_columns,
            ),
        ) from error


def _validate_specs(specs: Any) -> list[dict[str, Any]]:
    if not isinstance(specs, list) or not specs:
        raise AccessReadError(
            "Accessの読み取り指定が正しくありません。",
            diagnostic=_diagnostic("InvalidReadSpecification", "Access読み取り指定の確認"),
        )
    validated = []
    for spec in specs:
        if not isinstance(spec, dict):
            raise AccessReadError(
                "Accessの読み取り指定が正しくありません。",
                diagnostic=_diagnostic("InvalidReadSpecification", "Access読み取り指定の確認"),
            )
        table = spec.get("table")
        schema_columns = spec.get("schema_columns")
        select_columns = spec.get("select_columns")
        if (not isinstance(table, str) or not table
                or not isinstance(schema_columns, list) or not schema_columns
                or not isinstance(select_columns, list) or not select_columns
                or any(not isinstance(column, str) or not column
                       for column in schema_columns + select_columns)
                or not set(select_columns).issubset(schema_columns)):
            raise AccessReadError(
                "Accessの読み取り指定が正しくありません。",
                diagnostic=_diagnostic("InvalidReadSpecification", "Access読み取り指定の確認"),
            )
        validated.append({
            "table": table,
            "schema_columns": schema_columns,
            "select_columns": select_columns,
        })
    return validated


REPLACEMENT_CHARACTER = "�"
NARROW_TEXT_TYPES = ("SQL_CHAR", "SQL_VARCHAR", "SQL_LONGVARCHAR")
WIDE_TEXT_TYPES = ("SQL_WCHAR", "SQL_WVARCHAR", "SQL_WLONGVARCHAR")


def _text_converter(encoding: str):
    def convert(raw: bytes | None) -> str | None:
        if raw is None:
            return None
        return raw.decode(encoding, errors="replace")
    return convert


def _read_text_tolerantly(connection: Any, pyodbc: Any) -> None:
    """Decode Access text without stopping on characters that cannot be decoded.

    日本語版 Access のドライバーは、狭い文字（SQL_CHAR）を cp932、広い文字を UTF-16 で返す。
    施設のデータには読み解けない文字が混じることがあるため、置換文字に置き換えて読み進める。
    """
    connection.setdecoding(pyodbc.SQL_CHAR, encoding="cp932")
    for name in NARROW_TEXT_TYPES:
        connection.add_output_converter(getattr(pyodbc, name), _text_converter("cp932"))
    for name in WIDE_TEXT_TYPES:
        connection.add_output_converter(getattr(pyodbc, name), _text_converter("utf-16-le"))


def _count_replacements(
    specs: list[dict[str, Any]], tables: list[list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    counts = []
    for spec, rows in zip(specs, tables, strict=True):
        for column in spec["select_columns"]:
            count = sum(
                1 for row in rows
                if isinstance(row.get(column), str) and REPLACEMENT_CHARACTER in row[column]
            )
            if count:
                counts.append({"table": spec["table"], "column": column, "count": count})
    return counts


def _read_table_reporting_decode_errors(
    connection: Any, spec: dict[str, Any], odbc_error: Any,
) -> list[dict[str, Any]]:
    try:
        return _read_table(connection, spec, odbc_error)
    except UnicodeDecodeError as error:
        raise AccessReadError(
            "Accessの文字を読み解けませんでした。",
            diagnostic=_diagnostic(
                type(error).__name__, "Access表の文字の読み取り", table=spec["table"],
            ),
        ) from error


def _read_tables(path: str, specs: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    try:
        import pyodbc
    except ImportError as error:
        raise AccessReadError(
            "32ビットの Access 読み取り部品がありません。先に esona のメニューの「trial を起動」を実行してください。",
            diagnostic=_diagnostic(type(error).__name__, "ODBC部品の読み込み"),
        ) from error

    driver = _driver_name(pyodbc)
    try:
        connection = pyodbc.connect(
            f"DRIVER={{{driver}}};DBQ={path};", readonly=True, timeout=10,
        )
    except pyodbc.Error as error:
        raise AccessReadError(
            "Accessを読み取り専用で開けませんでした。ファイル形式と32ビット ODBC ドライバーを確認してください。",
            diagnostic=_odbc_diagnostic(error, "Accessファイルを開く"),
        ) from error
    try:
        _read_text_tolerantly(connection, pyodbc)
        tables = [
            _read_table_reporting_decode_errors(connection, spec, pyodbc.Error)
            for spec in specs
        ]
    except BaseException:
        try:
            connection.close()
        except Exception:
            # Keep the read failure as the primary error if cleanup also fails.
            pass
        raise
    try:
        connection.close()
    except pyodbc.Error as error:
        raise AccessReadError(
            "Access接続を終了できませんでした。",
            diagnostic=_odbc_diagnostic(error, "Access接続を閉じる"),
        ) from error
    return tables


def read_tables(
    path: Path,
    specs: list[dict[str, Any]],
    on_replaced: Callable[[str, str, int], None] | None = None,
) -> list[list[dict[str, Any]]]:
    """Run table reads in the bundled runtime and restore ODBC value types."""
    if not ACCESS_PYTHON.is_file():
        raise AccessReadError(
            "32ビット Python がありません。持ち込んだ一式の、esona のメニューの「trial を起動」を実行してください。",
            diagnostic=_diagnostic("AccessPythonNotFound", "32ビットPythonの確認"),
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
        raise AccessReadError(
            "Accessの読み取りに時間がかかりすぎたため中断しました。",
            diagnostic=_diagnostic(type(error).__name__, "32ビットPythonの実行"),
        ) from error
    except OSError as error:
        raise AccessReadError(
            "32ビット Python を起動できませんでした。esona のメニューの「trial を起動」を確認してください。",
            diagnostic=_diagnostic(type(error).__name__, "32ビットPythonの起動"),
        ) from error

    try:
        output = completed.stdout
        if isinstance(output, bytes):
            output = output.decode("utf-8")
        response = json.loads(output)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, AttributeError) as error:
        raise AccessReadError(
            "32ビット Python から正しい読み取り結果を受け取れませんでした。",
            diagnostic=_diagnostic(type(error).__name__, "32ビットPythonの応答確認"),
        ) from error
    if completed.returncode != 0:
        error_response = response.get("error") if isinstance(response, dict) else None
        diagnostic = None
        if isinstance(error_response, dict):
            diagnostic = _validated_diagnostic(error_response.get("diagnostic"))
        raise AccessReadError(
            "32ビット Python で Access を読み取れませんでした。",
            diagnostic=diagnostic,
        )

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
    for table, column, count in _validated_replacements(response.get("replacements"), specs):
        if on_replaced is not None:
            on_replaced(table, column, count)
    return decoded


def _validated_replacements(
    value: Any, specs: list[dict[str, Any]],
) -> list[tuple[str, str, int]]:
    if value is None:
        return []
    columns_by_table = {spec["table"]: set(spec["select_columns"]) for spec in specs}
    if not isinstance(value, list):
        raise AccessReadError("32ビット Python から正しい読み取り結果を受け取れませんでした。")
    validated = []
    for item in value:
        if (not isinstance(item, dict)
                or item.get("table") not in columns_by_table
                or item.get("column") not in columns_by_table[item["table"]]
                or not isinstance(item.get("count"), int)
                or isinstance(item.get("count"), bool)
                or item["count"] <= 0):
            raise AccessReadError("32ビット Python から正しい読み取り結果を受け取れませんでした。")
        validated.append((item["table"], item["column"], item["count"]))
    return validated


def _validated_diagnostic(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None

    def bounded_text(key: str, limit: int) -> str | None:
        raw = value.get(key)
        if isinstance(raw, str) and len(raw) <= limit:
            return raw
        return None

    error_type = bounded_text("error_type", 120)
    stage = bounded_text("stage", 120)
    columns = value.get("columns")
    if not isinstance(columns, list) or len(columns) > 100:
        columns = []
    else:
        columns = [
            column for column in columns
            if isinstance(column, str) and len(column) <= 128
        ]
    sqlstate = bounded_text("sqlstate", 5)
    if sqlstate is not None and not (len(sqlstate) == 5 and sqlstate.isalnum()):
        sqlstate = None
    native_error = value.get("native_error")
    if isinstance(native_error, bool) or not isinstance(native_error, int):
        native_error = None
    return {
        "error_type": error_type,
        "sqlstate": sqlstate,
        "native_error": native_error,
        "stage": stage,
        "table": bounded_text("table", 128),
        "columns": columns,
    }


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    try:
        request = json.load(sys.stdin)
        if not isinstance(request, dict) or not isinstance(request.get("path"), str):
            raise AccessReadError("Accessの読み取り指定が正しくありません。")
        specs = _validate_specs(request.get("tables"))
        tables = _read_tables(request["path"], specs)
        result = {
            "tables": _encode_value(tables),
            "replacements": _count_replacements(specs, tables),
        }
        response = json.dumps(result, ensure_ascii=False)
        status = 0
    except AccessReadError as error:
        diagnostic = error.diagnostic or _diagnostic(type(error).__name__, "Access読み取り")
        response = json.dumps({
            "error": {"message": str(error), "diagnostic": diagnostic},
        }, ensure_ascii=False)
        status = 1
    except Exception as error:
        response = json.dumps({
            "error": {
                "message": "Accessの読み取り中にエラーが発生しました。",
                "diagnostic": _diagnostic(type(error).__name__, "Access読み取り"),
            },
        }, ensure_ascii=False)
        status = 1
    sys.stdout.write(response)
    return status


if __name__ == "__main__" and "--read" in sys.argv:
    raise SystemExit(main())
