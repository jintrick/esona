// 標準入力で受け取った /daily_log/ の HTML に、そのページが読み込むスクリプトを当てて、
// フロアを選び「新規作成」を押し、「次へ」で問い合わせを送るまでを操作する。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { URL } from "node:url";
import { JSDOM } from "jsdom";

const { page, floor, today } = JSON.parse(readFileSync(0, "utf8"));
const dom = new JSDOM(page, { url: "http://localhost/", runScripts: "outside-only" });
const { document, HTMLDialogElement } = dom.window;
// jsdom には showModal が無い
HTMLDialogElement.prototype.showModal = function showModal() { this.open = true; };
const requests = [];
// 日誌がある、と答える。移動（location.assign）は jsdom で扱えないため、案内が出る経路で確かめる。
dom.window.fetch = async (url) => {
  requests.push(String(url));
  return { ok: true, status: 200, json: async () => ({ exists: true, url: "/daily_log/7" }) };
};
for (const script of document.querySelectorAll("script[src]")) {
  const { pathname } = new URL(script.getAttribute("src"), "http://localhost/");
  dom.window.eval(readFileSync(new URL(`../../app${pathname}`, import.meta.url), "utf8"));
}

async function waitFor(check) {
  for (let i = 0; i < 200; i += 1) {
    if (check()) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  assert.fail("待った状態にならなかった");
}

const opener = document.querySelector("[data-daily-log-create]");
assert.ok(opener, "一覧に「新規作成」がある");
const radio = document.querySelector(`input[name="floor"][value="${floor}"]`);
assert.ok(radio, "切り替えに選ぶフロアがある");
radio.click();
opener.click();

const dialog = document.querySelector("[data-daily-log-dialog]");
assert.equal(dialog.open, true, "ポップアップが開く");
assert.equal(document.querySelector("[data-daily-log-floor]").textContent, floor, "選んだフロアが出る");
const date = document.querySelector('[data-daily-log-open] input[name="date"]');
assert.equal(date.value, today, "サーバーが入れた今日の日付が入る");

document.querySelector("[data-daily-log-open]").requestSubmit();
const exists = document.querySelector("[data-daily-log-exists]");
await waitFor(() => exists.hidden === false);
assert.equal(requests.length, 1, "問い合わせは1回");
const query = new URL(requests[0], "http://localhost/").searchParams;
assert.equal(query.get("floor"), floor, "問い合わせに選んだフロアが渡る");
assert.equal(query.get("date"), today, "問い合わせに選んだ日付が渡る");
assert.equal(document.querySelector("[data-daily-log-edit]").getAttribute("href"), "/daily_log/7");

dom.window.close();
