// 標準入力で受け取った /styleguide/form-rows の HTML に、そのページが読み込むスクリプトを当てて、行を追加・削除する。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { URL } from "node:url";
import { JSDOM } from "jsdom";

const dom = new JSDOM(readFileSync(0, "utf8"), { url: "http://localhost/", runScripts: "outside-only" });
const { document, HTMLDialogElement } = dom.window;
// jsdom には showModal が無い
HTMLDialogElement.prototype.showModal = function showModal() { this.open = true; };
// defer のスクリプトは、文書を読み終えてから動く
await new Promise((resolve) => dom.window.addEventListener("load", resolve));
for (const script of document.querySelectorAll("script[src]")) {
  const { pathname } = new URL(script.getAttribute("src"), "http://localhost/");
  dom.window.eval(readFileSync(new URL(`../../app${pathname}`, import.meta.url), "utf8"));
}

function assertLabelsAndIds(root, where) {
  const rows = [...root.querySelectorAll("[data-row]")];
  rows.forEach((row, index) => {
    for (const label of row.querySelectorAll("label[for]")) {
      assert.ok(row.contains(label.control), `${where}: ${index}行目の label が同じ行の欄を指す`);
    }
    for (const control of row.querySelectorAll("[name]")) {
      assert.ok(control.name.includes(`-${index}-`), `${where}: ${index}行目の項目名 ${control.name}`);
    }
  });
  const ids = [...document.querySelectorAll("[id]")].map((element) => element.id);
  assert.equal(new Set(ids).size, ids.length, `${where}: id が重ならない`);
}

function operate(root, where) {
  const count = () => root.querySelectorAll("[data-row]").length;
  const before = count();
  root.querySelector("[data-row-add]").click();
  root.querySelector("[data-row-add]").click();
  assert.equal(count(), before + 2, `${where}: 追加`);
  assert.ok(root.querySelector("[data-row]:last-child").contains(document.activeElement), `${where}: 足した行にフォーカス`);
  root.querySelectorAll("[data-row-remove]")[1].click();
  assert.equal(count(), before + 1, `${where}: 削除`);
  assertLabelsAndIds(root, where);
}

for (const name of ["loans", "works"]) operate(document.querySelector(`[data-form-rows="${name}"]`), name);

document.querySelector("[data-sg-form-rows-open]").click();
const popup = document.querySelector('dialog [data-form-rows="popup_works"]');
assert.ok(popup, "ポップアップに見本が入る");
operate(popup, "popup_works");

// 足した行の文字数の表示が動く
const added = popup.querySelector("[data-row]:last-child");
const textarea = added.querySelector("textarea");
textarea.value = "あい";
textarea.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
assert.match(added.querySelector(".character-count").textContent, /^2 /);

dom.window.close();
