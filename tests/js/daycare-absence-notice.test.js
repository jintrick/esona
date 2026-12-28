import { afterEach, beforeAll, expect, it, vi } from "vitest";

let area;

beforeAll(async () => {
  document.body.innerHTML = "<div data-daycare-absence-notice><p>確認しています</p></div>";
  area = document.querySelector("[data-daycare-absence-notice]");
  await import("../../app/static/js/daycare-absence-notice.js");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function showPage() {
  window.dispatchEvent(new Event("pageshow"));
  await vi.waitFor(() => expect(area.textContent).not.toBe("確認しています"));
}

it("shows the count the server returns and asks for a fresh copy each time", async () => {
  const fetchMock = vi.fn(async () => ({ status: 200, text: async () => "<p>未処理の休み連絡が 2 件あります。</p>" }));
  vi.stubGlobal("fetch", fetchMock);

  await showPage();

  expect(area.textContent).toBe("未処理の休み連絡が 2 件あります。");
  expect(fetchMock).toHaveBeenCalledWith("/daycare-absence/notice", { cache: "no-store" });
});

it("shows the server's failure notice when i-MEDIC cannot be read, with no count", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({
    status: 503, text: async () => "<p>休み連絡の件数を読み込めませんでした。</p>",
  })));

  await showPage();

  expect(area.textContent).toBe("休み連絡の件数を読み込めませんでした。");
});

it("says the count could not be read when the response is unexpected or the request fails", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 500, text: async () => "" })));
  await showPage();
  expect(area.textContent).toContain("休み連絡の件数を読み込めませんでした");
  expect(area.querySelector('a[href="/daycare-absence/"]')).not.toBeNull();

  area.innerHTML = "<p>確認しています</p>";
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("network"); }));
  await showPage();
  expect(area.textContent).toContain("休み連絡の件数を読み込めませんでした");
});
