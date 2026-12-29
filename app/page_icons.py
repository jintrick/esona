"""ページごとのファビコン・Web App Manifest 用アイコンの設定と配信。"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

from PIL import Image, UnidentifiedImageError
import psycopg2

from app import db
from app.calendars import CALENDARS
from app.db.optimistic_lock import SaveConflict, advance_version

ICON_SIZES = (192, 512)
_ALLOWED_FORMATS = {"PNG", "ICO"}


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
                raise InvalidIconError("ICO または PNG 形式の画像を選んでください。")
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
        raise InvalidIconError("ICO または PNG 形式の画像を選んでください。") from exc


def list_icon_metadata() -> dict[str, dict[str, Any]]:
    with db.app_cursor() as cur:
        cur.execute("SELECT page_key, version, updated_at FROM page_icon")
        return {
            row["page_key"]: {
                "page_key": row["page_key"],
                "version": int(row["version"]),
                "updated_at": row["updated_at"],
            }
            for row in cur.fetchall()
        }


def get_icon_metadata(page_key: str) -> dict[str, Any] | None:
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT page_key, version, updated_at FROM page_icon WHERE page_key = %s",
            (page_key,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "page_key": row["page_key"],
            "version": int(row["version"]),
            "updated_at": row["updated_at"],
        }


def get_icon_binary(page_key: str, size: int) -> bytes | None:
    if size not in ICON_SIZES:
        return None
    col = "icon_192" if size == 192 else "icon_512"
    with db.app_cursor() as cur:
        cur.execute(f"SELECT {col} FROM page_icon WHERE page_key = %s", (page_key,))
        row = cur.fetchone()
        if row is None:
            return None
        return bytes(row[col])


def save_icon(page_key: str, data: bytes, *, expected_version: int | None) -> int:
    """ページアイコンを保存し、新しい version を返す。競合時は SaveConflict を送出する。"""
    if get_target(page_key) is None:
        raise LookupError(f"未定義のページです: {page_key}")
    icon_192, icon_512 = convert_icon_image(data)
    if expected_version is None or expected_version < 0:
        raise SaveConflict
    with db.app_cursor() as cur:
        if expected_version == 0:
            cur.execute(
                "INSERT INTO page_icon (page_key, icon_192, icon_512, version, updated_at) "
                "VALUES (%s, %s, %s, 1, now()) ON CONFLICT (page_key) DO NOTHING",
                (page_key, psycopg2.Binary(icon_192), psycopg2.Binary(icon_512)),
            )
            if cur.rowcount != 1:
                raise SaveConflict
            return 1
        advance_version(cur, "page_icon", {"page_key": page_key}, expected_version)
        cur.execute(
            "UPDATE page_icon SET icon_192 = %s, icon_512 = %s, updated_at = now() "
            "WHERE page_key = %s RETURNING version",
            (psycopg2.Binary(icon_192), psycopg2.Binary(icon_512), page_key),
        )
        row = cur.fetchone()
        return int(row["version"])
