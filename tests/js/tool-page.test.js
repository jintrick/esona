import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// ツールのページ（app/templates/tool_page.html）の利用者選択から、ページの data-tool-popup で指定した計算を開く。
beforeEach(() => {
  delete window.ResidentChoice;
  delete window.CalcPopup;
  delete window.Bmi;
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

describe("tool page", () => {
  it("opens the calculation named on the page when a resident is chosen, without leaving the page", async () => {
    document.body.innerHTML = `
      <div data-tool-page data-tool-popup="Bmi">
        <div data-resident-choice></div>
      </div>`;
    const initialize = vi.fn();
    const open = vi.fn();
    window.ResidentChoice = { initialize };
    window.CalcPopup = {};
    window.Bmi = { open };
    const before = window.location.href;

    await import("../../app/static/js/tool-page.js");
    document.querySelector("[data-resident-choice]").dispatchEvent(
      new window.CustomEvent("resident-selected", { detail: 1001 }),
    );

    expect(initialize).toHaveBeenCalledWith(document.querySelector("[data-resident-choice]"));
    expect(open).toHaveBeenCalledWith(1001);
    expect(window.location.href).toBe(before);
  });
});
