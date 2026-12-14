// 全画面の帳票だけの動き（ポップアップでの calendar.js に当たる）。予定の操作の案内と「印刷する」。
(() => {
  document.addEventListener("click", (event) => {
    const guidance = event.target.closest("[data-external-guidance]");
    if (guidance) window.RecordActions.showGuidance(guidance);
  });

  const button = document.querySelector("[data-calendar-print]");
  const form = button?.closest("form");
  if (!form) return;
  let printing = false;
  // 印刷できるのは保存済みの内容だけ。未保存の印（data-calendar-unsaved）は wizard.js が付け外しする。
  const update = () => {
    button.disabled = printing || form.hasAttribute("data-calendar-unsaved") || !button.dataset.calendarPrint;
  };
  new MutationObserver(update).observe(form, { attributes: true, attributeFilter: ["data-calendar-unsaved"] });

  button.addEventListener("click", async () => {
    form.querySelector("[data-print-error]")?.remove();
    printing = true;
    update();
    try {
      await window.RecordActions.print(button.dataset.calendarPrint, {
        host: document.body, isCurrent: () => button.isConnected,
      });
    } catch (error) {
      const message = document.createElement("section");
      message.className = "error-summary no-print";
      message.dataset.printError = "";
      message.setAttribute("role", "alert");
      message.textContent = error.message;
      form.prepend(message);
    } finally {
      printing = false;
      update();
    }
  });
  update();
})();
