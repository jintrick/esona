import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const LIST_URL = "http://localhost/weights/";

function listPage() {
  document.body.innerHTML = `
    <div class="picker" data-picker>
      <div class="toolbar">
        <span class="incremental"><input type="text" data-picker-query><button type="button" data-incremental-clear hidden>×</button></span>
        <span role="radiogroup">
          <label><input type="radio" name="ward" value="" checked></label>
          <label><input type="radio" name="ward" value="A"></label>
          <label><input type="radio" name="ward" value="B"></label>
          <label><input type="radio" name="ward" value="C"></label>
        </span>
        <button type="button" data-weight-print-list="all">全体印刷</button>
        <button type="button" data-weight-print-list="summary">簡易全体印刷</button>
      </div>
      <p data-picker-note hidden></p>
      <table class="data-table" id="weight-list"><tbody>
        <tr data-id="1001" data-kana="ｶｸｳ 1" data-ward="A" data-in="1" data-ptid="1"><td data-field="id">1001</td></tr>
        <tr data-id="1002" data-kana="ｶｸｳ 2" data-ward="B" data-in="1" data-ptid="2"><td data-field="id">1002</td></tr>
        <tr data-id="1003" data-kana="ｶｸｳ 3" data-ward="A" data-in="1" data-ptid="3"><td data-field="id">1003</td></tr>
        <tr data-id="1009" data-kana="ﾀｲｼｮ" data-ward="A" data-in="0" data-ptid="9" hidden><td data-field="id">1009</td></tr>
      </tbody></table>
    </div>`;
}

function buttons() {
  return {
    all: document.querySelector('[data-weight-print-list="all"]'),
    summary: document.querySelector('[data-weight-print-list="summary"]'),
  };
}

function choose(value) {
  const radio = document.querySelector(`input[name="ward"][value="${value}"]`);
  radio.checked = true;
  radio.dispatchEvent(new Event("change", { bubbles: true }));
}

function type(value) {
  const input = document.querySelector("[data-picker-query]");
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

async function loadScripts() {
  vi.resetModules();
  await import("../../app/static/js/kana.js");
  await import("../../app/static/js/incremental.js");
  await import("../../app/static/js/resident-list.js");
  await import("../../app/static/js/weight-print.js");
}

beforeEach(() => {
  // 押すと移るページを、テストでは記録だけにする
  Object.defineProperty(window, "location", { configurable: true, writable: true, value: { href: LIST_URL } });
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.resetModules();
});

describe("weight list print buttons", () => {
  it("prints the shown in-residence residents in the table's order", async () => {
    listPage();
    await loadScripts();
    const body = document.querySelector("#weight-list tbody");
    body.appendChild(body.rows[0]);    // 並べ替えで、1001 を最後へ回した状態

    buttons().all.click();

    expect(window.location.href).toBe("/weights/print?kind=all&ptids=2,3,1");
  });

  it("prints only the chosen floor and never the residents who left", async () => {
    listPage();
    await loadScripts();

    choose("B");
    buttons().summary.click();
    expect(window.location.href).toBe("/weights/print?kind=summary&ptids=2");

    choose("A");
    buttons().summary.click();
    expect(window.location.href).toBe("/weights/print?kind=summary&ptids=1,3", "退所した利用者（9）は含まない");
  });

  it("cannot be pressed while the search box has text, and works again when it is cleared", async () => {
    listPage();
    await loadScripts();

    type("1");
    expect(buttons().all.disabled).toBe(true);
    expect(buttons().summary.disabled).toBe(true);

    document.querySelector("[data-picker-query]").dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(buttons().all.disabled).toBe(false);
    expect(buttons().summary.disabled).toBe(false);
  });

  it("stays disabled while the search box holds only a space or a half-typed romaji letter", async () => {
    listPage();
    await loadScripts();

    type(" ");
    expect(buttons().all.disabled).toBe(true);
    type("k");
    expect(buttons().summary.disabled).toBe(true);
  });

  it("is disabled when no resident is shown", async () => {
    listPage();
    await loadScripts();

    choose("C");
    expect(buttons().all.disabled).toBe(true);
    expect(buttons().summary.disabled).toBe(true);
  });
});
