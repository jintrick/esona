import { afterEach, beforeAll, expect, it, vi } from "vitest";

beforeAll(async () => {
  await import("../../app/static/js/async-notice.js");
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

async function showPage(area) {
  area.innerHTML = "<p data-before-load></p>";
  window.dispatchEvent(new Event("pageshow"));
  await vi.waitFor(() => expect(area.querySelector("[data-before-load]")).toBeNull());
}

it("replaces the area with the fragment the server returns for daycare absence notice", async () => {
  document.body.innerHTML = `
    <div data-async-notice="/daycare-absence/notice"
         data-async-notice-error="休み連絡の件数を読み込めませんでした。"
         data-async-notice-link-href="/daycare-absence/"
         data-async-notice-link-text="デイケア休み連絡を開く"></div>
  `;
  const area = document.querySelector("[data-async-notice]");
  const fetchMock = vi.fn(async () => ({ status: 200, text: async () => '<p data-count="2"></p>' }));
  vi.stubGlobal("fetch", fetchMock);

  await showPage(area);

  expect(area.querySelector("[data-count]").dataset.count).toBe("2");
  expect(fetchMock).toHaveBeenCalledWith("/daycare-absence/notice", { cache: "no-store" });
});

it("shows the server's fragment when status is 503", async () => {
  document.body.innerHTML = `
    <div data-async-notice="/daycare-absence/notice"
         data-async-notice-error="休み連絡の件数を読み込めませんでした。"></div>
  `;
  const area = document.querySelector("[data-async-notice]");
  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 503, text: async () => "<p data-unreadable></p>" })));

  await showPage(area);

  expect(area.querySelector("[data-unreadable]")).not.toBeNull();
});

it("shows a failure notice with a link when response is unexpected or request fails", async () => {
  document.body.innerHTML = `
    <div data-async-notice="/daycare-absence/notice"
         data-async-notice-error="休み連絡の件数を読み込めませんでした。"
         data-async-notice-link-href="/daycare-absence/"
         data-async-notice-link-text="デイケア休み連絡を開く"></div>
  `;
  const area = document.querySelector("[data-async-notice]");

  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 500, text: async () => "" })));
  await showPage(area);
  expect(area.querySelector(".notice--danger a[href='/daycare-absence/']")).not.toBeNull();

  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("network"); }));
  await showPage(area);
  expect(area.querySelector(".notice--danger a[href='/daycare-absence/']")).not.toBeNull();
});

it("hides host when data-async-notice-hide-empty receives whitespace-only response and unhides on non-empty or failure", async () => {
  document.body.innerHTML = `
    <div data-async-notice-host>
      <div data-async-notice="/residents/1/renal-dose-notice"
           data-async-notice-hide-empty
           data-async-notice-error="確認できませんでした。"></div>
    </div>
  `;
  const host = document.querySelector("[data-async-notice-host]");
  const area = document.querySelector("[data-async-notice]");

  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 200, text: async () => "   \n " })));
  await showPage(area);
  expect(host.hidden).toBe(true);
  expect(area.innerHTML).toBe("");

  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 200, text: async () => "<p data-warning></p>" })));
  await showPage(area);
  expect(host.hidden).toBe(false);
  expect(area.querySelector("[data-warning]")).not.toBeNull();

  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 200, text: async () => "" })));
  await showPage(area);
  expect(host.hidden).toBe(true);

  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 500, text: async () => "" })));
  await showPage(area);
  expect(host.hidden).toBe(false);
  expect(area.querySelector(".notice--danger")).not.toBeNull();

  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 503, text: async () => "   " })));
  await showPage(area);
  expect(host.hidden).toBe(false);
  expect(area.querySelector(".notice--danger")).not.toBeNull();
});
