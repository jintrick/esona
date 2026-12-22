(() => {
  const forms = new WeakMap();
  const ignored = new Set(["_save_version", "_provenance_state", "_wizard_id", "_external_summary_id", "weekday", "floor", "resident", "version"]);

  function snapshot(form, defaults) {
    const values = [];
    for (const field of form.elements) {
      if (!field.name || field.disabled || (field.type === "hidden" && ignored.has(field.name)) || ["submit", "button", "reset", "image"].includes(field.type)) continue;
      if (field.type === "file") {
        if (!defaults && field.files?.length) values.push([field.name, Array.from(field.files, (file) => `${file.name}:${file.size}:${file.lastModified}`).join(",")]);
      } else if (field.type === "checkbox" || field.type === "radio") {
        if (defaults ? field.defaultChecked : field.checked) values.push([field.name, field.value]);
      } else if (field.tagName === "SELECT") {
        for (const option of field.options) {
          if (defaults ? option.defaultSelected : option.selected) values.push([field.name, option.value]);
        }
        if (defaults && !field.multiple && !Array.from(field.options).some((option) => option.defaultSelected) && field.options.length) {
          values.push([field.name, field.options[0].value]);
        }
      } else {
        values.push([field.name, defaults ? field.defaultValue : field.value]);
      }
    }
    return JSON.stringify(values);
  }

  function changed(form) {
    const state = forms.get(form);
    return !!state && (form.hasAttribute("data-wizard-persisted-dirty") || snapshot(form, false) !== state.baseline);
  }

  function update(form) {
    const state = forms.get(form);
    if (!state) return;
    const button = form.querySelector("[data-save-button]");
    const dirty = changed(form);
    const unsaved = state.isNew || state.retry || dirty || state.submitting || state.stale;
    form.toggleAttribute("data-calendar-unsaved", unsaved);
    if (!button) return;
    const unavailable = state.submitting || state.stale || !unsaved;
    button.textContent = state.submitting ? "保存中" : unavailable ? "保存済み" : state.label;
    button.disabled = unavailable && !state.submitting;
    button.setAttribute("aria-disabled", String(unavailable));
  }

  function initialize(root = document) {
    for (const form of root.querySelectorAll("form[data-save-form]")) {
      if (forms.has(form)) continue;
      const button = form.querySelector("[data-save-button]");
      forms.set(form, {
        baseline: snapshot(form, true),
        isNew: form.hasAttribute("data-save-new"),
        retry: form.hasAttribute("data-save-error"),
        submitting: false,
        stale: false,
        label: button?.textContent.trim() || "保存する",
      });
      form.addEventListener("input", () => update(form));
      form.addEventListener("change", () => update(form));
      form.addEventListener("reset", () => setTimeout(() => update(form), 0));
      update(form);
    }
  }

  function start(form, submitter) {
    const state = forms.get(form);
    if (!state) return true;
    const saving = submitter?.matches("[data-save-button]") || (!submitter && !!form.querySelector("[data-save-button]"));
    if (state.submitting || state.stale || (saving && !state.isNew && !state.retry && !changed(form))) return false;
    if (saving) {
      state.submitting = true;
      update(form);
    }
    return true;
  }

  function restore(form, { retry = false, stale = false } = {}) {
    const state = forms.get(form);
    if (!state) return;
    state.submitting = false;
    state.retry ||= retry;
    state.stale = stale;
    update(form);
  }

  function allowOutput(form) {
    if (!form || !forms.has(form)) return true;
    update(form);
    if (!form.hasAttribute("data-calendar-unsaved")) return true;
    window.Toast.show({ kind: "warning", text: "保存していない内容があります。保存してから操作してください。", id: "save-before-output" });
    return false;
  }

  function announce(root = document) {
    const status = root.querySelector("[data-save-status]");
    if (!status) return;
    status.textContent = "";
    setTimeout(() => { status.textContent = "保存済み"; }, 0);
  }

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches?.("form[data-save-form]") || form.hasAttribute("data-calendar-form")) return;
    if (!start(form, event.submitter)) event.preventDefault();
  }, true);
  window.addEventListener("pageshow", () => {
    initialize();
    for (const form of document.querySelectorAll("form[data-save-form]")) restore(form);
  });
  window.addEventListener("pagehide", () => {
    for (const status of document.querySelectorAll("[data-save-status]")) status.textContent = "";
  });
  window.SaveForm = { initialize, changed, update, start, restore, allowOutput, announce };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initialize());
  else initialize();
  if (window.location.hash === "#saved") {
    history.replaceState(history.state, "", window.location.pathname + window.location.search);
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => announce());
    else announce();
  }
})();
