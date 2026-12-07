(() => {
  const initialized = new WeakSet();
  const guardedDialogs = new WeakSet();
  const demoSubmitDialogs = new WeakSet();
  const beforeUnloadForms = new Set();
  let beforeUnloadAttached = false;
  let demoOpenListenerAttached = false;

  function parseJson(input, fallback) {
    try {
      return JSON.parse(input?.value || "");
    } catch {
      return fallback;
    }
  }

  function stable(value) {
    if (Array.isArray(value)) return value.map(stable);
    if (value && typeof value === "object") {
      return Object.fromEntries(Object.keys(value).sort().map((key) => [key, stable(value[key])]));
    }
    return value;
  }

  function currentPage(form) {
    return form.querySelector("[data-wizard-page]");
  }

  function pageAnswerNames(page) {
    const names = new Set();
    for (const control of page?.querySelectorAll("input[name], select[name], textarea[name]") || []) {
      names.add(control.name);
    }
    return names;
  }

  function currentPageAnswers(form, answers) {
    const page = currentPage(form);
    if (!page) return answers;
    for (const wrapper of page.querySelectorAll(".form-field[data-key]")) {
      const key = wrapper.dataset.key;
      const kind = wrapper.dataset.kind;
      const controls = Array.from(wrapper.querySelectorAll("input[name], select[name], textarea[name]"));
      for (const name of [key, `${key}_custom`, `${key}_enabled`]) delete answers[name];
      const enabled = controls.find((control) => control.matches("[data-time-toggle]"));
      if (enabled) {
        if (!enabled.checked || enabled.disabled) continue;
        const value = controls.find((control) => control.name === key)?.value || "";
        if (value) {
          answers[key] = value;
          answers[`${key}_enabled`] = "1";
        }
        continue;
      }
      const usable = controls.filter((control) => !control.disabled);
      if (kind === "multi") {
        const selected = usable.filter((control) => control.type === "checkbox" && control.checked)
          .map((control) => control.value);
        if (selected.length) answers[key] = selected;
      } else if (kind === "check") {
        if (usable.some((control) => control.type === "checkbox" && control.checked)) answers[key] = "1";
      } else {
        const selected = usable.find((control) =>
          control.type === "radio" ? control.checked : control.name === key);
        if (!selected || selected.value === "") continue;
        answers[key] = selected.value;
        if (selected.value === "__custom__") {
          const custom = usable.find((control) => control.name === `${key}_custom`);
          if (custom?.value) answers[`${key}_custom`] = custom.value;
        }
      }
    }
    return answers;
  }

  function formSnapshot(form, useBaseline = false) {
    const names = pageAnswerNames(currentPage(form));
    const excluded = new Set([
      "_wizard_action", "_wizard_answers", "_wizard_baseline", "_wizard_reviewed", "_wizard_visited",
    ]);
    const entries = Array.from(new FormData(form).entries())
      .filter(([key]) => !excluded.has(key) && !names.has(key));
    const stateName = useBaseline ? "_wizard_baseline" : "_wizard_answers";
    const state = parseJson(form.elements.namedItem(stateName), {});
    const answers = useBaseline ? state : currentPageAnswers(form, { ...state });
    entries.push(["_wizard_answers", JSON.stringify(stable(answers))]);
    return new URLSearchParams(entries).toString();
  }

  function submissionData(form, submitter) {
    const data = new FormData(form, submitter);
    if (submitter?.name && !data.getAll(submitter.name).includes(submitter.value)) {
      data.append(submitter.name, submitter.value);
    }
    return data;
  }

  function dirty(form) {
    if (form.dataset.wizardSnapshotReady !== "1" && form.hasAttribute("data-calendar-unsaved")) return true;
    return formSnapshot(form) !== formSnapshot(form, true);
  }

  function beforeUnload(event) {
    for (const form of beforeUnloadForms) {
      if (form.isConnected && dirty(form) && form.dataset.wizardSubmitting !== "1"
          && form.dataset.submitting !== "1") {
        event.preventDefault();
        event.returnValue = "";
        return;
      }
    }
  }

  function trackBeforeUnload(form, shouldGuard) {
    if (shouldGuard) {
      beforeUnloadForms.add(form);
      if (!beforeUnloadAttached) {
        window.addEventListener("beforeunload", beforeUnload);
        beforeUnloadAttached = true;
      }
    } else {
      beforeUnloadForms.delete(form);
      if (beforeUnloadAttached && beforeUnloadForms.size === 0) {
        window.removeEventListener("beforeunload", beforeUnload);
        beforeUnloadAttached = false;
      }
    }
  }

  function updateDirty(form) {
    form.dataset.wizardSnapshotReady = "1";
    const changed = dirty(form);
    form.toggleAttribute("data-calendar-unsaved", changed);
    trackBeforeUnload(form, changed);
  }

  function confirmClose(form, returnFocus = document.activeElement) {
    if (form && dirty(form) && !window.confirm("入力した答えは保存されず失われます。閉じますか？")) {
      if (returnFocus?.isConnected && typeof returnFocus.focus === "function") {
        returnFocus.focus({ preventScroll: true });
      }
      return false;
    }
    if (form) discard(form);
    return true;
  }

  function requestClose(dialog, returnFocus = document.activeElement) {
    const form = dialog.querySelector("form[data-wizard]");
    if (!confirmClose(form, returnFocus)) return false;
    discard(dialog);
    if (dialog.open) dialog.close();
    return true;
  }

  function guardDialog(dialog) {
    if (!dialog || guardedDialogs.has(dialog)) return;
    guardedDialogs.add(dialog);
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      requestClose(dialog, document.activeElement);
    });
    dialog.addEventListener("click", (event) => {
      const closeButton = event.target.closest?.("[data-dialog-close]");
      if (!closeButton || !dialog.contains(closeButton)) return;
      event.preventDefault();
      requestClose(dialog, document.activeElement);
    });
    dialog.addEventListener("submit", (event) => {
      if (!event.target.matches?.('form[method="dialog"]')) return;
      event.preventDefault();
      requestClose(dialog, document.activeElement);
    });
    dialog.addEventListener("close", () => discard(dialog));
  }

  function initialize(root = document) {
    for (const form of root.querySelectorAll("form[data-wizard]")) {
      if (initialized.has(form)) continue;
      initialized.add(form);
      form.addEventListener("input", () => updateDirty(form));
      form.addEventListener("change", () => updateDirty(form));
      updateDirty(form);
    }
  }

  function prepareSubmit(form) {
    if (!form?.matches("form[data-wizard]")) return;
    trackBeforeUnload(form, false);
    form.dataset.wizardSubmitting = "1";
  }

  function discard(root) {
    const form = root.matches?.("form[data-wizard]") ? root : root.querySelector?.("form[data-wizard]");
    if (form) {
      trackBeforeUnload(form, false);
      delete form.dataset.wizardSubmitting;
      form.removeAttribute("data-calendar-unsaved");
    }
  }

  function restore(form) {
    if (!form?.matches("form[data-wizard]")) return;
    delete form.dataset.wizardSubmitting;
    updateDirty(form);
  }

  function focusDialogContent(content) {
    content.querySelector("input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled]), a[href]")?.focus();
  }

  function initializeDemoDialog() {
    const dialog = document.querySelector("[data-wizard-demo-dialog]");
    const content = dialog?.querySelector("[data-wizard-demo-content]");
    if (!dialog || !content) return;
    guardDialog(dialog);

    if (!demoOpenListenerAttached) {
      demoOpenListenerAttached = true;
      document.addEventListener("click", async (event) => {
        const opener = event.target.closest?.("[data-wizard-demo-open]");
        if (!opener) return;
        event.preventDefault();
        const currentDialog = document.querySelector("[data-wizard-demo-dialog]");
        const currentContent = currentDialog?.querySelector("[data-wizard-demo-content]");
        if (!currentDialog || !currentContent) return;
        try {
          const response = await fetch(opener.dataset.wizardDemoOpen, { credentials: "same-origin" });
          const body = await response.text();
          if (!response.ok) throw new Error(body || "見本を開けませんでした。");
          discard(currentContent);
          currentContent.innerHTML = body;
          currentDialog.showModal();
          initialize(currentContent);
          focusDialogContent(currentContent);
        } catch (error) {
          currentContent.textContent = error.message || "見本を開けませんでした。";
          if (!currentDialog.open) currentDialog.showModal();
        }
      });
    }

    if (demoSubmitDialogs.has(dialog)) return;
    demoSubmitDialogs.add(dialog);
    dialog.addEventListener("submit", async (event) => {
      const form = event.target;
      if (!form.matches?.("form[data-wizard][data-calendar-form]")) return;
      event.preventDefault();
      if (form.dataset.submitting === "1") return;
      form.dataset.submitting = "1";
      const submitter = event.submitter;
      if (submitter) submitter.disabled = true;
      try {
        const response = await fetch(form.action, {
          method: "POST",
          credentials: "same-origin",
          body: submissionData(form, submitter),
          headers: { Accept: "text/html" },
        });
        const body = await response.text();
        if (!response.ok && response.status !== 422) throw new Error(body || "入力を送信できませんでした。");
        discard(content);
        content.innerHTML = body;
        initialize(content);
        focusDialogContent(content);
      } catch (error) {
        delete form.dataset.submitting;
        restore(form);
        if (submitter) submitter.disabled = false;
        let message = form.querySelector("[data-wizard-demo-error]");
        if (!message) {
          message = document.createElement("section");
          message.className = "error-summary no-print";
          message.dataset.wizardDemoError = "";
          message.setAttribute("role", "alert");
          form.prepend(message);
        }
        message.textContent = error.message || "入力を送信できませんでした。";
      }
    });
  }

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches?.("form[data-wizard]")) return;
    prepareSubmit(form, event.submitter);
  }, true);

  window.addEventListener("pagehide", () => {
    for (const form of beforeUnloadForms) trackBeforeUnload(form, false);
  });

  window.FormWizard = {
    initialize,
    prepareSubmit,
    restore,
    snapshot: formSnapshot,
    formData: submissionData,
    isDirty: dirty,
    confirmClose,
    requestClose,
    guardDialog,
    discard,
    initializeDemoDialog,
  };

  initializeDemoDialog();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initialize());
  else initialize();
})();
