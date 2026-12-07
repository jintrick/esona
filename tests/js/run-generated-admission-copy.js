import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { URL } from "node:url";
import { JSDOM } from "jsdom";

const { html, stage_htmls = [] } = JSON.parse(readFileSync(0, "utf8"));
const dom = new JSDOM(html, { url: "http://localhost/", runScripts: "outside-only" });
const { document } = dom.window;

for (const path of [
  "../../app/static/css/tokens.css",
  "../../app/static/css/base.css",
  "../../app/static/css/components.css",
  "../../app/static/css/pages/summary-form.css",
]) {
  const style = document.createElement("style");
  style.textContent = readFileSync(new URL(path, import.meta.url), "utf8");
  document.head.append(style);
}

dom.window.IntersectionObserver = class {
  observe(element) {
    this.lastObserved = element;
  }
};
dom.window.eval(readFileSync(new URL("../../app/static/js/form.js", import.meta.url), "utf8"));
document.dispatchEvent(new dom.window.Event("DOMContentLoaded", { bubbles: true }));

const form = document.querySelector("form[data-calendar-form]");
assert.ok(form, "入所連絡票のフォームが生成される");

function controlsFor(name) {
  const field = form.elements.namedItem(name);
  assert.ok(field, `${name} が生成される`);
  return field instanceof dom.window.RadioNodeList ? Array.from(field) : [field];
}

function readValue(name) {
  const controls = controlsFor(name);
  const checked = controls.find((control) => control.type === "radio" && control.checked);
  return checked ? checked.value : controls[0].value;
}

function setValue(name, value, notify = true) {
  const controls = controlsFor(name);
  if (controls.some((control) => control.type === "radio")) {
    const selected = controls.find((control) => control.value === value);
    assert.ok(selected, `${name} に ${value} の選択肢がある`);
    for (const control of controls) control.checked = control === selected;
    if (notify) {
      selected.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
      selected.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
    }
    return;
  }

  const control = controls[0];
  if (control instanceof dom.window.HTMLSelectElement) {
    assert.ok(Array.from(control.options).some((option) => option.value === value), `${name} に ${value} の選択肢がある`);
  }
  control.value = value;
  if (notify) {
    control.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
    control.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
  }
}

function groupFor(name) {
  return controlsFor(name)[0].closest(".field-group");
}

function isVisiblyHidden(element) {
  return dom.window.getComputedStyle(element).display === "none";
}

const pickup = groupFor("pickup_destination");
const dropoff = groupFor("dropoff_destination");
const heavyCare = groupFor("sputum_suction");
assert.equal(form.elements.namedItem("pickup_writer"), null);
assert.equal(form.elements.namedItem("dropoff_writer"), null);
assert.ok(form.elements.namedItem("writer"), "帳票共通の記載者欄を使う");
assert.equal(pickup.hidden, true);
assert.equal(dropoff.hidden, true);
assert.equal(heavyCare.hidden, true);
assert.equal(isVisiblyHidden(pickup), true);
assert.equal(isVisiblyHidden(dropoff), true);
assert.equal(isVisiblyHidden(heavyCare), true);
assert.equal(form.elements.namedItem("discharge_date"), null);
assert.equal(form.elements.namedItem("discharge_time"), null);

for (const destination of ["pickup_destination", "dropoff_destination"]) {
  const field = form.querySelector(`[data-key="${destination}"]`);
  const controls = field.querySelector(".form-field__controls");
  const action = Array.from(controls.querySelectorAll("[data-copy-values]"))
    .find((button) => Object.hasOwn(JSON.parse(button.dataset.copyValues), destination));
  assert.ok(action, `${destination} の取り込み操作がある`);
  assert.equal(action.parentElement, controls, `${destination} の入力と取り込み操作を同じ共通コントロールに置く`);
  assert.equal(JSON.parse(action.dataset.copyValues)[destination], "架空住所1-2");
}

setValue("admission_transport", "公用車");
assert.equal(isVisiblyHidden(pickup), false);
assert.equal(isVisiblyHidden(dropoff), true);
setValue("discharge_transport", "公用車");
assert.equal(isVisiblyHidden(dropoff), false);

const copyButton = Array.from(form.querySelectorAll("[data-copy-fields]")).find((button) =>
  JSON.parse(button.dataset.copyFields).some(([target, source]) =>
    target === "dropoff_destination" && source === "pickup_destination"));
assert.ok(copyButton, "入所連絡票の定義から生成された迎えから送りへ写すボタンがある");
assert.equal(copyButton.hidden, false);

