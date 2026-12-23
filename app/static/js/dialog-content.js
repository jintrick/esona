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

  // 断片の中身に応じた初期化。selector に合う要素がある断片を表示したときだけ呼ぶ。
  const initializers = [];
  function register(selector, initialize) {
    initializers.push({ selector, initialize });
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
    for (const entry of initializers) {
      if (content.querySelector(entry.selector)) entry.initialize(content);
    }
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

  // load が使う枠。画面の main に1つだけ作り、同じ操作の間は同じ要素を使う。
  const FRAME = `
    <form method="dialog" class="dialog__bar"><h2 class="page-title" id="shared-dialog-title" data-dialog-title></h2><div data-dialog-info></div><div data-dialog-actions></div><button type="submit" class="btn btn--secondary" aria-label="閉じる">閉じる</button></form>
    <div class="dialog__content" data-dialog-body></div>`;
  const pending = new WeakMap(); // 枠 → 読み込み中の AbortController

  function frame(host) {
    let dialog = host.querySelector(":scope > dialog[data-shared-dialog]");
    if (dialog) return dialog;
    dialog = document.createElement("dialog");
    dialog.className = "dialog";
    dialog.dataset.sharedDialog = "";
    dialog.setAttribute("aria-labelledby", "shared-dialog-title");
    dialog.innerHTML = FRAME;
    host.append(dialog);
    // 閉じたら読み込みを中断する。遅れた応答で枠が開き直らないようにする。
    dialog.addEventListener("close", () => pending.get(dialog)?.abort());
    window.FormWizard?.guardDialog(dialog);
    return dialog;
  }

  // 起動元の画面の枠を開き、url の断片を読み込んで表示する。前の読み込みは中断する。
  async function load(opener, url) {
    const dialog = frame(opener.closest("main"));
    const content = dialog.querySelector("[data-dialog-body]");
    pending.get(dialog)?.abort();
    const controller = new AbortController();
    pending.set(dialog, controller);
    showError(dialog, content, "読み込み中です。");
    try {
      const { response, body } = await fetchHtml(url, { signal: controller.signal });
      // fetchHtml が例外にしない 422・409 も、ここでは失敗。
      if (!response.ok) throw new Error(`状態 ${response.status}`);
      if (!controller.signal.aborted) show(dialog, content, body);
    } catch {
      // 応答の本文やブラウザーのエラー文は、職員に見せない。
      if (!controller.signal.aborted) {
        showError(dialog, content, "読み込めませんでした。ページを読み込み直してから、もう一度お試しください。");
      }
    }
  }

  window.DialogContent = { fetchHtml, isSaveConflict, show, showError, load, register };
})();
