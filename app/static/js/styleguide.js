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
