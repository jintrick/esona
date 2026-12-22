// 標準入力で受け取った、カレンダーのページ・ポップアップの断片・全画面の帳票の HTML に、各ページが読み込む
// スクリプトを当てて、見出しの帯の並び、予定の操作のトースト、全画面の印刷を確かめる。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { setTimeout } from "node:timers";
import { URL } from "node:url";
import { JSDOM } from "jsdom";

const { calendarHtml, fragmentHtml, fullHtml, changedHtml, messages, printUrl } = JSON.parse(readFileSync(0, "utf8"));
// トーストは少し遅れて読み上げ欄に文言を入れる
const wait = () => new Promise((resolve) => setTimeout(resolve, 200));

function load(html) {
  const dom = new JSDOM(html, { url: "http://localhost/", runScripts: "outside-only" });
  const { window } = dom;
  // jsdom には showModal が無い
  window.HTMLDialogElement.prototype.showModal = function showModal() { this.open = true; };
  for (const script of window.document.querySelectorAll("script[src]")) {
    const { pathname } = new URL(script.getAttribute("src"), "http://localhost/");
    window.eval(readFileSync(new URL(`../../app${pathname}`, import.meta.url), "utf8"));
  }
  return dom;
}

// 見直しで未保存の変更があるとき、印刷を止めて理由を知らせる。
{
  const dom = load(changedHtml);
  const { document } = dom.window;
  await wait();
  document.querySelector("[data-calendar-print]").click();
  await wait();
  assert.equal(document.querySelector("iframe[data-print-iframe]"), null);
  assert.ok(document.querySelector(".toast__text")?.textContent);
  dom.window.close();
}

async function checkGuidanceToast(document, buttons, host) {
  assert.equal(buttons.length, messages.length, "帯に予定の操作のボタンがある");
  const only = () => {
    const toasts = document.querySelectorAll(".toast");
    assert.equal(toasts.length, 1, "トーストは1つ");
    if (host) assert.ok(host.contains(toasts[0]), "開いているダイアログの中に出る");
    return toasts[0];
  };
  const press = async (index) => {
    buttons[index].click();
    await wait();
    assert.equal(only().querySelector(".toast__text").textContent, messages[index]);
  };
  await press(0);
  await press(0);
  const count = only().querySelector(".toast__count");
  assert.equal(count.hidden, false, "もう一度押したことが画面に出る");
  assert.match(count.textContent, /2/, "押した回数が画面に出る");
  await press(1);
  await press(0);
}

// ポップアップ: カレンダーの予定を開く操作から、断片を読み込んで開く
{
  const dom = load(calendarHtml);
  const { document } = dom.window;
  let requests = 0;
  dom.window.fetch = async () => {
    requests += 1;
    return { ok: true, status: 200, headers: { get: () => null }, text: async () => fragmentHtml };
  };
  const link = document.createElement("a");
  link.href = "/calendar-record";
  link.dataset.calendarEdit = "";
  document.getElementById("calendar-grid").append(link);
  link.click();
  await wait();

  const dialog = document.getElementById("calendar-dialog");
  const printForm = dialog.dataset.printForm;
  assert.ok(printForm, "ダイアログに帳票の data-print-form が引き継がれる");
  assert.ok(
    dialog.querySelectorAll(`[data-print-form="${printForm}"] [data-dialog-info] [data-print-id]`).length > 0,
    "見出し行へ移った項目も帳票スコープ付きで選べる",
  );
  const bar = dialog.querySelector(".dialog__bar");
  const [title, info, actions, close] = bar.children;
  assert.ok(title.matches("[data-dialog-title]") && title.textContent.trim() !== "", "帯の先頭は見出し");
  assert.ok(info.matches("[data-dialog-info]") && info.querySelector("[data-dialog-header]"), "次に利用者の欄");
  assert.ok(actions.matches("[data-dialog-actions]"), "次に帳票の操作");
  assert.equal(actions.querySelectorAll("[data-dialog-action]").length, messages.length);
  assert.ok(close.matches('button[aria-label="閉じる"]'), "最後が閉じる");
  const content = document.getElementById("calendar-dialog-content");
  assert.equal(content.querySelector("[data-form-header], [data-dialog-header], [data-dialog-action]"), null,
    "帯へ移したものは本文に残らない");

  await checkGuidanceToast(document, actions.querySelectorAll("[data-dialog-action]"), dialog);
  assert.equal(requests, 1, "案内のボタンは何も送らない");
  dom.window.close();
}

// 全画面
{
  const dom = load(fullHtml);
  const { document } = dom.window;
  let submits = 0;
  document.addEventListener("submit", () => { submits += 1; });

  await checkGuidanceToast(document, document.querySelectorAll("[data-form-header] [data-dialog-action]"), null);
  assert.equal(submits, 0, "案内のボタンはフォームを送らない");

  const print = document.querySelector("[data-calendar-print]");
  assert.equal(print.disabled, false, "保存済みの内容は印刷できる");
  print.click();
  assert.equal(document.querySelector("iframe[data-print-iframe]")?.getAttribute("src"), printUrl);
  assert.equal(print.disabled, true, "印刷の準備中は押せない");
  dom.window.close();
}