for (const [name, value] of [
  ["pickup_destination", "迎え先の異なる値"],
  ["pickup_wheelchair", "ストレッチャー"],
  ["pickup_companions", "迎え同乗者"],
  ["pickup_notes", "迎え備考の異なる値"],
]) {
  setValue(name, value);
}

const departureTimes = {};
for (const [index, name] of ["pickup_departure_time", "dropoff_departure_time"].entries()) {
  const choices = Array.from(controlsFor(name)[0].options, (option) => option.value).filter(Boolean);
  assert.ok(choices.length > index, `${name} に出発時刻の選択肢がある`);
  departureTimes[name] = choices[index];
}
setValue("pickup_departure_date", "2026-12-20");
setValue("dropoff_departure_date", "2026-12-21");
setValue("pickup_departure_time", departureTimes.pickup_departure_time);
setValue("dropoff_departure_time", departureTimes.dropoff_departure_time);

for (const [name, value] of [
  ["dropoff_destination", "旧送り先"],
  ["dropoff_wheelchair", "なし"],
  ["dropoff_companions", "旧送り同乗者"],
]) {
  setValue(name, value, false);
}
const dropoffNotes = controlsFor("dropoff_notes")[0];
dropoffNotes.value = "旧送り備考";
Object.defineProperty(dropoffNotes, "scrollHeight", { configurable: true, get: () => 120 });

copyButton.click();

for (const [name, expected] of [
  ["dropoff_destination", "迎え先の異なる値"],
  ["dropoff_wheelchair", "ストレッチャー"],
  ["dropoff_companions", "迎え同乗者"],
  ["dropoff_notes", "迎え備考の異なる値"],
]) {
  assert.equal(readValue(name), expected, `${name} に迎えの内容が写る`);
}
assert.equal(readValue("pickup_departure_date"), "2026-12-20");
assert.equal(readValue("pickup_departure_time"), departureTimes.pickup_departure_time);
assert.equal(readValue("dropoff_departure_date"), "2026-12-21");
assert.equal(readValue("dropoff_departure_time"), departureTimes.dropoff_departure_time);
assert.equal(dropoffNotes.style.height, "120px", "車椅子の通知後も備考の input 通知が届き、欄が広がる");

setValue("admission_transport", "家族");
assert.equal(isVisiblyHidden(pickup), true);
assert.equal(isVisiblyHidden(dropoff), false);
setValue("discharge_transport", "家族");
assert.equal(isVisiblyHidden(dropoff), true);

dom.window.close();

for (const { html: stageHtml, copiedValues } of stage_htmls) {
  const stepDom = new JSDOM(stageHtml, { url: "http://localhost/", runScripts: "outside-only" });
  stepDom.window.eval(readFileSync(new URL("../../app/static/js/form.js", import.meta.url), "utf8"));
  stepDom.window.document.dispatchEvent(new stepDom.window.Event("DOMContentLoaded", { bubbles: true }));
  const stepForm = stepDom.window.document.querySelector("form[data-calendar-form]");
  assert.ok(stepForm, "ステップの入力画面が生成される");
  const target = Object.keys(copiedValues)[0];
  const targetGroup = stepForm.elements.namedItem(target)?.closest(".field-group");
  assert.ok(targetGroup, `${target} のグループが生成される`);
  assert.equal(targetGroup.hidden, false, `${target} のグループはステップ初期化後も表示される`);
  if (target === "dropoff_destination") {
    const transportCopy = Array.from(stepForm.querySelectorAll("[data-copy-fields], [data-copy-values]")).find((button) =>
      button.textContent.includes("迎えの内容を送りへ写す"));
    assert.ok(transportCopy, "迎えから送りへ写す操作が生成される");
    assert.equal(transportCopy.hidden, false, "迎えから送りへ写す操作はステップ初期化後も表示される");
  }
  const copyButton = Array.from(stepForm.querySelectorAll("[data-copy-fields], [data-copy-values]")).find((button) => {
    const values = JSON.parse(button.dataset.copyValues || "{}");
    return Object.hasOwn(values, target) && values[target] === copiedValues[target];
  });
  assert.ok(copyButton, `${target} に指定した値を写すボタンが生成される`);
  copyButton.click();
  for (const [name, expected] of Object.entries(copiedValues)) {
    assert.equal(stepForm.elements.namedItem(name)?.value, expected, `${name} に保存済みの値が写る`);
  }
  stepDom.window.close();
}
