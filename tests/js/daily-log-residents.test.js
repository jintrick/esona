import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const row = (index) => `
  <li data-row>
    <div class="form-field__controls"><input name="visit-${index}-room"></div>
    <div class="form-field__controls"><input name="visit-${index}-resident"></div>
    <div class="form-field__controls"><input name="visit-${index}-result"></div>
    <button type="button" data-row-remove>削除</button>
  </li>`;

beforeAll(async () => {
  await import("../../app/static/js/form-rows.js");
  await import("../../app/static/js/dialog-content.js");
});

let answer;
const value = (name) => document.querySelector(`[name="${name}"]`).value;
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

beforeEach(async () => {
  vi.resetModules();
  document.body.innerHTML = `
    <div class="summary-editor"><form><input name="manager_care" value="記入済み">
      <div data-form-rows="visit"><ol>${row(0)}</ol><template data-row-template>${row("__index__")}</template>
        <button type="button" data-row-add>追加</button></div></form></div>
    <template data-resident-button><button type="button" data-pick-resident>利用者を選ぶ</button></template>
    <dialog data-resident-dialog data-picker-url="/daily_log/residents?floor=x">
      <h2 data-dialog-title></h2><div class="dialog__content"></div></dialog>`;
  const dialog = document.querySelector("dialog");
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  answer = { ok: true, json: async () => ({ name: "架空利用者", room: "201" }), text: async () => "" };
  window.fetch = vi.fn(async (url) => (url.includes("?floor=") ? { ok: true, text: async () => "<p>一覧</p>" } : answer));
  window.ResidentChoice = { initialize: vi.fn() };
  window.Toast = { show: vi.fn() };
  window.FormRows.initialize();
  await import("../../app/static/js/daily-log-residents.js");
});

afterEach(() => {
  document.body.innerHTML = "";
});

async function pickInRow(index) {
  document.querySelectorAll("[data-pick-resident]")[index].click();
  await flush();
  document.querySelector(".dialog__content").dispatchEvent(
    new window.CustomEvent("resident-selected", { bubbles: true, detail: 7 }));
  await flush();
}

describe("choosing a resident for a row", () => {
  it("fills only the row that asked, including a row added later", async () => {
    document.querySelector("[data-row-add]").click();
    document.querySelector('[name="visit-1-result"]').value = "結果";
    await pickInRow(1);
    expect([value("visit-1-room"), value("visit-1-resident")]).toEqual(["201", "架空利用者"]);
    expect([value("visit-0-room"), value("visit-0-resident"), value("visit-1-result"), value("manager_care")])
      .toEqual(["", "", "結果", "記入済み"]);
    expect(document.querySelector("dialog").open).toBe(false);
  });

  it("ignores another row while the list is loading, and accepts again after a failed load", async () => {
    document.querySelector("[data-row-add]").click();
    let finish;
    window.fetch.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const buttons = document.querySelectorAll("[data-pick-resident]");
    buttons[0].click();
    buttons[1].click();
    expect(window.fetch).toHaveBeenCalledTimes(1);
    finish({ ok: false, text: async () => "読み込めません。" });
    await flush();
    await pickInRow(1);
    expect([value("visit-0-resident"), value("visit-1-resident")]).toEqual(["", "架空利用者"]);
  });

  it("changes nothing and keeps the list open when the lookup fails", async () => {
    answer = { ok: false, status: 503 };
    await pickInRow(0);
    expect([value("visit-0-room"), value("visit-0-resident")]).toEqual(["", ""]);
    expect(document.querySelector("dialog").open).toBe(true);
    expect(window.Toast.show).toHaveBeenCalled();
  });
});
