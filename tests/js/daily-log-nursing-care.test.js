import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

// 施設業務日誌の「看護処置状況を開く」。実物の wizard.js・dialog-content.js・save-form.js・toast.js と、
// daily-log-nursing-care.js を読み込み、fetch だけを差し替える。モジュールは一度だけ読むので、同じ DOM を使い回す。

const COUNT_KEYS = Array.from({ length: 13 }, (_, index) => String(index + 1));
const FRAGMENT = `
<h2 class="dialog__title">火曜日・新館フロア 看護処置状況</h2>
<form method="post" action="/nursing-care-schedule/?dialog=1" class="nursing-care-form" data-save-form data-nursing-care-form>
  <input type="hidden" name="weekday" value="2">
  <input type="hidden" name="floor" value="新館フロア">
  <input type="hidden" name="_save_version" value="3">
  <table class="data-table nursing-care-table">
    <thead><tr><th scope="col">居室</th><th scope="col">利用者</th><th scope="col">点滴</th></tr></thead>
    <tbody><tr><td>101</td><th scope="row">架空 一<input type="hidden" name="resident" value="9101"></th>
      <td><input type="checkbox" name="selected" value="9101:1"></td></tr></tbody>
    <tfoot><tr><th scope="row" colspan="2">保存済み人数</th><td class="num">0人</td></tr></tfoot>
  </table>
  <button type="submit" class="btn" data-ui="save_button" data-save-button>保存する</button>
</form>`;

let dialog;
let content;
let logForm;
let logButton;

beforeAll(async () => {
  document.body.innerHTML = `
    <main>
      <div class="summary-editor">
        <form method="post" data-save-form>
          <input name="procedure_1" value="0">
          <input name="procedure_10" value="2">
          <input name="recreation" value="行事">
          <button type="submit" data-save-button>保存する</button>
        </form>
      </div>
      <button type="button" data-nursing-care-url='"/nursing-care-schedule/?weekday=2&amp;floor=%E6%96%B0%E9%A4%A8&amp;dialog=1"'>看護処置状況を開く</button>
      <dialog class="dialog" data-nursing-care-dialog>
        <form method="dialog" class="dialog__bar"><h2 class="page-title" data-dialog-title></h2><button type="submit" aria-label="閉じる">閉じる</button></form>
        <div class="dialog__content" data-nursing-care-content></div>
      </dialog>
    </main>`;
  const { HTMLDialogElement } = window;
  if (!HTMLDialogElement.prototype.showModal) {
    HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute("open", ""); };
    HTMLDialogElement.prototype.close = function close() { this.removeAttribute("open"); };
  }
  dialog = document.querySelector("[data-nursing-care-dialog]");
  content = document.querySelector("[data-nursing-care-content]");
  logForm = document.querySelector(".summary-editor form");
  logButton = logForm.querySelector("[data-save-button]");
  await import("../../app/static/js/toast.js");
  await import("../../app/static/js/wizard.js");
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/save-form.js");
  await import("../../app/static/js/daily-log-nursing-care.js");
});

beforeEach(() => {
  dialog.removeAttribute("open");
  content.innerHTML = "";
  logForm.reset();
  window.SaveForm.update(logForm);
  document.querySelectorAll(".toast").forEach((element) => element.remove());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function response(status, body = "", headers = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (name) => headers[name] ?? null },
    text: async () => body,
  };
}

function counts(values) {
  return JSON.stringify({ counts: Object.fromEntries(COUNT_KEYS.map((key) => [key, values[key] ?? 0])) });
}

