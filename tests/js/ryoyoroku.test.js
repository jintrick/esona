import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// 療養録（完全版）のポップアップ（app/static/js/ryoyoroku.js）。
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const ok = (url) => Promise.resolve({
  ok: true, text: () => Promise.resolve(`<div data-resident="${url.split("/").pop()}"></div>`),
});

async function setUp(fetchImpl = ok) {
  document.body.innerHTML = `
    <button type="button" data-ryoyoroku-open="1003">開く</button>
    <dialog id="ryoyoroku-dialog">
      <form method="dialog"><h2 data-dialog-title></h2><button type="submit">閉じる</button></form>
      <div class="dialog__content" id="ryoyoroku-content" data-ryoyoroku-url-prefix="/tools/ryoyoroku/"></div>
    </dialog>`;
  const dialog = document.querySelector("dialog");
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  vi.stubGlobal("fetch", vi.fn(fetchImpl));
  vi.resetModules();
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/ryoyoroku.js");
  const shown = () => document.querySelector("[data-resident]")?.dataset.resident;
  return { dialog, shown, content: document.getElementById("ryoyoroku-content") };
}

beforeEach(() => {
  delete window.DialogContent;
  delete window.Ryoyoroku;
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("ryoyoroku popup", () => {
  it("opens another resident after closing, and the button opens its own resident", async () => {
    const { dialog, shown } = await setUp();
    await window.Ryoyoroku.open(1001);
    expect(shown()).toBe("1001");
    dialog.close();

    await window.Ryoyoroku.open(1002);
    expect(dialog.open).toBe(true);
    expect(shown()).toBe("1002");
    dialog.close();

    document.querySelector("[data-ryoyoroku-open]").click();
    await flush();
    expect(shown()).toBe("1003");
  });

  it("ignores another resident while loading", async () => {
    const { shown } = await setUp();
    const first = window.Ryoyoroku.open(1001);
    window.Ryoyoroku.open(1002);
    await first;
    await flush();

    expect(shown()).toBe("1001");
  });

  it("shows the reason when the values cannot be read", async () => {
    const { content } = await setUp(() => Promise.resolve({ ok: false, text: () => Promise.resolve("読めません") }));

    await window.Ryoyoroku.open(1001);

    expect(content.textContent).toBe("読めません");
  });
});
