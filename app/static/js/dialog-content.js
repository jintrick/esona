// HTML 断片を <dialog> に読み込んで開く処理（window.DialogContent）。全ページ共通で、base.html が読み込む。
// HTML 断片を利用する画面と共通のダイアログが使う。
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


  const states = new WeakMap();
  const initializers = new Map();

  function register(kind, initialize) {
    initializers.set(kind, initialize);
  }

  function forHost(host) {
    let dialog = host.querySelector("[data-shared-dialog]");
    if (dialog) return dialog;
    const template = document.querySelector("template[data-shared-dialog-template]");
    if (!template) return null;
    const fragment = document.importNode(template.content, true);
    dialog = fragment.querySelector("[data-shared-dialog]");
    if (!dialog) return null;
    host.append(fragment);
    return dialog;
  }

  function stateFor(dialog) {
    let state = states.get(dialog);
    if (state) return state;
    state = { pending: null, opener: null };
    states.set(dialog, state);
    window.FormWizard?.guardDialog(dialog);
    dialog.addEventListener("close", () => {
      if (dialog.open) return;
      state.pending?.abort();
      state.pending = null;
      const target = state.opener?.isConnected ? state.opener : dialog.closest("[data-dialog-host]")?.querySelector("button");
      target?.focus();
    });
    return state;
  }

  function contentFor(dialog) {
    return dialog.querySelector("[data-dialog-content]");
  }

  function display(dialog, html, kind, focus = true) {
    const content = contentFor(dialog);
    dialog.classList.toggle("dialog--picker", kind === "picker");
    show(dialog, content, html, { initialize: initializers.get(kind), focus });
  }

  async function load(dialog, url, kind, { opener = null, focus = true, preserve = false } = {}) {
    const state = stateFor(dialog);
    state.pending?.abort();
    const controller = new AbortController();
    state.pending = controller;
    if (opener) state.opener = opener;
    const content = contentFor(dialog);
    if (!preserve) {
      dialog.classList.toggle("dialog--picker", kind === "picker");
      show(dialog, content, "<p>読み込み中</p>");
      dialog.querySelector('form[method="dialog"] button')?.focus();
    }
    try {
      const { body } = await fetchHtml(url, { signal: controller.signal });
      if (controller.signal.aborted || !dialog.open) return false;
      state.pending = null;
      display(dialog, body, kind, focus);
      return true;
    } catch (error) {
      if (controller.signal.aborted || !dialog.open) return false;
      state.pending = null;
      if (preserve) throw error;
      showError(dialog, content, error.message || "画面を読み込めませんでした。");
      dialog.querySelector('form[method="dialog"] button')?.focus();
      return false;
    }
  }

  window.DialogContent = { fetchHtml, isSaveConflict, show, showError, register, display, load, forHost };

})();
