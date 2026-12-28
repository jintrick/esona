// デイケア休み連絡の「処理済み」の切り替え。切り替えたら、その行の form を送る。
// 処理済みにする（check）と未処理に戻す（uncheck）は、form の data-check-url・data-uncheck-url で決まる。
// 送っている間は同じ切り替えを押せないようにし、「戻る」で表示したときは、画面の状態を元へ戻す。
(() => {
  function forms() {
    return document.querySelectorAll("form[data-daycare-check]");
  }

  document.addEventListener("change", (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement) || input.type !== "checkbox") return;
    const form = input.closest("form[data-daycare-check]");
    if (!form) return;
    form.action = input.checked ? form.dataset.checkUrl : form.dataset.uncheckUrl;
    input.disabled = true;
    form.requestSubmit();
  });

  window.addEventListener("pageshow", () => {
    for (const form of forms()) {
      form.reset();
      for (const input of form.querySelectorAll("input[type=checkbox]")) input.disabled = false;
    }
  });
})();
