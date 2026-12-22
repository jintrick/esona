// 施設業務日誌の「看護処置状況を開く」。日誌のページを離れずに、看護処置状況を <dialog> で開く。
// 保存すると、フロアの看護処置等の人数を日誌の欄へ写してポップアップを閉じる。日誌は自動では保存しない（職員が日誌を保存する）。
// 規則: docs/ui-guidelines.md 6.4（ポップアップ）と 6.9（操作への警告はトースト）。
(() => {
  const dialog = document.querySelector("[data-nursing-care-dialog]");
  const content = dialog?.querySelector("[data-nursing-care-content]");
  const logForm = document.querySelector(".summary-editor form[data-save-form]");
  if (!dialog || !content || !logForm) return;
  window.FormWizard?.guardDialog(dialog);

  const OPEN_FAILED = "看護処置状況を読み込めませんでした。接続を確認して、もう一度開いてください。";
  const NO_FLOOR = "このフロアの看護処置状況は開けません。フロアの設定を確認してください。";
  const REJECTED = "保存できませんでした。閉じて、看護処置状況を開き直してください。";
  const UNKNOWN = "保存できたか確認できませんでした。もう一度「保存する」を押してください。";
  const UNCERTAIN_NOTE = "前回の保存が反映されたか確認できていません。下の内容を確かめて、日誌の看護処置等の人数が違えば手で直してください。";
  // 保存できたか分からない結果のあいだ、ポップアップを開くたびに知らせる。成功の応答を受けたら消す。
  let uncertain = false;

  const initializeFragment = (root) => window.SaveForm.initialize(root);

  function clearNotices(form) {
    for (const notice of form.querySelectorAll("[data-nursing-care-error]")) notice.remove();
  }

  // 保存フォームの先頭に、案内を1つだけ出す。
  function showFormNotice(form, text) {
    clearNotices(form);
    const notice = document.createElement("div");
    notice.className = "notice notice--danger";
    notice.setAttribute("role", "alert");
    notice.dataset.nursingCareError = "";
    notice.textContent = text;
    form.prepend(notice);
  }

  function showUncertainNote() {
    if (!uncertain) return;
    const form = content.querySelector("form[data-nursing-care-form]");
    if (!form) return;
    const note = document.createElement("div");
    note.className = "notice notice--caution";
    note.dataset.nursingCareError = "";
    note.textContent = UNCERTAIN_NOTE;
    form.prepend(note);
  }

  // 日誌の看護処置等の欄へ人数を写す。input を出すので、保存ボタンの状態と未保存の判定が追従する。
  function applyCounts(counts) {
    for (const [number, value] of Object.entries(counts)) {
      const field = logForm.querySelector(`[name="procedure_${number}"]`);
      if (field) field.value = String(value);
    }
    logForm.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function toast(text) {
    window.Toast?.show({ kind: "warning", text, id: "nursing-care-save" });
  }

  function stillOpen(form) {
    return dialog.open && form.isConnected && content.contains(form);
  }

  // 保存の応答を、状態コードとヘッダーで分ける。文言は画面の固定文だけを出す（サーバーの本文は、保存していないと分かるときだけ）。
  async function post(form) {
    const response = await fetch(form.action, {
      method: "POST",
      credentials: "same-origin",
      body: new FormData(form),
      headers: { Accept: "application/json" },
    });
    return { response, body: await response.text() };
  }

  async function save(form) {
    let result;
    try {
      result = await post(form);
    } catch {
      result = { response: null, body: "" };
    }
    const { response, body } = result;
    const open = stillOpen(form);

    if (response?.status === 200) {
      let counts;
      try {
        counts = JSON.parse(body).counts;
      } catch {
        counts = null;
      }
      if (!counts) {
        uncertain = true;
        if (open) {
          window.SaveForm.restore(form, { retry: true });
          showFormNotice(form, UNKNOWN);
        } else toast("看護処置状況を保存できたか確認できませんでした。開き直して内容を確かめてください。");
        return;
      }
      uncertain = false;
      applyCounts(counts);
      if (open) {
        dialog.close();
        window.SaveForm.announce();
      }
      return;
    }

    if (response?.status === 409 && response.headers.get("X-Save-Conflict") === "1") {
      if (open) {
        window.DialogContent.show(dialog, content, body, { initialize: initializeFragment });
        showUncertainNote();
      } else toast("看護処置状況は保存されませんでした。ほかの職員が先に保存しています。開き直して確かめてください。");
      uncertain = false;
      return;
    }

    if (response?.status === 422 || (response?.status === 503 && response.headers.get("X-Save-Result") === "not-saved")) {
      const text = response.status === 422 ? REJECTED : body;
      if (open) {
        window.SaveForm.restore(form, { retry: true });
        showFormNotice(form, text);
      } else toast("看護処置状況は保存されませんでした。開き直して確かめてください。");
      return;
    }

    // 保存できたか分からない（通信断・サーバーの失敗）。
    uncertain = true;
    if (open) {
      window.SaveForm.restore(form, { retry: true });
      showFormNotice(form, UNKNOWN);
    } else toast("看護処置状況を保存できたか確認できませんでした。開き直して内容を確かめてください。");
  }

  // 日誌の「看護処置状況を開く」。URL は ui.button の data 属性で、JSON の文字列になっている。
  async function open(button) {
    let url;
    try {
      url = JSON.parse(button.dataset.nursingCareUrl);
      if (typeof url !== "string" || !url) throw new Error("URL");
    } catch {
      window.DialogContent.showError(dialog, content, OPEN_FAILED);
      return;
    }
    try {
      const response = await fetch(url, { credentials: "same-origin" });
      const body = await response.text();
      if (response.status === 422) {
        window.DialogContent.showError(dialog, content, NO_FLOOR);
        return;
      }
      if (!response.ok) throw new Error("open");
      window.DialogContent.show(dialog, content, body, { initialize: initializeFragment });
      showUncertainNote();
    } catch {
      window.DialogContent.showError(dialog, content, OPEN_FAILED);
    }
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-nursing-care-url]");
    if (!button) return;
    event.preventDefault();
    open(button);
  });

  // 「閉じる」（form method="dialog"）は guardDialog が扱う。ここでは看護処置状況の保存フォームだけを扱う。
  // 保存フォームの二重送信や変更のない保存は、save-form.js（document の capture）が先に止めている（defaultPrevented）。
  dialog.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches?.("form[data-nursing-care-form]")) return;
    if (event.defaultPrevented) return;
    event.preventDefault();
    save(form);
  });
})();
