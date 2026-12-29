import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// 療養録（完全版）のポップアップ（app/static/js/ryoyoroku.js）。
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const ok = (url) => Promise.resolve({
  ok: true, text: () => Promise.resolve(`<div data-resident="${url.split("/").pop()}">
    <button type="button" data-ryoyoroku-print="/tools/ryoyoroku/print?ptid=${url.split("/").pop()}">印刷</button></div>`),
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
  await import("../../app/static/js/toast.js");
  await import("../../app/static/js/record-actions.js");
  await import("../../app/static/js/ryoyoroku.js");
  const shown = () => document.querySelector("[data-resident]")?.dataset.resident;
  return { dialog, shown, content: document.getElementById("ryoyoroku-content") };
}

beforeEach(() => {
  delete window.DialogContent;
  delete window.Ryoyoroku;
  delete window.Toast;
  delete window.RecordActions;
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

// 「印刷」を押し、隠し iframe の読み込みを body の内容で終わらせる。差し替えるのは読み込みの結果と print だけ。
function startPrint() {
  const button = document.querySelector("[data-ryoyoroku-print]");
  button.click();
  const frame = document.querySelector("iframe[data-print-iframe]");
  const print = vi.fn();
  frame.contentWindow.print = print;
  const load = async (body) => {
    const doc = frame.contentDocument;
    const root = doc.documentElement || doc.appendChild(doc.createElement("html"));
    (doc.body || root.appendChild(doc.createElement("body"))).innerHTML = body;
    frame.dispatchEvent(new Event("load"));
    await flush();
  };
  return { button, print, load };
}

const DOCUMENT = "<article data-print-document></article>";
const warning = () => document.querySelector("#ryoyoroku-dialog .toast--warning");

describe("ryoyoroku print", () => {
  it("prints in place and keeps the popup on the same resident", async () => {
    const { dialog, shown } = await setUp();
    await window.Ryoyoroku.open(1001);

    const { button, print, load } = startPrint();
    await load(DOCUMENT);

    expect(print).toHaveBeenCalledOnce();
    expect(dialog.open).toBe(true);
    expect(shown()).toBe("1001");
    expect(button.disabled).toBe(false);
  });

  it("warns inside the popup without printing when there is no document, and clears it on retry", async () => {
    const { shown } = await setUp();
    await window.Ryoyoroku.open(1001);

    const failed = startPrint();
    await failed.load("<p>読み込めません</p>");

    expect(failed.print).not.toHaveBeenCalled();
    expect(warning()).not.toBeNull();
    expect(shown()).toBe("1001");
    expect(failed.button.disabled).toBe(false);

    const retried = startPrint();
    await retried.load(DOCUMENT);

    expect(retried.print).toHaveBeenCalledOnce();
    expect(warning()).toBeNull();
  });

  it("does not print after the popup is closed while loading", async () => {
    const { dialog } = await setUp();
    await window.Ryoyoroku.open(1001);

    const { print, load } = startPrint();
    dialog.close();
    await load(DOCUMENT);

    expect(print).not.toHaveBeenCalled();
  });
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
