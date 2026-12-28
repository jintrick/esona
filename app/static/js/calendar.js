(() => {
  const page = document.querySelector("[data-calendar]");
  if (!page) return;

  const grid = document.getElementById("calendar-grid");
  const dialog = document.getElementById("calendar-dialog");
  const dialogContent = document.getElementById("calendar-dialog-content");
  const popup = window.DialogContent.attach(dialog);
  window.FormWizard?.guardDialog(dialog);
  // 表示の断片の根の要素が持つ、表示中の値（月のカレンダーは月、日ごとの表示は開始日。今日からなら空）。
  let currentView = grid.querySelector("[data-view-value]")?.dataset.viewValue ?? "";
  const showDeleted = page.querySelector("[data-calendar-show-deleted]");
  let selectedDate = "";

  function isSaveConflict(response) {
    return response.status === 409 && response.headers?.get("X-Save-Conflict") === "1";
  }

  async function responseText(url, options = {}) {
    const response = await fetch(url, { credentials: "same-origin", ...options });
    const body = await response.text();
    if (!response.ok && response.status !== 422 && !isSaveConflict(response)) {
      throw new Error(body || "画面を読み込めませんでした。");
    }
    return { response, body };
  }

  function applyDeletedVisibility() {
    for (const entry of grid.querySelectorAll("[data-calendar-deleted]")) {
      entry.hidden = !showDeleted?.checked;
    }
  }
  showDeleted?.addEventListener("change", applyDeletedVisibility);

  // カレンダーで表示する部品とフォームの初期化。
  function initializeCalendarForm() {
    window.DataTable?.initialize(dialogContent);
    window.Switcher?.initialize(dialogContent);
    window.ResidentChoice?.initialize(dialogContent);
    window.SummaryForm?.initialize(dialogContent);
    window.CopyPanel?.initialize(dialogContent);
    const form = dialogContent.querySelector("form[data-calendar-form]");
    if (!form) return;
    window.SaveForm.initialize(dialogContent);
    window.FormWizard?.initialize(dialogContent);
    form.addEventListener("submit", submitForm);
  }

  function showDialog(html, focus = true) {
    popup.show({ content: html, initialize: initializeCalendarForm, focus });
    const printForm = dialogContent.querySelector("[data-print-form]")?.dataset.printForm;
    if (printForm) dialog.dataset.printForm = printForm;
    else delete dialog.dataset.printForm;
    dialog.querySelector("[data-dialog-info]")?.replaceChildren(...dialogContent.querySelectorAll("[data-dialog-header]"));
    dialog.querySelector("[data-dialog-actions]")?.replaceChildren(...dialogContent.querySelectorAll("[data-dialog-action]"));
    for (const bar of dialogContent.querySelectorAll("[data-form-header]")) {
      if (bar.children.length === 0) bar.remove();
    }
  }

  async function openNewPicker(date) {
    selectedDate = date || "";
    const params = new URLSearchParams();
    if (selectedDate) params.set("on", selectedDate);
    const suffix = params.toString() ? `?${params}` : "";
    const { body } = await responseText(`${page.dataset.newUrl}${suffix}`);
    showDialog(body);
  }

  // 選ばれた利用者（内部キー ptid）の新規作成の入力を、同じポップアップに開く。日付は押したカレンダーの日。
  async function openNewForm(ptid) {
    const url = new URL(`${page.dataset.newUrl}/${ptid}`, window.location.href);
    url.searchParams.set("calendar_dialog", "1");
    if (selectedDate) url.searchParams.set("on", selectedDate);
    const { body } = await responseText(url);
    showDialog(body);
  }

  function showDialogError(error) {
    delete dialog.dataset.printForm;
    dialog.querySelector("[data-dialog-info]")?.replaceChildren();
    dialog.querySelector("[data-dialog-actions]")?.replaceChildren();
    popup.showError(error.message);
  }

  async function openForm(url, focus = true) {
    const requestUrl = new URL(url, window.location.href);
    requestUrl.searchParams.set("calendar_dialog", "1");
    const { body } = await responseText(requestUrl);
    showDialog(body, focus);
  }

  async function showView(value) {
    const url = new URL(page.dataset.viewUrl, window.location.href);
    if (value) url.searchParams.set(page.dataset.viewParam, value);
    const { body } = await responseText(url);
    grid.innerHTML = body;
    applyDeletedVisibility();
    const view = grid.querySelector("[data-view-value]");
    currentView = view.dataset.viewValue;
    const label = document.querySelector("[data-calendar-view-label]");
    if (label) label.textContent = view.dataset.viewLabel;
    for (const button of document.querySelectorAll("[data-calendar-step]")) {
      button.dataset.calendarView = button.dataset.calendarStep === "prev"
        ? view.dataset.viewPrev : view.dataset.viewNext;
    }
  }

  function showFormError(form, error) {
    let message = form.querySelector("[data-calendar-error]");
    if (!message) {
      message = document.createElement("section");
      message.className = "error-summary no-print";
      message.dataset.calendarError = "";
      message.setAttribute("role", "alert");
      form.prepend(message);
    }
    message.textContent = error.message || "保存できませんでした。内容を確認して再試行してください。";
  }

  async function submitForm(event) {
    event.preventDefault();
    const form = event.currentTarget;
    if (form.dataset.submitting === "1") return;
    const submitter = event.submitter;
    const requestBody = submitter ? new FormData(form, submitter) : new FormData(form);
    if (!window.SaveForm.start(form, submitter)) return;
    form.querySelector("[data-calendar-error]")?.remove();
    form.dataset.submitting = "1";
    try {
      const { response, body } = await responseText(form.action, {
        method: "POST",
        body: requestBody,
        headers: { "X-Calendar-Dialog": "1", Accept: "application/json" },
      });
      if (response.status === 422 || isSaveConflict(response)) {
        showDialog(body);
        return;
      }
      const result = JSON.parse(body);
      if (result.next_url) {
        await openForm(result.next_url);
        return;
      }
      let note = "";
      window.SaveForm.announce(dialog);
      try {
        await openForm(result.edit_url, false);
      } catch (error) {
        window.SaveForm.restore(form, { stale: true });
        note = `保存しましたが、入力画面を開き直せませんでした。${error.message}`;
      }
      try {
        await showView(currentView);
      } catch (error) {
        note = note || `保存しましたが、カレンダーを更新できませんでした。ページを再読み込みしてください。${error.message}`;
      }
      if (note) {
        const current = dialogContent.querySelector("form[data-calendar-form]") || form;
        delete current.dataset.submitting;
        showFormError(current, new Error(note));
      }
    } catch (error) {
      delete form.dataset.submitting;
      window.FormWizard?.restore(form);
      window.SaveForm.restore(form, { retry: true });
      showFormError(form, error);
    }
  }

  async function deleteSummary(button) {
    if (!window.confirm("この帳票を削除しますか？")) return;
    const form = button.closest("form");
    const bodyData = new FormData();
    bodyData.set("_save_version", form?.querySelector('[name="_save_version"]')?.value ?? "");
    const { response, body } = await responseText(button.dataset.calendarDelete, {
      method: "POST", body: bodyData, headers: { "X-Calendar-Dialog": "1", Accept: "application/json" },
    });
    if (isSaveConflict(response)) {
      dialogContent.querySelector('[data-ui="save_conflict"]')?.remove();
      dialogContent.insertAdjacentHTML("afterbegin", body);
      dialogContent.scrollTop = 0;
      return;
    }
    if (!response.ok) throw new Error(body || "予定を削除できませんでした。");
    await showView(currentView);
    popup.close();
  }

  async function printSummary(button) {
    const url = button.dataset.calendarPrint;
    const form = button.closest("form[data-calendar-form]");
    if (!window.SaveForm.allowOutput(form) || !url || button.dataset.printing === "1") return;
    form?.querySelector("[data-calendar-error]")?.remove();
    button.dataset.printing = "1";
    button.disabled = true;

    try {
      await window.RecordActions.print(url, {
        host: page, isCurrent: () => dialog.open && (!form || form.isConnected),
      });
    } catch (error) {
      if (!dialog.open || (form && !form.isConnected)) return;
      if (form) {
        showFormError(form, error);
        dialogContent.scrollTop = 0;
      } else {
        throw error;
      }
    } finally {
      delete button.dataset.printing;
      button.disabled = false;
    }
  }

  page.addEventListener("click", async (event) => {
    const viewButton = event.target.closest("[data-calendar-view]");
    const createButton = event.target.closest("[data-calendar-create]");
    const editLink = event.target.closest("[data-calendar-edit]");
    const deleteButton = event.target.closest("[data-calendar-delete]");
    const printButton = event.target.closest("[data-calendar-print]");
    const guidanceButton = event.target.closest("[data-external-guidance]");
    try {
      if (viewButton) await showView(viewButton.dataset.calendarView);
      else if (createButton) await openNewPicker(createButton.dataset.date);
      else if (guidanceButton) window.RecordActions.showGuidance(guidanceButton);
      else if (editLink) {
        event.preventDefault();
        await openForm(editLink.href);
      } else if (deleteButton) await deleteSummary(deleteButton);
      else if (printButton && !printButton.disabled) await printSummary(printButton);
    } catch (error) {
      showDialogError(error);
    }
  });

  // 行の主要なリンク先（data-row-link）を押したとき。リンクを押したときと同じく、帳票をポップアップで開く。
  grid.addEventListener("rowlink:open", async (event) => {
    event.preventDefault();
    try {
      await openForm(event.detail.url);
    } catch (error) {
      showDialogError(error);
    }
  });

  // 利用者選択のコンポーネント（resident-choice.js）で選ばれた人。ポップアップの中で、その人の入力を開く。
  dialogContent.addEventListener("resident-selected", async (event) => {
    try {
      await openNewForm(event.detail);
    } catch (error) {
      showDialogError(error);
    }
  });

  page.addEventListener("change", (event) => {
    const data = dialogContent.querySelector("[data-suggestion-maps]");
    if (!data || !event.target.name) return;
    const children = JSON.parse(data.dataset.suggestionMaps || "{}")[event.target.name] || {};
    for (const [field, optionsByValue] of Object.entries(children)) {
      const list = Array.from(dialogContent.querySelectorAll("datalist"))
        .find((item) => item.id === `options_${field}`);
      const choices = optionsByValue[event.target.value] || [];
      if (!list) continue;
      list.replaceChildren(...choices.map((name) => {
        const option = document.createElement("option");
        option.value = name;
        return option;
      }));
      const child = Array.from(dialogContent.querySelectorAll("input"))
        .find((item) => item.id === `f_${field}`);
      if (child) child.value = "";
    }
  });
})();
