"""ページごとのアイコン設定（favicon / Web App Manifest）の振る舞いテスト。"""

from __future__ import annotations

import io

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app import config, db
from app.main import app


@pytest.fixture(scope="module")
def client():
    assert config.imedic_db().name == "imedic_dev"
    assert config.app_db().name.startswith("esona_app_test")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_page_icons(client):
    db.init_app_db()
    with db.app_cursor() as cur:
        cur.execute("DELETE FROM page_icon")
    yield
    with db.app_cursor() as cur:
        cur.execute("DELETE FROM page_icon")


def _make_png(color: tuple[int, int, int, int], size: tuple[int, int] = (64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_multisize_ico(
    small_color: tuple[int, int, int, int],
    large_color: tuple[int, int, int, int],
) -> bytes:
    small = Image.new("RGBA", (16, 16), small_color)
    large = Image.new("RGBA", (256, 256), large_color)
    buf = io.BytesIO()
    large.save(buf, format="ICO", append_images=[small])
    return buf.getvalue()


def _make_jpeg(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="JPEG")
    return buf.getvalue()


def test_settings_icons_page(client):
    res = client.get("/settings/icons")
    assert res.status_code == 200
    soup = BeautifulSoup(res.text, "html.parser")
    assert soup.select_one('tr#item-calendar_admissions form[action="/settings/icons/calendar_admissions"]') is not None
    assert soup.select_one('tr#item-calendar_visits form[action="/settings/icons/calendar_visits"]') is not None


def test_upload_png_sets_favicon_and_manifest(client):
    green = (0, 200, 0, 255)
    res = client.post(
        "/settings/icons/calendar_admissions",
        data={"version": "0"},
        files={"icon_file": ("green.png", _make_png(green), "image/png")},
        follow_redirects=False,
    )
    assert res.status_code == 303

    for size in (192, 512):
        icon_res = client.get(f"/page-icons/calendar_admissions/icon-{size}.png")
        assert icon_res.status_code == 200
        assert icon_res.headers["content-type"] == "image/png"
        assert icon_res.headers["cache-control"] == "no-cache"
        with Image.open(io.BytesIO(icon_res.content)) as img:
            assert img.size == (size, size)
            assert img.convert("RGBA").getpixel((size // 2, size // 2)) == green

    cal_res = client.get("/calendars/admissions")
    assert cal_res.status_code == 200
    soup = BeautifulSoup(cal_res.text, "html.parser")
    icon_link = soup.select_one('head link[rel="icon"]')
    manifest_link = soup.select_one('head link[rel="manifest"]')
    assert icon_link is not None
    assert manifest_link is not None

    linked_icon = client.get(icon_link["href"])
    assert linked_icon.status_code == 200
    assert linked_icon.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(linked_icon.content)) as img:
        assert img.convert("RGBA").getpixel((img.width // 2, img.height // 2)) == green

    linked_manifest = client.get(manifest_link["href"])
    assert linked_manifest.status_code == 200
    assert linked_manifest.headers["content-type"].startswith("application/manifest+json")
    manifest = linked_manifest.json()
    assert manifest["start_url"] == "/calendars/admissions"
    for entry in manifest["icons"]:
        res_icon = client.get(entry["src"])
        assert res_icon.status_code == 200
        with Image.open(io.BytesIO(res_icon.content)) as img:
            assert img.convert("RGBA").getpixel((img.width // 2, img.height // 2)) == green


def test_home_icon_is_shared_by_all_groups(client):
    with db.app_cursor() as cur:
        cur.execute("INSERT INTO home_group (name, position) VALUES ('アイコン確認', 999) RETURNING id")
        group_id = cur.fetchone()["id"]
    try:
        res = client.post(
            "/settings/icons/home",
            data={"version": "0"},
            files={"icon_file": ("home.png", _make_png((0, 0, 200, 255)), "image/png")},
            follow_redirects=False,
        )
        assert res.status_code == 303

        manifests = set()
        for url in ("/home/0", f"/home/{group_id}"):
            page = client.get(url, follow_redirects=False)
            assert page.status_code == 200
            soup = BeautifulSoup(page.text, "html.parser")
            assert client.get(soup.select_one('head link[rel="icon"]')["href"]).status_code == 200
            manifests.add(soup.select_one('head link[rel="manifest"]')["href"])
        assert len(manifests) == 1

        # インストールしたアプリの開始 URL は、適用範囲の中にあり、覚えたグループのページへ移る。
        manifest = client.get(manifests.pop()).json()
        assert manifest["start_url"].startswith(manifest["scope"])
        client.cookies.set("esona_home_group", str(group_id))
        start = client.get(manifest["start_url"], follow_redirects=False)
        assert (start.status_code, start.headers["location"]) == (303, f"/home/{group_id}")
    finally:
        client.cookies.clear()
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM home_group WHERE id = %s", (group_id,))


def test_upload_multisize_ico_uses_largest_image_and_upscales(client):
    red = (255, 0, 0, 255)
    blue = (0, 0, 255, 255)
    ico_bytes = _make_multisize_ico(small_color=red, large_color=blue)

    res = client.post(
        "/settings/icons/calendar_visits",
        data={"version": "0"},
        files={"icon_file": ("visits.ico", ico_bytes, "image/x-icon")},
        follow_redirects=False,
    )
    assert res.status_code == 303

    icon_512 = client.get("/page-icons/calendar_visits/icon-512.png")
    assert icon_512.status_code == 200
    with Image.open(io.BytesIO(icon_512.content)) as img:
        assert img.size == (512, 512)
        assert img.convert("RGBA").getpixel((256, 256)) == blue


def test_two_calendars_have_distinct_manifests(client):
    client.post(
        "/settings/icons/calendar_admissions",
        data={"version": "0"},
        files={"icon_file": ("a.png", _make_png((10, 20, 30, 255)), "image/png")},
        follow_redirects=False,
    )
    client.post(
        "/settings/icons/calendar_visits",
        data={"version": "0"},
        files={"icon_file": ("v.png", _make_png((40, 50, 60, 255)), "image/png")},
        follow_redirects=False,
    )

    m_adm = client.get("/page-icons/calendar_admissions/manifest.webmanifest")
    m_vis = client.get("/page-icons/calendar_visits/manifest.webmanifest")
    assert m_adm.status_code == 200
    assert m_vis.status_code == 200
    assert m_adm.headers["content-type"].startswith("application/manifest+json")

    adm = m_adm.json()
    vis = m_vis.json()
    assert adm["id"] == "/calendars/admissions"
    assert adm["start_url"] == "/calendars/admissions"
    assert adm["scope"] == "/calendars/admissions"
    assert vis["id"] == "/calendars/visits"
    assert vis["start_url"] == "/calendars/visits"
    assert vis["scope"] == "/calendars/visits"
    assert {icon["sizes"] for icon in adm["icons"]} == {"192x192", "512x512"}
    assert adm["icons"][0]["src"] != vis["icons"][0]["src"]


def test_replace_icon_advances_version_and_detects_concurrent_save(client):
    red = (220, 0, 0, 255)
    blue = (0, 0, 220, 255)
    green = (0, 220, 0, 255)

    r1 = client.post(
        "/settings/icons/calendar_admissions",
        data={"version": "0"},
        files={"icon_file": ("red.png", _make_png(red), "image/png")},
        follow_redirects=False,
    )
    assert r1.status_code == 303
    cal1 = client.get("/calendars/admissions")
    href1 = BeautifulSoup(cal1.text, "html.parser").select_one('head link[rel="icon"]')["href"]

    r2 = client.post(
        "/settings/icons/calendar_admissions",
        data={"version": "1"},
        files={"icon_file": ("blue.png", _make_png(blue), "image/png")},
        follow_redirects=False,
    )
    assert r2.status_code == 303

    cal2 = client.get("/calendars/admissions")
    href2 = BeautifulSoup(cal2.text, "html.parser").select_one('head link[rel="icon"]')["href"]
    assert href2 != href1
    linked_icon = client.get(href2)
    assert linked_icon.status_code == 200
    with Image.open(io.BytesIO(linked_icon.content)) as img:
        assert img.convert("RGBA").getpixel((img.width // 2, img.height // 2)) == blue

    stale = client.post(
        "/settings/icons/calendar_admissions",
        data={"version": "1"},
        files={"icon_file": ("green.png", _make_png(green), "image/png")},
        follow_redirects=False,
    )
    assert stale.status_code == 409
    stale_soup = BeautifulSoup(stale.text, "html.parser")
    assert stale_soup.select_one('[data-ui="save_conflict"]') is not None
    assert stale_soup.select_one("tr#item-calendar_admissions .msg--error") is not None

    icon_res = client.get("/page-icons/calendar_admissions/icon-192.png")
    with Image.open(io.BytesIO(icon_res.content)) as img:
        assert img.convert("RGBA").getpixel((96, 96)) == blue


def test_rejects_invalid_and_unsupported_files(client):
    red = (220, 0, 0, 255)
    client.post(
        "/settings/icons/calendar_admissions",
        data={"version": "0"},
        files={"icon_file": ("red.png", _make_png(red), "image/png")},
        follow_redirects=False,
    )

    for filename, payload, mime in [
        ("note.txt", b"not an image", "text/plain"),
        ("photo.jpg", _make_jpeg((255, 255, 0)), "image/jpeg"),
    ]:
        bad = client.post(
            "/settings/icons/calendar_admissions",
            data={"version": "1"},
            files={"icon_file": (filename, payload, mime)},
            follow_redirects=False,
        )
        assert bad.status_code == 422
        soup = BeautifulSoup(bad.text, "html.parser")
        assert soup.select_one('[data-ui="error_summary"]') is not None
        assert soup.select_one("tr#item-calendar_admissions .msg--error") is not None

    icon_res = client.get("/page-icons/calendar_admissions/icon-192.png")
    with Image.open(io.BytesIO(icon_res.content)) as img:
        assert img.convert("RGBA").getpixel((96, 96)) == red


def test_unconfigured_calendar_has_no_icon_links_and_returns_404(client):
    cal = client.get("/calendars/admissions")
    assert cal.status_code == 200
    soup = BeautifulSoup(cal.text, "html.parser")
    assert soup.select_one('head link[rel="icon"]') is None
    assert soup.select_one('head link[rel="manifest"]') is None

    assert client.get("/page-icons/calendar_admissions/icon-192.png").status_code == 404
    assert client.get("/page-icons/calendar_admissions/icon-512.png").status_code == 404
    assert client.get("/page-icons/calendar_admissions/manifest.webmanifest").status_code == 404
    assert client.get("/page-icons/calendar_unknown/icon-192.png").status_code == 404
    assert client.post(
        "/settings/icons/calendar_unknown",
        data={"version": "0"},
        files={"icon_file": ("a.png", _make_png((1, 2, 3, 255)), "image/png")},
    ).status_code == 404
