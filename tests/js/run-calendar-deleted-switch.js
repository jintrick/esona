import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { URL } from "node:url";
import { JSDOM } from "jsdom";

const { page, month } = JSON.parse(readFileSync(0, "utf8"));
const dom = new JSDOM(page, { url: "http://localhost/", runScripts: "outside-only" });
const { document } = dom.window;
const calendar = document.querySelector("[data-calendar]");
assert.ok(calendar, "描画したカレンダーがある");
const toggle = calendar.querySelector("[data-calendar-show-deleted]");
assert.ok(toggle, "削除済み予定のスイッチがある");
assert.equal(toggle.checked, false, "最初は削除済み予定を表示しない");

const deletedEntry = calendar.querySelector("[data-calendar-deleted]");
assert.ok(deletedEntry, "実際のサーバー描画に削除済み予定がある");
const resident = deletedEntry.querySelector(".calendar-entry__label").textContent;
assert.match(resident, /削除予定の試験利用者/, "予定本文にテスト入力の利用者が描画されている");
assert.equal(deletedEntry.hidden, true, "初期状態では描画された削除済み予定が隠れる");

const script = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
dom.window.eval(script("../../app/static/js/dialog-content.js"));
dom.window.eval(script("../../app/static/js/record-actions.js"));
dom.window.fetch = async () => ({ ok: true, status: 200, text: async () => month });
dom.window.eval(script("../../app/static/js/calendar.js"));

toggle.checked = true;
toggle.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
assert.equal(deletedEntry.hidden, false, "オンにすると実際の削除済み予定が表示される");

const monthButton = calendar.querySelector('[data-calendar-month][aria-label="翌月を表示"]');
assert.ok(monthButton, "翌月の操作がある");
monthButton.click();
await new Promise((resolve) => setTimeout(resolve, 0));
const nextDeletedEntry = calendar.querySelector("[data-calendar-deleted]");
assert.ok(nextDeletedEntry, "実際の月断片に削除済み予定がある");
assert.match(nextDeletedEntry.textContent, /削除予定の試験利用者/);
assert.equal(nextDeletedEntry.hidden, false, "オン状態が実際の月断片にも反映される");

toggle.checked = false;
toggle.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
assert.equal(nextDeletedEntry.hidden, true, "オフに戻すと実際の削除済み予定が隠れる");
dom.window.close();
