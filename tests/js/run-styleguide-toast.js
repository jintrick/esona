// 標準入力で受け取った /styleguide の HTML に、そのページが読み込むスクリプトを当てて、トーストの見本を操作する。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { URL } from "node:url";
import { JSDOM } from "jsdom";

const dom = new JSDOM(readFileSync(0, "utf8"), { url: "http://localhost/", runScripts: "outside-only" });
const { document, HTMLDialogElement } = dom.window;
// jsdom には showModal が無い
HTMLDialogElement.prototype.showModal = function showModal() { this.open = true; };
for (const script of document.querySelectorAll("script[src]")) {
  const { pathname } = new URL(script.getAttribute("src"), "http://localhost/");
  dom.window.eval(readFileSync(new URL(`../../app${pathname}`, import.meta.url), "utf8"));
}

const press = (demo) => {
  const button = document.querySelector(`[data-toast-demo="${demo}"]`);
  assert.ok(button, `見本のボタン ${demo} がある`);
  button.click();
};
const toasts = () => Array.from(document.querySelectorAll(".toast"));

press("repeat");
press("repeat");
assert.equal(toasts().length, 1, "同じ通知は1つのまま");
const count = toasts()[0].querySelector(".toast__count");
assert.equal(count.hidden, false, "回数が画面に出る");
assert.match(count.textContent, /2/, "押した回数が画面に出る");

press("dialog");
const dialog = document.querySelector('[data-toast-demo="in-dialog"]').closest("dialog");
assert.equal(dialog.open, true, "見本のダイアログが開く");
press("in-dialog");
assert.equal(toasts().length, 2, "ダイアログの中で出した通知が加わる");
assert.ok(toasts().every((toast) => dialog.contains(toast)), "開いているダイアログの中に出る");

dom.window.close();
