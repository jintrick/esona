// 標準入力で受け取った体重推移表の一覧（/weights/）と、各利用者のカード（/weights/{ptid}）の HTML に、
// そのページが読み込むスクリプトを当てて、職員が押すボタン（名前で特定する）を押し、
// 押したときに移動しようとした URL を標準出力へ返す。移動そのものは行わない（呼び出し元の Python が、その URL をアプリで開く）。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import process from "node:process";
import { URL } from "node:url";
import { JSDOM } from "jsdom";

const { list, cards } = JSON.parse(readFileSync(0, "utf8"));
const dom = new JSDOM(list, { url: "http://localhost/weights/", runScripts: "outside-only" });
const win = dom.window;
const { document, HTMLDialogElement } = win;

// jsdom には showModal と close が無い（ポップアップを開くだけの代わり）
HTMLDialogElement.prototype.showModal = function showModal() { this.open = true; };
HTMLDialogElement.prototype.close = function close() { this.open = false; };

// 移動しようとした URL を記録する。jsdom は移動を扱えないため、location と window.open を差し替える。
// 移動の書き方は、代入（location.href）・location.assign・window.open のどれでもよい。
const moves = [];
const location = {
  pathname: "/weights/",
  search: "",
  set href(value) { moves.push(String(value)); },
  get href() { return "http://localhost/weights/"; },
  assign(value) { moves.push(String(value)); },
  replace(value) { moves.push(String(value)); },
};
const open = (value) => { moves.push(String(value)); return null; };

// カードの取得（ポップアップに入れる HTML）は、用意した HTML を返す。
win.fetch = async (url) => {
  const match = /\/weights\/(\d+)$/.exec(new URL(String(url), "http://localhost/").pathname);
  const body = match && cards[match[1]];
  if (body === undefined) return { ok: false, status: 404, text: async () => "見つかりません" };
  return { ok: true, status: 200, text: async () => body };
};

// スクリプトの中の window は、移動だけを記録する location に差し替えた代理にする。それ以外は本物の window へ渡す。
const proxy = new Proxy(win, {
  get(target, prop) {
    if (prop === "location") return location;
    if (prop === "open") return open;
    const value = Reflect.get(target, prop);
    return typeof value === "function" ? value.bind(target) : value;
  },
  set(target, prop, value) { return Reflect.set(target, prop, value); },
});
for (const script of document.querySelectorAll("script[src]")) {
  const { pathname } = new URL(script.getAttribute("src"), "http://localhost/");
  const source = readFileSync(new URL(`../../app${pathname}`, import.meta.url), "utf8");
  const run = win.eval(`(function (window) {\n${source}\n})`);
  run(proxy);
}

async function waitFor(check) {
  for (let i = 0; i < 300; i += 1) {
    if (check()) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  assert.fail("待った状態にならなかった");
}

// 職員が画面で見分ける名前（ボタンの文字）でボタンを特定する。
function buttonNamed(root, name) {
  const found = Array.from(root.querySelectorAll("button")).filter((b) => b.textContent.trim() === name);
  assert.equal(found.length, 1, `「${name}」のボタンが1つある`);
  return found[0];
}

// 一覧で、利用者の氏名が表示されているボタンを押す（氏名のボタン）。
function nameButton(residentName) {
  const found = Array.from(document.querySelectorAll("#weight-list button"))
    .filter((b) => b.textContent.trim() === residentName);
  assert.equal(found.length, 1, `一覧に「${residentName}」の氏名のボタンが1つある`);
  return found[0];
}

const opened = [];
function pressAndRecord(label, button) {
  const before = moves.length;
  button.click();
  assert.equal(moves.length, before + 1, `「${label}」を押すと移動する`);
  opened.push({ label, href: moves[moves.length - 1] });
}

// 一覧の操作
pressAndRecord("全体印刷", buttonNamed(document, "全体印刷"));
pressAndRecord("簡易全体印刷", buttonNamed(document, "簡易全体印刷"));

// カードの「印刷」（記録のある利用者・記録の無い利用者）
const dialog = document.getElementById("weight-dialog");
for (const residentName of ["架空 1", "架空 2"]) {
  nameButton(residentName).click();
  // 開いているポップアップに、その利用者の氏名と「印刷」のボタンが表示されるまで待つ
  await waitFor(() => dialog.textContent.includes(residentName) && [...dialog.querySelectorAll("button")]
    .some((b) => b.textContent.trim() === "印刷"));
  pressAndRecord(`${residentName}のカードの印刷`, buttonNamed(dialog, "印刷"));
  dialog.close();
}

process.stdout.write(JSON.stringify({ opened }));
dom.window.close();
