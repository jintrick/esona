import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { URL } from "node:url";
import { JSDOM } from "jsdom";

const { html, copiedValues } = JSON.parse(readFileSync(0, "utf8"));
const dom = new JSDOM(html, { url: "http://localhost/", runScripts: "outside-only" });
dom.window.eval(readFileSync(new URL("../../app/static/js/form.js", import.meta.url), "utf8"));
dom.window.document.dispatchEvent(new dom.window.Event("DOMContentLoaded", { bubbles: true }));

const form = dom.window.document.querySelector("form[data-calendar-form]");
assert.ok(form, "ウィザードの入力ページが生成される");
for (const [name, expected] of Object.entries(copiedValues)) {
  const target = Array.from(form.elements).find((element) => element.name === name);
  assert.ok(target, `${name} の入力欄がある`);
  const group = target.closest(".field-group");
  assert.equal(group.hidden, false, `${name} が入力対象ページに表示される`);
  const action = Array.from(form.querySelectorAll("[data-copy-values]"))
    .find((button) => JSON.parse(button.dataset.copyValues)[name] === expected);
  assert.ok(action, `${name} へページ外の保存済み回答を写す操作が生成される`);
  action.click();
  assert.equal(target.value, expected, `${name} に保存済みの迎えの回答が写る`);
}

dom.window.close();
