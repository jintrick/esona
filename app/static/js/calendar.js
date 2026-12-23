(() => {
  const page = document.querySelector("[data-calendar]");
  if (!page) return;

  const grid = document.getElementById("calendar-grid");
  const dialog = window.DialogContent.forHost(page);
  const dialogContent = dialog.querySelector("[data-dialog-content]");
  let currentMonth = grid.querySelector(".calendar")?.dataset.monthValue;
  const showDeleted = page.querySelector("[data-calendar-show-deleted]");
  let pendingMonth = null;
  const pendingNext = new WeakMap();

  // 断片の読み込みと、ダイアログへの表示は共有の dialog-content.js（window.DialogContent）。
  const responseText = (url, options) => window.DialogContent.fetchHtml(url, options);

  function applyDeletedVisibility() {
    for (const entry of grid.querySelectorAll("[data-calendar-deleted]")) {
      entry.hidden = !showDeleted?.checked;
    }
  }
  showDeleted?.addEventListener("change", applyDeletedVisibility);

  // カレンダーのフォームだけの初期化。一覧表・切り替え・利用者選択・ウィザードの初期化は DialogContent.show が行う。
  function initializeCalendarForm() {
    window.SummaryForm?.initialize(dialogContent);
    window.CopyPanel?.initialize(dialogContent);
    const form = dialogContent.querySelector("form[data-calendar-form]");
    if (!form) return;
    window.SaveForm.initialize(dialogContent);
    window.FormWizard?.initialize(dialogContent);
    window.FormWizard?.guardDialog(dialog);
    form.addEventListener("submit", submitForm);
  }

  window.DialogContent.register("form", initializeCalendarForm);

  function showDialog(html, focus = true) {
    window.DialogContent.display(dialog, html, "form", focus);
  }

  async function openForm(url, focus = true, opener = null, preserve = false) {
    const requestUrl = new URL(url, window.location.href);
    requestUrl.searchParams.set("calendar_dialog", "1");
    return window.DialogContent.load(dialog, requestUrl, "form", { focus, opener, preserve });
  }

  async function showMonth(month) {
    const url = new URL(page.dataset.monthUrl, window.location.href);
    url.searchParams.set("month", month);
    pendingMonth?.abort();
    const controller = new AbortController();
    pendingMonth = controller;
    currentMonth = month;
    let body;
    try {
      ({ body } = await responseText(url, { signal: controller.signal }));
    } catch (error) {
      if (controller.signal.aborted) return;
      throw error;
    }
    if (controller.signal.aborted) return;
    pendingMonth = null;
    grid.innerHTML = body;
    applyDeletedVisibility();
    currentMonth = month;
    const currentGrid = grid.querySelector(".calendar");
    const label = document.querySelector("[data-calendar-month-label]");
    const [year, monthNumber] = month.split("-").map(Number);
    if (label) label.textContent = `${year}年${monthNumber}月`;
    for (const button of document.querySelectorAll("[data-calendar-month]")) {
      button.dataset.calendarMonth = button.getAttribute("aria-label") === "前月を表示"
        ? currentGrid.dataset.prevMonth : currentGrid.dataset.nextMonth;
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
    if (pendingNext.has(form)) {
      await pendingNext.get(form)();
      return;
    }
    if (form.dataset.submitting === "1") return;
    const isCurrent = () => dialog.open && form.isConnected && dialog.contains(form);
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
      if (response.status === 422 || window.DialogContent.isSaveConflict(response)) {
        if (isCurrent()) showDialog(body);
        return;
      }
      const result = JSON.parse(body);
      if (result.next_url) {
        if (!isCurrent()) return;
        const retryNext = async () => {
          if (!isCurrent()) return;
          form.querySelector("[data-calendar-error]")?.remove();
          try {
            await openForm(result.next_url, true, null, true);
          } catch (error) {
            if (!isCurrent()) return;
            delete form.dataset.submitting;
            window.FormWizard?.restore(form);
            window.SaveForm.restore(form, { retry: true });
            showFormError(form, error);
            const retry = document.createElement("button");
            retry.type = "button";
            retry.className = "btn btn--secondary";
            retry.textContent = "次の入力画面を再読み込みする";
            retry.addEventListener("click", retryNext);
            form.querySelector("[data-calendar-error]").append(retry);
          }
        };
        pendingNext.set(form, retryNext);
        await retryNext();
        return;
      }
      let note = "";
      let savedForm = form;
      if (isCurrent()) {
        window.SaveForm.announce(dialog);
        try {
          const displayed = await openForm(result.edit_url, false, null, true);
          if (displayed) savedForm = dialogContent.querySelector("form[data-calendar-form]");
        } catch (error) {
          if (isCurrent()) {
            window.SaveForm.restore(form, { stale: true });
            note = `保存しましたが、入力画面を開き直せませんでした。${error.message}`;
          }
        }
      }
      try {
        await showMonth(currentMonth);
      } catch (error) {
        note = note || `保存しましたが、カレンダーを更新できませんでした。ページを再読み込みしてください。${error.message}`;
      }
      if (note && dialog.open && savedForm?.isConnected && dialog.contains(savedForm)) {
        const current = savedForm;
        delete current.dataset.submitting;
        showFormError(current, new Error(note));
      }
    } catch (error) {
      if (!isCurrent()) return;
      delete form.dataset.submitting;
      window.FormWizard?.restore(form);
      window.SaveForm.restore(form, { retry: true });
      showFormError(form, error);
    }
  }

  async function deleteSummary(button) {
    if (!window.confirm("この帳票を削除しますか？")) return;
    const form = button.closest("form");
    const isCurrent = () => dialog.open && form?.isConnected && dialog.contains(form);
    const bodyData = new FormData();
    bodyData.set("_save_version", form?.querySelector('[name="_save_version"]')?.value ?? "");
    try {
      const { response, body } = await responseText(button.dataset.calendarDelete, {
        method: "POST", body: bodyData, headers: { "X-Calendar-Dialog": "1", Accept: "application/json" },
      });
      if (window.DialogContent.isSaveConflict(response)) {
        if (!isCurrent()) return;
        dialogContent.querySelector('[data-ui="save_conflict"]')?.remove();
        dialogContent.insertAdjacentHTML("afterbegin", body);
        dialogContent.scrollTop = 0;
        return;
      }
      if (!response.ok) throw new Error(body || "予定を削除できませんでした。");
      await showMonth(currentMonth);
      if (isCurrent()) dialog.close();
    } catch (error) {
      if (isCurrent()) showFormError(form, error);
    }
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
    const monthButton = event.target.closest("[data-calendar-month]");
    const editLink = event.target.closest("[data-calendar-edit]");
    const deleteButton = event.target.closest("[data-calendar-delete]");
    const printButton = event.target.closest("[data-calendar-print]");
    const guidanceButton = event.target.closest("[data-external-guidance]");
    try {
      if (monthButton) await showMonth(monthButton.dataset.calendarMonth);
      else if (guidanceButton) window.RecordActions.showGuidance(guidanceButton);
      else if (editLink) {
        event.preventDefault();
        await openForm(editLink.href, true, editLink);
      } else if (deleteButton) await deleteSummary(deleteButton);
      else if (printButton && !printButton.disabled) await printSummary(printButton);
    } catch (error) {
      const form = dialogContent.querySelector("form[data-calendar-form]");
      if (dialog.open && form) showFormError(form, error);
      else window.DialogContent.showError(dialog, dialogContent, error.message);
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
