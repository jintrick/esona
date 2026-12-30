"""ページごとのファビコン・Web App Manifest 用アイコンの設定と配信。"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

from PIL import Image, UnidentifiedImageError
import psycopg2

from app import db
from app.calendars import CALENDARS
from app.db.optimistic_lock import SaveConflict, advance_version

ICON_SIZES = (192, 512)
_ALLOWED_FORMATS = {"PNG", "ICO"}
_SVG_NAMESPACE = "http://www.w3.org/2000/svg"
_SVG_ROOT_TAG = f"{{{_SVG_NAMESPACE}}}svg"
_INVALID_FORMAT_MESSAGE = "ICO、PNG、または SVG 形式の画像を選んでください。"


@dataclass(frozen=True)
class PageIconTarget:
    key: str
    title: str
    start_url: str
    scope: str


class InvalidIconError(ValueError):
    """受け付けられないアイコン画像が渡された。"""


HOME_PAGE_KEY = "home"
TOOLS_PAGE_KEY = "tools"


def calendar_page_key(calendar_key: str) -> str:
    return f"calendar_{calendar_key}"


def list_targets() -> tuple[PageIconTarget, ...]:
    return (
        # ホームのどのグループのページ（/home/<番号>）にも、同じアイコンを使う。
        PageIconTarget(
            key=HOME_PAGE_KEY,
            title="ホーム",
            start_url="/home/",
            scope="/home/",
        ),
        *(
            PageIconTarget(
                key=calendar_page_key(cal.key),
                title=cal.title,
                start_url=f"/calendars/{cal.key}",
                scope=f"/calendars/{cal.key}",
            )
            for cal in CALENDARS.values()
        ),
        PageIconTarget(
            key=TOOLS_PAGE_KEY,
            title="ツール",
            start_url="/tools/",
            scope="/tools/",
        ),
    )


def get_target(page_key: str) -> PageIconTarget | None:
    for target in list_targets():
        if target.key == page_key:
            return target
    return None


def _render_square_png(image: Image.Image, target_size: int) -> bytes:
    rgba = image.convert("RGBA")
    width, height = rgba.size
    if width <= 0 or height <= 0:
        raise InvalidIconError("画像のサイズが不正です。")
    scale = min(target_size / width, target_size / height)
    new_width = max(1, round(width * scale))
    new_height = max(1, round(height * scale))
    resized = rgba.resize((new_width, new_height), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
    offset = ((target_size - new_width) // 2, (target_size - new_height) // 2)
    canvas.paste(resized, offset, resized)
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def convert_icon_image(data: bytes) -> tuple[bytes, bytes]:
    """ICO または PNG のバイト列を検証し、(192px PNG, 512px PNG) へ変換する。"""
    if not data:
        raise InvalidIconError("画像ファイルを選んでください。")
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in _ALLOWED_FORMATS:
                raise InvalidIconError(_INVALID_FORMAT_MESSAGE)
            if img.format == "ICO":
                sizes = img.info.get("sizes")
                if sizes:
                    max_size = max(sizes, key=lambda s: s[0] * s[1])
                    if img.size != max_size:
                        img.size = max_size
            img.load()
            return _render_square_png(img, 192), _render_square_png(img, 512)
    except InvalidIconError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise InvalidIconError(_INVALID_FORMAT_MESSAGE) from exc


def validate_svg_icon(data: bytes) -> bytes:
    """SVG のバイト列を XML として検証し、元のバイト列をそのまま返す。"""
    if not data:
        raise InvalidIconError("画像ファイルを選んでください。")
    try:
        # 標準の ElementTree は外部エンティティを展開せず、未定義/外部エンティティ参照を ParseError にする。
        root = ET.fromstring(data)
    except (ET.ParseError, UnicodeDecodeError, LookupError, ValueError) as exc:
        raise InvalidIconError(_INVALID_FORMAT_MESSAGE) from exc
    if root.tag != _SVG_ROOT_TAG:
        raise InvalidIconError(_INVALID_FORMAT_MESSAGE)
    return data


def _prepare_icon_columns(data: bytes) -> tuple[bytes | None, bytes | None, bytes | None]:
    """内容から ICO/PNG または SVG を判定し、(icon_192, icon_512, icon_svg) を返す。"""
    if not data:
        raise InvalidIconError("画像ファイルを選んでください。")
    try:
        icon_192, icon_512 = convert_icon_image(data)
        return icon_192, icon_512, None
    except InvalidIconError:
        pass
    return None, None, validate_svg_icon(data)


def list_icon_metadata() -> dict[str, dict[str, Any]]:
    with db.app_cursor() as cur:
        cur.execute("SELECT page_key, version, updated_at, (icon_svg IS NOT NULL) AS is_svg FROM page_icon")
        return {
            row["page_key"]: {
                "page_key": row["page_key"],
                "version": int(row["version"]),
                "updated_at": row["updated_at"],
                "is_svg": bool(row["is_svg"]),
            }
            for row in cur.fetchall()
        }


def get_icon_metadata(page_key: str) -> dict[str, Any] | None:
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT page_key, version, updated_at, (icon_svg IS NOT NULL) AS is_svg "
            "FROM page_icon WHERE page_key = %s",
            (page_key,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "page_key": row["page_key"],
            "version": int(row["version"]),
            "updated_at": row["updated_at"],
            "is_svg": bool(row["is_svg"]),
        }


def get_icon_binary(page_key: str, size: int) -> bytes | None:
    if size not in ICON_SIZES:
        return None
    col = "icon_192" if size == 192 else "icon_512"
    with db.app_cursor() as cur:
        cur.execute(f"SELECT {col} FROM page_icon WHERE page_key = %s", (page_key,))
        row = cur.fetchone()
        if row is None or row[col] is None:
            return None
        return bytes(row[col])


def get_svg_icon_binary(page_key: str) -> bytes | None:
    with db.app_cursor() as cur:
        cur.execute("SELECT icon_svg FROM page_icon WHERE page_key = %s", (page_key,))
        row = cur.fetchone()
        if row is None or row["icon_svg"] is None:
            return None
        return bytes(row["icon_svg"])


def save_icon(page_key: str, data: bytes, *, expected_version: int | None) -> int:
    """ページアイコンを保存し、新しい version を返す。競合時は SaveConflict を送出する。"""
    if get_target(page_key) is None:
        raise LookupError(f"未定義のページです: {page_key}")
    icon_192, icon_512, icon_svg = _prepare_icon_columns(data)
    if expected_version is None or expected_version < 0:
        raise SaveConflict
    db_192 = psycopg2.Binary(icon_192) if icon_192 is not None else None
    db_512 = psycopg2.Binary(icon_512) if icon_512 is not None else None
    db_svg = psycopg2.Binary(icon_svg) if icon_svg is not None else None
    with db.app_cursor() as cur:
        if expected_version == 0:
            cur.execute(
                "INSERT INTO page_icon (page_key, icon_192, icon_512, icon_svg, version, updated_at) "
                "VALUES (%s, %s, %s, %s, 1, now()) ON CONFLICT (page_key) DO NOTHING",
                (page_key, db_192, db_512, db_svg),
            )
            if cur.rowcount != 1:
                raise SaveConflict
            return 1
        advance_version(cur, "page_icon", {"page_key": page_key}, expected_version)
        cur.execute(
            "UPDATE page_icon SET icon_192 = %s, icon_512 = %s, icon_svg = %s, updated_at = now() "
            "WHERE page_key = %s RETURNING version",
            (db_192, db_512, db_svg, page_key),
        )
        row = cur.fetchone()
        return int(row["version"])
