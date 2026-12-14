"""Claim the version a user opened before committing changes to a record."""

from typing import Any

from psycopg2 import sql


class SaveConflict(Exception):
    """The record cannot be saved as the editor submitted it.

    Two cases share this exception and the same response to the editor:
    - the submitted version is no longer the current one (update, delete);
    - a record for the same key was created first by another save (duplicate creation).
      existing_id is then the id of the record that was saved first; otherwise it is None.
    """

    def __init__(self, existing_id: int | None = None) -> None:
        super().__init__(existing_id)
        self.existing_id = existing_id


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
