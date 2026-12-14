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
if (toastDialog) window.FormWizard.guardDialog(toastDialog);

for (const button of document.querySelectorAll("[data-toast-demo]")) {
  button.addEventListener("click", () => {
    const demo = button.dataset.toastDemo;
    if (demo === "dialog") {
      toastDialog.showModal();
      return;
    }
    window.Toast.show({
      kind: "warning",
      text: "警告の例です。閉じるまで消えません。",
      id: { repeat: "sg-toast-repeat", "in-dialog": "sg-toast-dialog" }[demo],
    });
  });
}
