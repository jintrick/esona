import { afterEach, beforeAll, expect, it, vi } from "vitest";

let area;

beforeAll(async () => {
  document.body.innerHTML = "<div data-daycare-absence-notice></div>";
  area = document.querySelector("[data-daycare-absence-notice]");
  await import("../../app/static/js/daycare-absence-notice.js");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

// ケースごとに表示領域を印で初期化し、その回の取得で印が消えてから確かめる。
async function showPage() {
  area.innerHTML = "<p data-before-load></p>";
  window.dispatchEvent(new Event("pageshow"));
  await vi.waitFor(() => expect(area.querySelector("[data-before-load]")).toBeNull());
}

it("replaces the area with the fragment the server returns, fetched fresh each time", async () => {
  const fetchMock = vi.fn(async () => ({ status: 200, text: async () => '<p data-count="2"></p>' }));
  vi.stubGlobal("fetch", fetchMock);

  await showPage();

  expect(area.querySelector("[data-count]").dataset.count).toBe("2");
  expect(fetchMock).toHaveBeenCalledWith("/daycare-absence/notice", { cache: "no-store" });
});

it("shows the server's fragment when i-MEDIC cannot be read, without a count", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 503, text: async () => "<p data-unreadable></p>" })));

  await showPage();

  expect(area.querySelector("[data-unreadable]")).not.toBeNull();
  expect(area.querySelector("[data-count]")).toBeNull();
});

it("shows a failure notice with a link when the response is unexpected or the request fails", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 500, text: async () => "" })));
  await showPage();
  expect(area.querySelector(".notice--danger a[href='/daycare-absence/']")).not.toBeNull();
  expect(area.querySelector("[data-count]")).toBeNull();

  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("network"); }));
  await showPage();
  expect(area.querySelector(".notice--danger a[href='/daycare-absence/']")).not.toBeNull();
  expect(area.querySelector("[data-count]")).toBeNull();
});
