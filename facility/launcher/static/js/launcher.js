const token = location.hash.slice(1);
const headers = { "X-Token": token };
const dialog = document.getElementById("confirm");
const message = document.getElementById("message");
const stopped = "メニューが終わっています。このページを閉じて、esona.bat をもう一度押してください。";
let chosen = null;

async function refresh() {
  try {
    const response = await fetch("/status", { headers, cache: "no-store" });
    if (!response.ok) throw new Error(String(response.status));
    const values = await response.json();
    for (const element of document.querySelectorAll("[data-status]")) {
      element.textContent = values[element.dataset.status];
    }
  } catch {
    message.textContent = stopped;
  }
}

for (const button of document.querySelectorAll("[data-batch]")) {
  button.addEventListener("click", () => {
    chosen = button;
    message.textContent = "";
    dialog.querySelector("h2").textContent = button.textContent;
    const template = button.parentElement.querySelector("template");
    dialog.querySelector("div").replaceChildren(template.content.cloneNode(true));
    dialog.returnValue = "";
    dialog.showModal();
  });
}

dialog.addEventListener("close", async () => {
  if (dialog.returnValue !== "run") return;
  try {
    const response = await fetch(`/run/${chosen.dataset.batch}`, { method: "POST", headers });
    if (!response.ok) throw new Error(String(response.status));
    message.textContent = `「${chosen.textContent}」のターミナルを開きました。続きは、ターミナルで進みます。`;
  } catch {
    message.textContent = stopped;
  }
});

window.addEventListener("focus", refresh);
refresh();
