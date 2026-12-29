import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function dashboardPage() {
  document.body.innerHTML = `
    <main>
      <button type="button" data-picker-url='"/ns_summary/pick"'>看護サマリー</button>
      <dialog data-picker-dialog>
        <form method="dialog"><h2 data-dialog-title></h2><button type="submit">閉じる</button></form>
        <div class="dialog__content" data-picker-dialog-content></div>
      </dialog>
    </main>`;
  const dialog = document.querySelector("[data-picker-dialog]");
  dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
  dialog.close = vi.fn(() => dialog.removeAttribute("open"));
  return dialog;
}

async function loadScripts() {
  vi.resetModules();
  await import("../../app/static/js/wizard.js");
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/dashboard.js");
}

describe("dashboard resident picker dialog", () => {
  it("loads the picker of the pressed form into the dialog and opens it", async () => {
    const dialog = dashboardPage();
    const content = dialog.querySelector("[data-picker-dialog-content]");
    const initialize = vi.fn();
    vi.stubGlobal("ResidentChoice", { initialize });
    const fetchMock = vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <h2 class="dialog__title">看護サマリー：利用者を選ぶ</h2>
      <div data-records-slug="ns_summary"><div data-resident-choice></div></div>` });
    vi.stubGlobal("fetch", fetchMock);
    await loadScripts();

    document.querySelector("[data-picker-url]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));

    expect(String(fetchMock.mock.calls[0][0])).toBe("/ns_summary/pick");
    expect(content.querySelector("[data-resident-choice]")).not.toBeNull();
    expect(dialog.querySelector("[data-dialog-title]").textContent).toContain("看護サマリー");
    expect(content.querySelector(".dialog__title")).toBeNull();
    expect(initialize).toHaveBeenCalledWith(content);
  });

  it("moves to the records list of the form for the resident picked in the popup", async () => {
    const dialog = dashboardPage();
    const content = dialog.querySelector("[data-picker-dialog-content]");
    const initialize = vi.fn();
    const assign = vi.fn();
    vi.stubGlobal("ResidentChoice", { initialize });
    vi.stubGlobal("location", { ...window.location, assign });
    // 前のテストで読み込んだスクリプトの click も走るので、どの呼び出しにも同じ断片を返す
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, status: 200, text: async () => `
      <h2 class="dialog__title">看護サマリー：利用者を選ぶ</h2>
      <div data-records-slug="ns_summary"><div data-resident-choice></div></div>` }));
    await loadScripts();

    document.querySelector("[data-picker-url]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));
    content.querySelector("[data-resident-choice]").dispatchEvent(
      new window.CustomEvent("resident-selected", { bubbles: true, detail: 421 }),
    );

    expect(initialize).toHaveBeenCalledWith(content);
    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith("/residents/421/ns_summary");
  });

  it("keeps the page and shows a notice in the open dialog when loading fails", async () => {
    const dialog = dashboardPage();
    const content = dialog.querySelector("[data-picker-dialog-content]");
    const before = window.location.href;
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 500, text: async () => "一時的なエラーです。" }));
    await loadScripts();

    document.querySelector("[data-picker-url]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));

    expect(content.textContent).toBe("一時的なエラーです。");
    expect(window.location.href).toBe(before);
    expect(document.querySelector("[data-picker-url]")).not.toBeNull();
  });

  it("closes through requestClose and leaves the dashboard as it was", async () => {
    const dialog = dashboardPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => "<p>一覧</p>" }));
    await loadScripts();
    document.querySelector("[data-picker-url]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));

    // requestClose を通ると cancel が発火する（docs/ui-guidelines.md 6.4）。直接 close() するだけでは発火しない。
    const cancelled = vi.fn();
    dialog.addEventListener("cancel", cancelled);
    dialog.querySelector('form[method="dialog"]').requestSubmit();

    expect(cancelled).toHaveBeenCalledTimes(1);
    expect(dialog.close).toHaveBeenCalled();
    expect(dialog.open).toBe(false);
    expect(document.querySelector("[data-picker-url]")).not.toBeNull();
  });
});

describe("dashboard picker with a screen to move to", () => {
  it("moves to the screen of the fragment's url prefix for the resident picked", async () => {
    const dialog = dashboardPage();
    const content = dialog.querySelector("[data-picker-dialog-content]");
    const assign = vi.fn();
    vi.stubGlobal("ResidentChoice", { initialize: vi.fn() });
    vi.stubGlobal("location", { ...window.location, assign });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, status: 200, text: async () => `
      <h2 class="dialog__title">クレアチニンクリアランスの計算：利用者を選ぶ</h2>
      <div data-resident-url-prefix="/tools/creatinine-clearance/"><div data-resident-choice></div></div>` }));
    await loadScripts();

    document.querySelector("[data-picker-url]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));
    content.querySelector("[data-resident-choice]").dispatchEvent(
      new window.CustomEvent("resident-selected", { bubbles: true, detail: 421 }),
    );

    expect(assign).toHaveBeenCalledWith("/tools/creatinine-clearance/421");
  });
});
