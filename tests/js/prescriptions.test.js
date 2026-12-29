import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// 処方薬の表のポップアップ（app/static/js/prescriptions.js）。
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const fragment = (page) => `<div data-page="${page}">
  <button type="button" data-prescriptions-page="${page - 1}"${page === 0 ? " disabled" : ""}>前</button>
  <button type="button" data-prescriptions-page="${page + 1}">次</button></div>`;
const ok = (url) => Promise.resolve({
  ok: true, text: () => Promise.resolve(fragment(Number(new window.URL(url, "http://x").searchParams.get("page")))),
});

async function setUp(fetchImpl = ok) {
  document.body.innerHTML = `
    <dialog id="prescriptions-dialog">
      <form method="dialog"><h2 data-dialog-title></h2><button type="submit">閉じる</button></form>
      <div class="dialog__content" id="prescriptions-content" data-prescriptions-url-prefix="/tools/prescriptions/"></div>
    </dialog>`;
  const dialog = document.querySelector("dialog");
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  const fetchMock = vi.fn(fetchImpl);
  vi.stubGlobal("fetch", fetchMock);
  vi.resetModules();
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/prescriptions.js");
  return { dialog, fetchMock, content: document.getElementById("prescriptions-content") };
}

const urls = (mock) => mock.mock.calls.map(([url]) => url);

beforeEach(() => {
  delete window.DialogContent;
  delete window.Prescriptions;
  window.history.replaceState({}, "", "/");
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("prescriptions popup", () => {
  it("replaces the table when moving to the next and previous period", async () => {
    const { fetchMock, content } = await setUp();
    await window.Prescriptions.open(1001);

    content.querySelector('[data-prescriptions-page="1"]').click();
    await flush();
    expect(content.querySelector("[data-page]").dataset.page).toBe("1");
    content.querySelector('[data-prescriptions-page="0"]').click();
    await flush();

    expect(content.querySelector("[data-page]").dataset.page).toBe("0");
    expect(urls(fetchMock)).toEqual([0, 1, 0].map((n) => `/tools/prescriptions/1001?page=${n}`));
  });

  it("passes the base date of the page to the fragment", async () => {
    window.history.replaceState({}, "", "/?as_of=2026-09-01");
    const { fetchMock } = await setUp();

    await window.Prescriptions.open(1001);

    expect(urls(fetchMock)).toEqual(["/tools/prescriptions/1001?page=0&as_of=2026-09-01"]);
  });

  it("ignores another resident while loading, and starts from the first period after closing", async () => {
    const { dialog, fetchMock, content } = await setUp();
    const first = window.Prescriptions.open(1001);
    window.Prescriptions.open(1002);
    await first;
    expect(urls(fetchMock)).toEqual(["/tools/prescriptions/1001?page=0"]);

    content.querySelector('[data-prescriptions-page="1"]').click();
    await flush();
    dialog.close();
    await window.Prescriptions.open(1002);

    expect(urls(fetchMock).at(-1)).toBe("/tools/prescriptions/1002?page=0");
  });

  it("shows the error in place of the previous table and can open another resident", async () => {
    let fail = false;
    const { fetchMock, content } = await setUp((url) => (fail
      ? Promise.resolve({ ok: false, text: () => Promise.resolve("処方を読み込めませんでした。") })
      : ok(url)));
    await window.Prescriptions.open(1001);
    fail = true;
    await window.Prescriptions.open(1002);

    expect(content.textContent).toBe("処方を読み込めませんでした。");
    expect(content.querySelector("[data-page]")).toBeNull();
    fail = false;
    await window.Prescriptions.open(1003);
    expect(content.querySelector("[data-page]")).not.toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("is opened from the tool page without the calculation parts", async () => {
    delete window.CalcPopup;
    const open = vi.fn();
    window.ResidentChoice = { initialize: vi.fn() };
    window.Prescriptions = { open };
    document.body.innerHTML = `<div data-tool-page data-tool-popup="Prescriptions"><div data-resident-choice></div></div>`;
    vi.resetModules();
    await import("../../app/static/js/tool-page.js");

    document.querySelector("[data-resident-choice]").dispatchEvent(
      new window.CustomEvent("resident-selected", { detail: 1001 }),
    );

    expect(open).toHaveBeenCalledWith(1001);
  });
});
