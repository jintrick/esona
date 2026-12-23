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
    vi.stubGlobal("ResidentPicker", { initialize });
    const fetchMock = vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <h2 class="dialog__title">看護サマリー：利用者を選ぶ</h2>
      <div class="picker" data-picker><input type="text" data-picker-query></div>` });
    vi.stubGlobal("fetch", fetchMock);
    await loadScripts();

    document.querySelector("[data-picker-url]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));

    expect(String(fetchMock.mock.calls[0][0])).toBe("/ns_summary/pick");
    expect(content.querySelector("[data-picker]")).not.toBeNull();
    expect(dialog.querySelector("[data-dialog-title]").textContent).toContain("看護サマリー");
    expect(content.querySelector(".dialog__title")).toBeNull();
    expect(initialize).toHaveBeenCalledWith(content);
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
