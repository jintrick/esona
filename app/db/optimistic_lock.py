"""Claim the version a user opened before committing changes to a record."""

from typing import Any

from psycopg2 import sql


class SaveConflict(Exception):
    """The version submitted by the editor cannot be saved."""


def advance_version(
    cursor: Any,
    table: str,
    keys: dict[str, int | str | None],
    expected_version: int | None,
) -> None:
    """Advance the matching row in the caller's write transaction."""
    if expected_version is None:
        raise SaveConflict
    conditions = sql.SQL(" AND ").join(
        sql.SQL("{} IS NULL").format(sql.Identifier(column)) if value is None
        else sql.SQL("{} = %s").format(sql.Identifier(column))
        for column, value in keys.items()
    )
    cursor.execute(
        sql.SQL("UPDATE {} SET version = version + 1 WHERE {} AND version = %s").format(
            sql.Identifier(table), conditions,
        ),
        (*[value for value in keys.values() if value is not None], expected_version),
    )
    if cursor.rowcount != 1:
        raise SaveConflict
