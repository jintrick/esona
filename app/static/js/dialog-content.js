// HTML 断片を <dialog> に読み込んで開く処理（window.DialogContent）。全ページ共通で、base.html が読み込む。
// カレンダーのポップアップ（calendar.js）と、ダッシュボードの利用者を選ぶポップアップ（dashboard.js）が使う。
// 閉じる操作は FormWizard.guardDialog（wizard.js）を通す（docs/ui-guidelines.md 6.4）。
// 見た目は components.css の .dialog・.dialog__bar・.dialog__content。
(() => {
  function isSaveConflict(response) {
    return response.status === 409 && response.headers?.get("X-Save-Conflict") === "1";
  }

  // フォームを再表示する応答は、呼び出し側が本文を表示する。
  async function fetchHtml(url, options = {}) {
    const response = await fetch(url, { credentials: "same-origin", ...options });
    const body = await response.text();
    if (!response.ok && response.status !== 422 && !isSaveConflict(response)) {
      throw new Error(body || "画面を読み込めませんでした。");
    }
    return { response, body };
  }

  // 見出し（「受診予定 修正」「利用者を選ぶ」など）は、「閉じる」と同じ行に出す。
  function moveHeading(dialog, content) {
    const printForm = content.querySelector("[data-print-form]")?.dataset.printForm;
    if (printForm) dialog.dataset.printForm = printForm;
    else delete dialog.dataset.printForm;
    const title = dialog.querySelector("[data-dialog-title]");
    if (!title) return;
    const heading = content.querySelector(".page-title, .dialog__title");
    title.replaceChildren(...(heading ? heading.childNodes : []));
    heading?.remove();
    // 利用者の情報など、見出しの行に出す項目（data-dialog-header）と、帳票の操作ボタン（data-dialog-action）も同じ行へ移す。
    dialog.querySelector("[data-dialog-info]")?.replaceChildren(...content.querySelectorAll("[data-dialog-header]"));
    dialog.querySelector("[data-dialog-actions]")?.replaceChildren(...content.querySelectorAll("[data-dialog-action]"));
    // 移して空になった帯の入れ物は、本文に残さない。
    for (const bar of content.querySelectorAll("[data-form-header]")) {
      if (bar.children.length === 0) bar.remove();
    }
  }

  // 断片を入れて開く。initialize は呼び出し側の固有の初期化（カレンダーのフォームなど）。
  function show(dialog, content, html, { initialize, focus = true } = {}) {
    content.innerHTML = html;
    moveHeading(dialog, content);
    if (!dialog.open) dialog.showModal();
    // 閉じているあいだは位置を戻せないので、開いた後に、上から表示する。
    content.scrollTop = 0;
    window.DataTable?.initialize(content);
    window.Switcher?.initialize(content);
    window.ResidentPicker?.initialize(content);
    initialize?.(content);
    window.FormWizard?.initialize(content);
    window.FormWizard?.guardDialog(dialog);
    if (focus) content.querySelector("input, button, a")?.focus();
  }

  // 読み込めなかったときは、ページを移らずに、ポップアップの中に知らせを出す。
  function showError(dialog, content, message) {
    delete dialog.dataset.printForm;
    dialog.querySelector("[data-dialog-title]")?.replaceChildren();
    dialog.querySelector("[data-dialog-info]")?.replaceChildren();
    dialog.querySelector("[data-dialog-actions]")?.replaceChildren();
    content.textContent = message;
    if (!dialog.open) dialog.showModal();
  }

  window.DialogContent = { fetchHtml, isSaveConflict, show, showError };
})();
