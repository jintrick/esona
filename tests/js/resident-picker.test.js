import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

function pickerHtml(continued = false) {
  const next = continued ? " data-picker-continue" : "";
  return `<div data-picker>
    <div><input data-picker-query><button type="button" data-incremental-clear hidden>消す</button></div>
    <div role="radiogroup">
      <input type="radio" name="ward" value="A" checked>
      <input type="radio" name="ward" value="B">
    </div>
    <span data-picker-count></span><p data-picker-note hidden></p>
    <table><tbody>
      <tr data-id="101" data-kana="ﾀﾛｳ" data-ward="A" data-in="1"><td>A</td><td><a href="/people/1"${next}>太郎</a></td></tr>
      <tr data-id="202" data-kana="ﾊﾅｺ" data-ward="B" data-in="1"><td>B</td><td><a href="/people/2"${next}>花子</a></td></tr>
      <tr data-id="303" data-kana="ｼﾞﾛｳ" data-ward="" data-in="0"><td>退所</td><td><a href="/people/3"${next}>次郎</a></td></tr>
    </tbody></table>
  </div>`;
}

function page() {
  document.body.innerHTML = `<main data-dialog-host>
    <button data-picker-open="/pick">選ぶ</button>
    <button data-picker-open="/other">別の選択</button>
    <template data-shared-dialog-template><dialog data-shared-dialog>
      <form method="dialog"><h2 data-dialog-title></h2><div data-dialog-info></div><div data-dialog-actions></div><button type="submit">閉じる</button></form>
      <div data-dialog-content></div>
    </dialog></template>
  </main>`;
  window.HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  window.HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
    this.dispatchEvent(new Event("close"));
  };
}

const response = (body) => ({ ok: true, status: 200, text: async () => body });
const deferred = () => {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
};

beforeAll(async () => {
  await import("../../app/static/js/kana.js");
  await import("../../app/static/js/incremental.js");
  await import("../../app/static/js/save-form.js");
  await import("../../app/static/js/wizard.js");
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/resident-picker.js");
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("resident picker", () => {
  it("opens a picker and filters all residents while searching", async () => {
    page();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(pickerHtml())));
    document.querySelector("[data-picker-open]").click();
    const dialog = document.querySelector("dialog[open]");
    await vi.waitFor(() => expect(dialog.querySelector("tbody tr")).not.toBeNull());
    const rows = [...dialog.querySelectorAll("tbody tr")];
    expect(rows.map((row) => row.hidden)).toEqual([false, true, true]);
    const search = dialog.querySelector("[data-picker-query]");
    expect(document.activeElement).toBe(search);
    search.value = "303";
    search.dispatchEvent(new Event("input", { bubbles: true }));
    expect(rows.map((row) => row.hidden)).toEqual([true, true, false]);
    search.value = "";
    search.dispatchEvent(new Event("input", { bubbles: true }));
    expect(rows.map((row) => row.hidden)).toEqual([false, true, true]);
  });

  it("uses the same link when a row or the resident name is clicked", () => {
    document.body.innerHTML = pickerHtml();
    window.ResidentPicker.initialize(document);
    const row = document.querySelector("tbody tr");
    const activated = [];
    row.addEventListener("click", (event) => {
      if (event.target.closest("a")) {
        event.preventDefault();
        activated.push(event.target.closest("a").getAttribute("href"));
      }
    });
    row.cells[0].click();
    row.querySelector("a").click();
    expect(activated).toEqual(["/people/1", "/people/1"]);
  });

  it("continues in the same dialog from either the row or the name", async () => {
    page();
    const fetch = vi.fn()
      .mockResolvedValueOnce(response(pickerHtml(true)))
      .mockResolvedValueOnce(response('<form><input name="person" value="1"></form>'))
      .mockResolvedValueOnce(response(pickerHtml(true)))
      .mockResolvedValueOnce(response('<form><input name="person" value="1"></form>'));
    vi.stubGlobal("fetch", fetch);
    const opener = document.querySelector("[data-picker-open]");
    opener.click();
    const dialog = document.querySelector("dialog[open]");
    await vi.waitFor(() => expect(dialog.querySelector("tbody tr")).not.toBeNull());
    dialog.querySelector("tbody tr td").click();
    await vi.waitFor(() => expect(dialog.querySelector('[name="person"]')?.value).toBe("1"));
    opener.click();
    await vi.waitFor(() => expect(dialog.querySelector("tbody tr")).not.toBeNull());
    dialog.querySelector("tbody tr a").click();
    await vi.waitFor(() => expect(dialog.querySelector('[name="person"]')?.value).toBe("1"));
    expect(fetch.mock.calls.map(([url]) => new window.URL(url).pathname)).toEqual(["/pick", "/people/1", "/pick", "/people/1"]);
    expect(dialog.open).toBe(true);
  });

  it("keeps a load error in the dialog and restores focus after closing", async () => {
    page();
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("取得できません")));
    const opener = document.querySelector("[data-picker-open]");
    opener.focus();
    opener.click();
    const dialog = document.querySelector("dialog[open]");
    await vi.waitFor(() => expect(dialog.textContent).toContain("取得できません"));
    dialog.querySelector('form[method="dialog"]').requestSubmit();
    expect(dialog.open).toBe(false);
    expect(document.activeElement).toBe(opener);
  });

  it("does not replace a newer picker when an earlier load fails", async () => {
    page();
    let fail;
    const earlier = new Promise((resolve, reject) => { fail = reject; });
    vi.stubGlobal("fetch", vi.fn().mockReturnValueOnce(earlier).mockResolvedValueOnce(response(pickerHtml())));
    document.querySelector("[data-picker-open]").click();
    document.querySelector('[data-picker-open="/other"]').click();
    const dialog = document.querySelector("dialog[open]");
    await vi.waitFor(() => expect(dialog.querySelector("tbody tr")).not.toBeNull());
    const input = dialog.querySelector("[data-picker-query]");
    fail(new Error("以前の読み込みエラー"));
    await Promise.resolve();
    await Promise.resolve();
    expect(dialog.querySelector("tbody tr")).not.toBeNull();
    expect(document.activeElement).toBe(input);
    expect(dialog.textContent).not.toContain("以前の読み込みエラー");
  });

  it("ignores a response after closing and after a newer operation", async () => {
    page();
    const first = deferred();
    const second = deferred();
    const fetch = vi.fn()
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)
      .mockResolvedValueOnce(response(pickerHtml()));
    vi.stubGlobal("fetch", fetch);
    document.querySelector("[data-picker-open]").click();
    const dialog = document.querySelector("dialog[open]");
    dialog.querySelector('form[method="dialog"]').requestSubmit();
    first.resolve(response("<p>古い結果</p>"));
    await Promise.resolve();
    expect(dialog.open).toBe(false);
    document.querySelector("[data-picker-open]").click();
    document.querySelector('[data-picker-open="/other"]').click();
    await vi.waitFor(() => expect(dialog.querySelector("tbody tr")).not.toBeNull());
    let markRead;
    const read = new Promise((resolve) => { markRead = resolve; });
    second.resolve({ ok: true, status: 200, text: async () => {
      markRead();
      return "<p>古い結果</p>";
    } });
    await read;
    await Promise.resolve();
    await Promise.resolve();
    expect(dialog.querySelector("tbody tr")).not.toBeNull();
    expect(dialog.textContent).not.toContain("古い結果");
  });
});
