// Apply the named design tokens so the style guide shows the values defined in CSS.
for (const element of document.querySelectorAll("[data-token]")) {
  element.style.background = `var(${element.dataset.token})`;
}
for (const element of document.querySelectorAll("[data-font]")) {
  element.style.fontSize = `var(${element.dataset.font})`;
}
for (const element of document.querySelectorAll("[data-space]")) {
  element.style.width = `var(${element.dataset.space})`;
}

for (const button of document.querySelectorAll("[data-demo]")) {
  button.addEventListener("click", () => {
    const kind = button.dataset.demo;
    if (kind === "clear") {
      FormMessages.clear("sg_live", "demo");
      return;
    }
    FormMessages.set("sg_live", {
      kind,
      id: "demo",
      text: kind === "error" ? "誤りの例です。このままでは保存できません。" : "警告の例です。保存はできます。",
    });
  });
}

const toastDialog = document.querySelector("[data-toast-demo-dialog]");
const toastPopup = toastDialog ? window.DialogContent.attach(toastDialog) : null;

for (const button of document.querySelectorAll("[data-toast-demo]")) {
  button.addEventListener("click", () => {
    const demo = button.dataset.toastDemo;
    if (demo === "dialog") {
      toastPopup.show({ title: "トーストの見本" });
      return;
    }
    if (demo === "action") {
      window.Toast.show({
        kind: "info",
        text: "取り消せる操作の知らせの例です。",
        action: { label: "元に戻す", onSelect: () => window.Toast.show({ kind: "info", text: "元に戻しました。" }) },
      });
      return;
    }
    window.Toast.show({
      kind: "warning",
      text: "警告の例です。閉じるまで消えません。",
      id: { repeat: "sg-toast-repeat", "in-dialog": "sg-toast-dialog" }[demo],
    });
  });
}

const demoDialog = document.getElementById("dialog-demo");
if (demoDialog) {
  const popup = window.DialogContent.attach(demoDialog);
  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-dialog-demo]");
    if (!button) return;
    if (button.dataset.dialogDemo === "local") {
      popup.show({ title: "手元の内容", content: document.getElementById("dialog-demo-body").content.cloneNode(true) });
    } else {
      const url = button.dataset.dialogDemo === "load" ? "/styleguide/dialog-fragment" : "/styleguide/dialog-missing";
      popup.load(url);
    }
  });
}

// 利用者選択のコンポーネント（resident_picker）の見本。行を押すと、選ばれた内部キーを出す。
for (const host of document.querySelectorAll("[data-sg-resident-choice]")) {
  window.ResidentChoice.initialize(host);
  host.addEventListener("resident-selected", (event) => {
    const output = document.querySelector("[data-sg-selected]");
    if (output) output.textContent = `選ばれた人の内部キー（ptid）: ${event.detail}`;
  });
}

// 行を追加・削除できる入力欄（form_rows）の見本。受け取った知らせの名前・回数・項目名を出す。
let rowEventCount = 0;
function setUpRowsDemo(host) {
  window.FormRows.initialize(host);
  const show = (event) => {
    rowEventCount += 1;
    const names = [...new Set(Array.from(event.target.querySelectorAll("ol [name]"), (control) => control.name))];
    const output = document.querySelector("[data-sg-row-events]");
    if (output) output.textContent = `${event.type}（${rowEventCount}回目、${event.target.dataset.formRows}）: ${names.join(", ")}`;
  };
  // 足した行の中の部品は、使う側が、その行に1回だけ初期化する。
  host.addEventListener("row-added", (event) => {
    window.SummaryForm.initialize(event.detail);
    show(event);
  });
  host.addEventListener("row-removed", (event) => {
    show(event);
    // restorable の例だけ、detail に戻す手段がある。
    if (!event.detail) return;
    window.Toast.show({
      kind: "info",
      text: "行を削除しました。",
      action: { label: "元に戻す", onSelect: event.detail.restore },
    });
  });
  host.addEventListener("row-restored", show);
  host.addEventListener("row-moved", show);
}

const rowsDialog = document.getElementById("sg-form-rows-dialog");
if (rowsDialog) {
  // 最初からある分の欄の初期化は、form.js がページを開いたときに行う。
  for (const host of document.querySelectorAll("[data-sg-form-rows]")) setUpRowsDemo(host);
  const popup = window.DialogContent.attach(rowsDialog);
  document.querySelector("[data-sg-form-rows-open]").addEventListener("click", () => {
    popup.show({
      title: "行の入力の見本",
      content: document.getElementById("sg-form-rows-body").content.cloneNode(true),
      initialize: (root) => {
        window.SummaryForm.initialize(root);
        for (const host of root.querySelectorAll("[data-sg-form-rows]")) setUpRowsDemo(host);
      },
    });
  });
}
