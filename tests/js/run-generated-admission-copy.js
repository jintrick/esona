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
const action = Array.from(form.querySelectorAll("[data-copy-values]"))
  .find((button) => {
    const values = JSON.parse(button.dataset.copyValues);
    return Object.entries(copiedValues).every(([name, expected]) => values[name] === expected);
  });
assert.ok(action, "迎えの回答を送りへまとめて複写する操作が生成される");

function controlsFor(name) {
  return Array.from(form.elements).filter((element) => element.name === name && element.type !== "hidden");
}

function valueFor(name) {
  const controls = controlsFor(name);
  const selected = controls.find((element) =>
    (element.type === "radio" || element.type === "checkbox") && element.checked);
  return selected ? selected.value : controls[0]?.value ?? "";
}

for (const [name, expected] of Object.entries(copiedValues)) {
  const controls = controlsFor(name);
  assert.ok(controls.length > 0, `${name} の入力欄がある`);
  const group = controls[0].closest(".field-group");
  assert.equal(group.hidden, false, `${name} が入力対象ページに表示される`);
  assert.notEqual(valueFor(name), expected, `${name} は複写前には迎えの値と異なる`);
}
// 入力済みの別の値があるときは確認し、やめると残る。進めると写る。
const [name] = Object.keys(copiedValues);
controlsFor(name)[0].value = "入力済みの別の値";
let answer = false;
let asked = 0;
dom.window.confirm = () => { asked += 1; return answer; };
action.click();
assert.equal(asked, 1, "確認が出る");
assert.equal(valueFor(name), "入力済みの別の値", "やめると値が残る");
answer = true;
action.click();
for (const [name, expected] of Object.entries(copiedValues)) {
  assert.equal(valueFor(name), expected, `${name} に迎えの回答が一度の操作で写る`);
}

dom.window.close();
