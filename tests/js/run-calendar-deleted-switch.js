import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { URL } from "node:url";
import { JSDOM } from "jsdom";

const dom = new JSDOM(readFileSync(0, "utf8"), { url: "http://localhost/", runScripts: "outside-only" });
const { document } = dom.window;
const page = document.querySelector("[data-calendar]");
assert.ok(page, "描画したカレンダーがある");
const toggle = page.querySelector("[data-calendar-show-deleted]");
assert.ok(toggle, "削除済み予定のスイッチがある");
assert.equal(toggle.checked, false, "最初は削除済み予定を表示しない");

const deletedEntry = document.createElement("li");
deletedEntry.dataset.calendarDeleted = "";
deletedEntry.hidden = true;
page.querySelector("#calendar-grid").append(deletedEntry);

const script = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
dom.window.eval(script("../../app/static/js/dialog-content.js"));
dom.window.eval(script("../../app/static/js/record-actions.js"));
dom.window.fetch = async () => ({
  ok: true,
  status: 200,
  text: async () => '<div class="calendar" data-month-value="2027-01" data-prev-month="2026-12" data-next-month="2027-02"><li data-calendar-deleted hidden></li></div>',
});
dom.window.eval(script("../../app/static/js/calendar.js"));
toggle.checked = true;
toggle.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
assert.equal(deletedEntry.hidden, false, "オンにすると削除済み予定が表示される");

const monthButton = page.querySelector('[data-calendar-month][aria-label="翌月を表示"]');
assert.ok(monthButton, "翌月の操作がある");
monthButton.click();
await new Promise((resolve) => setTimeout(resolve, 0));
const nextDeletedEntry = page.querySelector("[data-calendar-deleted]");
assert.ok(nextDeletedEntry, "月の再取得後も削除済み予定がある");
assert.equal(nextDeletedEntry.hidden, false, "オンの状態が月移動後も保たれる");

toggle.checked = false;
toggle.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
assert.equal(nextDeletedEntry.hidden, true, "オフに戻すと削除済み予定が隠れる");
dom.window.close();
