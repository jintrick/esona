"""Shared parsers for numeric and date text values across Access import and DB migrations."""
from __future__ import annotations

import datetime as dt
import math
import re
import unicodedata
from decimal import Decimal
from typing import Any

# 数として読む文字（符号・小数点つきの10進数だけ。指数表記や桁区切りは読まない）。
_NUMBER_TEXT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")


def parse_number_value(raw: Any) -> int | float | None:
    """Parse a numeric value or NFKC numeric text into int, float, or None.

    Empty strings and None return None. Invalid formats or non-finite values raise ValueError.
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        text = unicodedata.normalize("NFKC", raw).strip()
        if not text:
            return None
        if not _NUMBER_TEXT.fullmatch(text):
            raise ValueError("invalid number format")
        raw = Decimal(text)
    if isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal)):
        raise ValueError("invalid number type")
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("invalid number value") from error
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return int(value) if value.is_integer() else value


def parse_date_text(raw: Any) -> str | None:
    """Parse a date string (YYYY/M/D, YYYY-M-D, YYYY.M.D, or YYYY年M月D日) into ISO YYYY-MM-DD."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("invalid date text type")
    value = raw.strip()
    if not value:
        return None
    match = re.fullmatch(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})", value)
    if match is None:
        match = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日?", value)
    if match is None:
        raise ValueError("invalid date text format")
    parsed = dt.date(*(int(part) for part in match.groups()))
    return parsed.isoformat()
