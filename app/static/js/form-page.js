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
  const update = () => {
    button.disabled = printing;
  };

  button.addEventListener("click", async () => {
    if (!window.SaveForm.allowOutput(form)) return;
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
