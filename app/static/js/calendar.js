(() => {
  const page = document.querySelector("[data-calendar]");
  if (!page) return;

  const grid = document.getElementById("calendar-grid");
  const dialog = document.getElementById("calendar-dialog");
  const dialogContent = document.getElementById("calendar-dialog-content");
  let currentMonth = grid.querySelector(".calendar")?.dataset.monthValue;
  let selectedDate = "";
  const formUpdaters = new WeakMap();

  async function responseText(url, options = {}) {
    const response = await fetch(url, { credentials: "same-origin", ...options });
    const body = await response.text();
    if (!response.ok && response.status !== 422) throw new Error(body || "画面を読み込めませんでした。");
    return { response, body };
  }

  function initializePicker() {
    window.DataTable?.initialize(dialogContent);
    window.Switcher?.initialize(dialogContent);
    window.ResidentPicker?.initialize(dialogContent);
  }

  function initializeDialogForm() {
    initializePicker();
    window.FormWizard?.initialize(dialogContent);
    window.SummaryForm?.initialize(dialogContent);
    window.CopyPanel?.initialize(dialogContent);
    const form = dialogContent.querySelector("form[data-calendar-form]");
    if (!form) return;
    form.addEventListener("submit", submitForm);
    trackChanges(form);
  }

  // 変更がないときは「保存する」と「印刷する」「コピー」の扱いを分ける。
  // 保存する: 変更があるときだけ押せる。 印刷する・コピーする: 保存済みで、未保存の変更がないときだけ押せる。
  function trackChanges(form) {
    const root = form.closest(".calendar-dialog__form") || form;
    const submitButtons = Array.from(form.querySelectorAll('button[type="submit"]'));
    const save = submitButtons[0];
    const print = form.querySelector("[data-calendar-print]");
    const copyTriggers = Array.from(root.querySelectorAll("[data-copy-trigger]"));
    const copyUnsavedNotes = Array.from(root.querySelectorAll("[data-copy-unsaved]"));
    const copyStatuses = Array.from(root.querySelectorAll("[data-copy-status]"));
    const snapshot = () => window.FormWizard?.snapshot(form)
      || new URLSearchParams(new FormData(form)).toString();
    const baseline = form.matches("form[data-wizard]")
      ? window.FormWizard?.snapshot(form, true) || snapshot()
      : snapshot();
    const update = () => {
      const changed = form.hasAttribute("data-calendar-unsaved") || snapshot() !== baseline;
      const submitting = form.dataset.submitting === "1";
      const canSaveUnchangedStep = form.hasAttribute("data-calendar-step");
      const matchesSaved = !changed && !submitting && form.dataset.savedStale !== "1";
      if (!submitting) {
        if (form.matches("form[data-wizard]")) {
          for (const button of submitButtons) button.disabled = false;
        } else if (save) {
          save.disabled = !changed && !canSaveUnchangedStep;
        }
      }
      if (print) print.disabled = !matchesSaved || !print.dataset.calendarPrint || print.dataset.printing === "1";
      for (const trigger of copyTriggers) trigger.disabled = !matchesSaved;
      for (const note of copyUnsavedNotes) note.hidden = matchesSaved;
      if (!matchesSaved) {
        for (const status of copyStatuses) {
          status.textContent = "";
          status.classList.remove("copy-panel__status--ok", "copy-panel__status--error");
        }
      }
    };
    formUpdaters.set(form, update);
    form.addEventListener("input", update);
    form.addEventListener("change", update);
    update();
  }

  // 見出し（「受診予定 修正」「利用者を選ぶ」など）は、「閉じる」と同じ行に出す。
  function moveHeading() {
    const title = dialog.querySelector("[data-dialog-title]");
    if (!title) return;
    const heading = dialogContent.querySelector(".page-title, .calendar-dialog__title");
    title.replaceChildren(...(heading ? heading.childNodes : []));
    heading?.remove();
    // 利用者の情報など、見出しの行に出す項目（data-dialog-header）も同じ行へ移す。
    dialog.querySelector("[data-dialog-info]")?.replaceChildren(...dialogContent.querySelectorAll("[data-dialog-header]"));
  }

  function showDialog(html) {
    window.FormWizard?.discard(dialogContent);
    dialogContent.innerHTML = html;
    moveHeading();
    if (!dialog.open) dialog.showModal();
    // 閉じているあいだは位置を戻せないので、開いた後に、上から表示する。
    dialogContent.scrollTop = 0;
    initializeDialogForm();
    dialogContent.querySelector("input, button, a")?.focus();
  }

  async function openNewPicker(date) {
    selectedDate = date || "";
    const params = new URLSearchParams();
    if (selectedDate) params.set("on", selectedDate);
    const suffix = params.toString() ? `?${params}` : "";
    const { body } = await responseText(`${page.dataset.newUrl}${suffix}`);
    showDialog(body);
  }

  async function openForm(url) {
    const requestUrl = new URL(url, window.location.href);
    requestUrl.searchParams.set("calendar_dialog", "1");
    const { body } = await responseText(requestUrl);
    showDialog(body);
  }

  async function showMonth(month) {
    const url = new URL(page.dataset.monthUrl, window.location.href);
    url.searchParams.set("month", month);
    const { body } = await responseText(url);
    grid.innerHTML = body;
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
    if (form.dataset.submitting === "1") return;
    form.querySelector("[data-calendar-error]")?.remove();
    form.dataset.submitting = "1";
    formUpdaters.get(form)?.();
    const submitButton = event.submitter || form.querySelector('button[type="submit"]');
    if (submitButton) submitButton.disabled = true;
    try {
      const { response, body } = await responseText(form.action, {
        method: "POST",
        body: new FormData(form),
        headers: { "X-Calendar-Dialog": "1", Accept: "application/json" },
      });
      if (form.matches("form[data-wizard]")
          && form.elements.namedItem("_wizard_action")?.value !== "confirm") {
        showDialog(body);
        return;
      }
      if (response.status === 422) {
        showDialog(body);
        return;
      }
      const result = JSON.parse(body);
      let note = "";
      try {
        await openForm(result.next_url || result.edit_url);
      } catch (error) {
        form.dataset.savedStale = "1";
        note = `保存しましたが、入力画面を開き直せませんでした。${error.message}`;
      }
      try {
        await showMonth(currentMonth);
      } catch (error) {
        note = note || `保存しましたが、カレンダーを更新できませんでした。ページを再読み込みしてください。${error.message}`;
      }
      if (note) {
        const current = dialogContent.querySelector("form[data-calendar-form]") || form;
        delete current.dataset.submitting;
        formUpdaters.get(current)?.();
        showFormError(current, new Error(note));
      }
    } catch (error) {
      delete form.dataset.submitting;
      window.FormWizard?.restore(form);
      if (submitButton) submitButton.disabled = false;
      formUpdaters.get(form)?.();
      showFormError(form, error);
    }
  }

  async function deleteSummary(button) {
    if (!window.confirm("この帳票を削除しますか？")) return;
    const { response, body } = await responseText(button.dataset.calendarDelete, {
      method: "POST", headers: { "X-Calendar-Dialog": "1", Accept: "application/json" },
    });
    if (!response.ok) throw new Error(body || "予定を削除できませんでした。");
    await showMonth(currentMonth);
    dialog.close();
  }

  function closeDialog() {
    const form = dialogContent.querySelector("form[data-wizard]");
    const returnFocus = document.activeElement;
    let confirmed;
    if (window.FormWizard?.confirmClose) {
      confirmed = window.FormWizard.confirmClose(form, returnFocus);
    } else {
      confirmed = !form || !window.FormWizard?.isDirty(form)
        || window.confirm("入力した答えは保存されず失われます。閉じますか？");
      if (!confirmed && returnFocus?.isConnected && typeof returnFocus.focus === "function") {
        returnFocus.focus({ preventScroll: true });
      }
    }
    if (!confirmed) return;
    window.FormWizard?.discard(dialogContent);
    dialog.close();
  }

  dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    closeDialog();
  });
  dialog.addEventListener("submit", (event) => {
    if (event.target.matches('form[method="dialog"]')) {
      event.preventDefault();
      closeDialog();
    }
  });
  dialog.addEventListener("close", () => window.FormWizard?.discard(dialogContent));

  function loadPrintFrame(frame, url) {
    const expectedPath = new URL(url, window.location.href).pathname;
    return new Promise((resolve, reject) => {
      const cleanup = () => {
        frame.removeEventListener("load", onLoad);
        frame.removeEventListener("error", onError);
      };
      const onLoad = () => {
        cleanup();
        let doc = null;
        let actualPath = "";
        try {
          doc = frame.contentDocument;
          actualPath = frame.contentWindow?.location?.pathname || "";
        } catch {
          doc = null;
        }
        // 削除済み等のときサーバーは利用者ページへ 303 リダイレクトするため、パス違いや印刷本文不在を失敗として扱う。
        const redirected = Boolean(actualPath && actualPath !== "blank" && actualPath !== expectedPath);
        if (!doc || redirected || !doc.querySelector("[data-print-document]")) {
          reject(new Error("印刷用の画面を読み込めませんでした。予定が削除されている可能性があります。"));
          return;
        }
        resolve(frame);
      };
      const onError = () => {
        cleanup();
        reject(new Error("印刷用の画面を読み込めませんでした。接続を確認して再試行してください。"));
      };
      frame.addEventListener("load", onLoad);
      frame.addEventListener("error", onError);
      frame.src = url;
    });
  }

  async function printSummary(button) {
    const url = button.dataset.calendarPrint;
    if (!url || button.dataset.printing === "1") return;
    const form = button.closest("form[data-calendar-form]");
    form?.querySelector("[data-calendar-error]")?.remove();
    button.dataset.printing = "1";
    if (form) formUpdaters.get(form)?.();
    else button.disabled = true;

    page.querySelector("iframe[data-calendar-print-frame]")?.remove();
    const frame = document.createElement("iframe");
    frame.className = "calendar-print-frame no-print";
    frame.dataset.calendarPrintFrame = "";
    frame.setAttribute("aria-hidden", "true");
    frame.tabIndex = -1;
    page.append(frame);

    try {
      await loadPrintFrame(frame, url);
      if (!dialog.open || !frame.isConnected || (form && !form.isConnected)) return;
      const doc = frame.contentDocument;
      if (doc?.fonts?.ready) await doc.fonts.ready;
      if (!dialog.open || !frame.isConnected || (form && !form.isConnected)) return;
      if (typeof frame.contentWindow?.print !== "function") {
        throw new Error("このブラウザでは印刷を実行できませんでした。");
      }
      frame.contentWindow.print();
    } catch (error) {
      frame.remove();
      if (!dialog.open || (form && !form.isConnected)) return;
      if (form) {
        showFormError(form, error);
        dialogContent.scrollTop = 0;
      } else {
        throw error;
      }
    } finally {
      delete button.dataset.printing;
      if (form) formUpdaters.get(form)?.();
      else button.disabled = false;
    }
  }

  page.addEventListener("click", async (event) => {
    const monthButton = event.target.closest("[data-calendar-month]");
    const createButton = event.target.closest("[data-calendar-create]");
    const editLink = event.target.closest("[data-calendar-edit]");
    const residentLink = event.target.closest("[data-calendar-resident]");
    const deleteButton = event.target.closest("[data-calendar-delete]");
    const closeButton = event.target.closest("[data-dialog-close]");
    const printButton = event.target.closest("[data-calendar-print]");
    const guidanceButton = event.target.closest("[data-external-guidance]");
    try {
      if (monthButton) await showMonth(monthButton.dataset.calendarMonth);
      else if (createButton) await openNewPicker(createButton.dataset.date);
      else if (guidanceButton) {
        const root = guidanceButton.closest(".calendar-dialog__form");
        for (const message of root.querySelectorAll("[data-external-guidance-message]")) {
          message.hidden = message.dataset.externalGuidanceMessage !== guidanceButton.dataset.externalGuidance;
        }
      } else if (editLink) {
        event.preventDefault();
        await openForm(editLink.href);
      } else if (residentLink) {
        event.preventDefault();
        const url = new URL(`${page.dataset.newUrl}/${residentLink.dataset.calendarResident}`, window.location.href);
        url.searchParams.set("calendar_dialog", "1");
        if (selectedDate) url.searchParams.set("on", selectedDate);
        const { body } = await responseText(url);
        showDialog(body);
      } else if (deleteButton) await deleteSummary(deleteButton);
      else if (closeButton) closeDialog();
      else if (printButton && !printButton.disabled) await printSummary(printButton);
    } catch (error) {
      dialog.querySelector("[data-dialog-title]")?.replaceChildren();
      dialog.querySelector("[data-dialog-info]")?.replaceChildren();
      dialogContent.textContent = error.message;
      if (!dialog.open) dialog.showModal();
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