async function flush() {
  for (let i = 0; i < 5; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

async function openPopup(openBody = FRAGMENT, status = 200) {
  const fetchMock = vi.fn().mockResolvedValueOnce(response(status, openBody));
  vi.stubGlobal("fetch", fetchMock);
  document.querySelector("[data-nursing-care-url]").click();
  await flush();
  return fetchMock;
}

function checkBox(value = "9101:1") {
  const box = content.querySelector(`input[value="${value}"]`);
  box.checked = true;
  box.dispatchEvent(new Event("change", { bubbles: true }));
}

function submitPopup() {
  content.querySelector("form[data-nursing-care-form]").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
}

function closeWithButton() {
  dialog.querySelector("form[method=dialog]").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
}

describe("daily log: nursing care popup", () => {
  it("saves in the popup, writes the floor counts into the daily log, and closes without saving the log", async () => {
    const fetchMock = await openPopup();
    checkBox();
    const other = logForm.querySelector('[name="recreation"]');
    other.value = "未保存の入力";
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response(200, counts({ 1: 1, 10: 0 }))));
    submitPopup();
    await flush();
    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    expect(globalThis.fetch.mock.calls[0][1].method).toBe("POST");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(logForm.querySelector('[name="procedure_1"]').value).toBe("1");
    expect(logForm.querySelector('[name="procedure_10"]').value).toBe("0");
    expect(other.value).toBe("未保存の入力");
    expect(dialog.open).toBe(false);
    expect(logButton.disabled).toBe(false);
    expect(logButton.textContent).toBe("保存する");
  });

  it("shows the log as saved when the counts equal what the log already has", async () => {
    await openPopup();
    checkBox();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response(200, counts({ 1: 0, 10: 2 }))));
    submitPopup();
    await flush();
    expect(logButton.disabled).toBe(true);
    expect(logButton.textContent).toBe("保存済み");
  });

  it("does not save when nothing changed, and closing with the close button keeps the log counts", async () => {
    await openPopup();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    submitPopup();
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();
    checkBox();
    closeWithButton();
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(dialog.open).toBe(false);
    expect(logForm.querySelector('[name="procedure_10"]').value).toBe("2");
  });

  it("shows the conflict again inside the popup with the sent checks, and leaves the log's entered values", async () => {
    await openPopup();
    const recreation = logForm.querySelector('[name="recreation"]');
    recreation.value = "未保存の入力";
    checkBox();
    // サーバーは送られたチェックを checked のまま描き直す。
    const conflictFragment = FRAGMENT.replace('value="9101:1">', 'value="9101:1" checked>');
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response(409, conflictFragment, { "X-Save-Conflict": "1" })));
    submitPopup();
    await flush();
    expect(dialog.open).toBe(true);
    expect(content.querySelector('input[value="9101:1"]').checked).toBe(true);
    expect(content.querySelector("[data-nursing-care-error]")).toBeNull();
    expect(recreation.value).toBe("未保存の入力");
    expect(logForm.querySelector('[name="procedure_10"]').value).toBe("2");
  });

  it("keeps the popup open with a notice after a network failure, and a retry saves", async () => {
    await openPopup();
    checkBox();
    vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new TypeError("network down")));
    submitPopup();
    await flush();
    expect(dialog.open).toBe(true);
    expect(content.querySelectorAll("[data-nursing-care-error]")).toHaveLength(1);
    expect(content.querySelector('input[value="9101:1"]').checked).toBe(true);
    expect(logForm.querySelector('[name="procedure_1"]').value).toBe("0");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response(200, counts({ 1: 1 }))));
    submitPopup();
    await flush();
    expect(dialog.open).toBe(false);
    expect(logForm.querySelector('[name="procedure_1"]').value).toBe("1");
  });

  it("warns after an unknown result when the retry comes back as a conflict", async () => {
    await openPopup();
    checkBox();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response(500, "Internal Server Error")));
    submitPopup();
    await flush();
    const conflictFragment = FRAGMENT.replace('value="9101:1">', 'value="9101:1" checked>');
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response(409, conflictFragment, { "X-Save-Conflict": "1" })));
    submitPopup();
    await flush();
    expect(content.querySelectorAll("[data-nursing-care-error]")).toHaveLength(1);
    expect(content.querySelector('input[value="9101:1"]').checked).toBe(true);
    expect(logForm.querySelector('[name="procedure_10"]').value).toBe("2");
  });

  it("shows fixed text for an open or save rejected with 422, not the server body", async () => {
    await openPopup('{"detail":"曜日とフロアを選んでください。"}', 422);
    expect(content.querySelector("form")).toBeNull();
    expect(content.textContent.trim()).not.toBe("");
    expect(content.textContent).not.toContain("detail");
    dialog.removeAttribute("open");
    content.innerHTML = "";
    await openPopup();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response(422, '{"detail":"処置の割り当てが正しくありません。"}')));
    checkBox();
    submitPopup();
    await flush();
    expect(content.querySelectorAll("[data-nursing-care-error]")).toHaveLength(1);
    expect(content.querySelector('input[value="9101:1"]').checked).toBe(true);
    expect(content.textContent).not.toContain("detail");
    expect(dialog.open).toBe(true);
  });

  it("applies the counts when the popup was closed during the save, and warns with a toast on conflict", async () => {
    await openPopup();
    checkBox();
    let finish;
    vi.stubGlobal("fetch", vi.fn(() => new Promise((resolve) => { finish = resolve; })));
    submitPopup();
    closeWithButton();
    finish(response(200, counts({ 1: 1 })));
    await flush();
    expect(logForm.querySelector('[name="procedure_1"]').value).toBe("1");
    expect(document.querySelector(".toast")).toBeNull();

    await openPopup();
    checkBox();
    vi.stubGlobal("fetch", vi.fn(() => new Promise((resolve) => { finish = resolve; })));
    submitPopup();
    closeWithButton();
    finish(response(409, FRAGMENT, { "X-Save-Conflict": "1" }));
    await flush();
    expect(logForm.querySelector('[name="procedure_1"]').value).toBe("1");
    // 通知が出ること（文言の比較はしない）。Toast は要素を先に作る。
    await vi.waitFor(() => expect(document.querySelector(".toast")).not.toBeNull());
  });
});
