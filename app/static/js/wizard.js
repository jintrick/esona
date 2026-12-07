(() => {
  const initialized = new WeakSet();
  const guardedForms = new WeakSet();
  const initializedDemoDialogs = new WeakSet();
  const lastDialogFocus = new WeakMap();

  document.addEventListener("focusin", (event) => {
    const dialog = event.target.closest?.("dialog");
    if (!dialog || event.target.closest?.('[data-dialog-close], form[method="dialog"]')) return;
    lastDialogFocus.set(dialog, event.target);
  }, true);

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

  function writePageAnswers(form) {
    const valuesInput = form.elements.namedItem("_wizard_values");
    if (!valuesInput) return;
    const values = parseJson(valuesInput, {});
    const page = currentPage(form);
    if (!page) return;

    for (const field of page.querySelectorAll(".form-field[data-key]")) {
      const key = field.dataset.key;
      const kind = field.dataset.kind;
      const controls = Array.from(field.querySelectorAll("input[name], select[name], textarea[name]"));
      if (controls.length === 0 || controls.every((control) => control.disabled)) continue;

      const timeToggle = controls.find((control) => control.hasAttribute("data-time-toggle"));
      if (timeToggle) {
        delete values[key];
        delete values[`${key}_enabled`];
        if (timeToggle.checked) {
          values[key] = controls.find((control) => control.name === key)?.value || "";
          values[`${key}_enabled`] = "1";
        }
      } else if (kind === "multi") {
        values[key] = controls.filter((control) => control.type === "checkbox" && control.checked)
          .map((control) => control.value);
      } else if (kind === "check") {
        delete values[key];
        if (controls.some((control) => control.type === "checkbox" && control.checked)) values[key] = "1";
      } else {
        const selected = controls.find((control) =>
          (control.type !== "radio" && control.type !== "checkbox") || control.checked);
        if (!selected) {
          delete values[key];
        } else if (selected.value === "") {
          delete values[key];
        } else {
          values[key] = selected.value;
        }
        const custom = controls.find((control) => control.name === `${key}_custom`);
        if (custom) {
          delete values[`${key}_custom`];
          if (values[key] === "__custom__") values[`${key}_custom`] = custom.value;
        }
      }
    }
    valuesInput.value = JSON.stringify(values);
  }

  function formSnapshot(form, useBaseline = false) {
    const page = currentPage(form);
    const pageNames = new Set(Array.from(page?.querySelectorAll("[name]") || [])
      .map((control) => control.name));
    const excluded = new Set([
      "_wizard_action", "_wizard_page", "_wizard_old_path", "_wizard_baseline", "_wizard_values",
    ]);
    const entries = Array.from(new FormData(form).entries())
      .filter(([key]) => !excluded.has(key) && !pageNames.has(key));
    const stateInput = form.elements.namedItem(useBaseline ? "_wizard_baseline" : "_wizard_values");
    entries.push(["_wizard_values", JSON.stringify(stable(parseJson(stateInput, {})))]);
    return new URLSearchParams(entries).toString();
  }

  function dirty(form) {
    return formSnapshot(form) !== formSnapshot(form, true);
  }

  function confirmClose(form) {
    const dialog = form?.closest("dialog");
    const previousFocus = (dialog && lastDialogFocus.get(dialog)) || document.activeElement;
    if (form && dirty(form) && !window.confirm("入力した答えは保存されず失われます。閉じますか？")) {
      if (previousFocus?.isConnected && typeof previousFocus.focus === "function") {
        previousFocus.focus({ preventScroll: true });
      }
      return false;
    }
    if (form) discard(form);
    return true;
  }

  function setBeforeUnload(form, shouldGuard) {
    if (shouldGuard && !guardedForms.has(form)) {
      form._wizardBeforeUnload = (event) => {
        event.preventDefault();
        event.returnValue = "";
      };
      window.addEventListener("beforeunload", form._wizardBeforeUnload);
      guardedForms.add(form);
    } else if (!shouldGuard && guardedForms.has(form)) {
      window.removeEventListener("beforeunload", form._wizardBeforeUnload);
      delete form._wizardBeforeUnload;
      guardedForms.delete(form);
    }
  }

  function updateDirty(form) {
    const changed = dirty(form);
    form.toggleAttribute("data-calendar-unsaved", changed);
    setBeforeUnload(form, changed);
  }

  function initialize(root = document) {
    for (const form of root.querySelectorAll("form[data-wizard]")) {
      if (initialized.has(form)) continue;
      initialized.add(form);
      form.addEventListener("input", () => {
        writePageAnswers(form);
        updateDirty(form);
      });
      form.addEventListener("change", () => {
        writePageAnswers(form);
        updateDirty(form);
      });
      form.addEventListener("click", (event) => {
        const link = event.target.closest?.("[data-wizard-error-page]");
        if (!link) return;
        event.preventDefault();
        const submitter = document.createElement("button");
        submitter.type = "submit";
        submitter.hidden = true;
        submitter.dataset.wizardAction = "change";
        submitter.dataset.wizardPage = link.dataset.wizardErrorPage;
        form.append(submitter);
        form.requestSubmit(submitter);
        submitter.remove();
      });
      updateDirty(form);
    }
  }

  function prepareSubmit(form, submitter) {
    if (!form?.matches("form[data-wizard]")) return;
    writePageAnswers(form);
    const actionInput = form.elements.namedItem("_wizard_action");
    const pageInput = form.elements.namedItem("_wizard_page");
    if (actionInput && submitter?.dataset.wizardAction) actionInput.value = submitter.dataset.wizardAction;
    if (pageInput && submitter?.dataset.wizardPage) pageInput.value = submitter.dataset.wizardPage;
    updateDirty(form);
    setBeforeUnload(form, false);
    form.dataset.wizardSubmitting = "1";
  }

  function discard(root) {
    const form = root.matches?.("form[data-wizard]") ? root : root.querySelector?.("form[data-wizard]");
    if (form) setBeforeUnload(form, false);
  }

  function restore(form) {
    if (!form?.matches("form[data-wizard]")) return;
    delete form.dataset.wizardSubmitting;
    updateDirty(form);
  }

  function focusDialogContent(content) {
    content.querySelector("input:not([type=hidden]), select, textarea, button, a[href]")?.focus();
  }

  function initializeDemoDialog() {
    const dialog = document.querySelector("[data-wizard-demo-dialog]");
    const content = dialog?.querySelector("[data-wizard-demo-content]");
    if (!dialog || !content || initializedDemoDialogs.has(dialog)) return;
    initializedDemoDialogs.add(dialog);

    function close() {
      const form = content.querySelector("form[data-wizard]");
      if (!confirmClose(form)) return;
      discard(content);
      dialog.close();
    }

    document.addEventListener("click", async (event) => {
      const opener = event.target.closest?.("[data-wizard-demo-open]");
      if (opener) {
        event.preventDefault();
        try {
          const response = await fetch(opener.dataset.wizardDemoOpen, { credentials: "same-origin" });
          const body = await response.text();
          if (!response.ok) throw new Error(body || "見本を開けませんでした。");
          discard(content);
          content.innerHTML = body;
          dialog.showModal();
          initialize(content);
          focusDialogContent(content);
        } catch (error) {
          content.textContent = error.message || "見本を開けませんでした。";
          if (!dialog.open) dialog.showModal();
        }
        return;
      }
      if (dialog.contains(event.target) && event.target.closest?.("[data-dialog-close]")) {
        event.preventDefault();
        close();
      }
    });

    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      close();
    });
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
          body: new FormData(form),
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
    for (const form of document.querySelectorAll("form[data-wizard]")) setBeforeUnload(form, false);
  });

  window.FormWizard = {
    initialize,
    prepareSubmit,
    restore,
    snapshot: formSnapshot,
    isDirty: dirty,
    confirmClose,
    discard,
    initializeDemoDialog,
  };

  initializeDemoDialog();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initialize());
  else initialize();
})();
