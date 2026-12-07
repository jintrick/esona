(() => {
  const initialized = new WeakSet();
  const guardedForms = new WeakSet();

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
    if (!form.hasAttribute("data-calendar-form")) setBeforeUnload(form, changed);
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
    discard,
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initialize());
  else initialize();
})();
