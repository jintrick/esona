(() => {
  const initializedForms = new WeakSet();
  const guardedDialogs = new WeakSet();
  const beforeUnloadForms = new Set();
  let beforeUnloadAttached = false;
  let demoOpenListenerAttached = false;

  function isDirty(form) {
    return window.SaveForm?.changed(form) || false;
  }

  function onBeforeUnload(event) {
    for (const form of beforeUnloadForms) {
      if (!form.isConnected || !isDirty(form) || form.dataset.wizardSubmitting === "1") continue;
      event.preventDefault();
      event.returnValue = "";
      return;
    }
  }

  function trackBeforeUnload(form, shouldTrack) {
    if (shouldTrack) {
      beforeUnloadForms.add(form);
      if (!beforeUnloadAttached) {
        window.addEventListener("beforeunload", onBeforeUnload);
        beforeUnloadAttached = true;
      }
    } else {
      beforeUnloadForms.delete(form);
      if (beforeUnloadAttached && beforeUnloadForms.size === 0) {
        window.removeEventListener("beforeunload", onBeforeUnload);
        beforeUnloadAttached = false;
      }
    }
  }

  function updateDirty(form) {
    const changed = isDirty(form);
    window.SaveForm?.update(form);
    trackBeforeUnload(form, changed);
  }

  function confirmClose(form) {
    return !form || !isDirty(form) || window.confirm("入力した答えは保存されず失われます。閉じますか？");
  }

  function requestClose(dialog) {
    if (!dialog?.open) return false;
    if (typeof dialog.requestClose === "function") {
      dialog.requestClose();
      return true;
    }
    const event = new Event("cancel", { cancelable: true });
    dialog.dispatchEvent(event);
    if (!event.defaultPrevented && dialog.open) dialog.close();
    return !event.defaultPrevented;
  }

  function guardDialog(dialog) {
    if (!dialog || guardedDialogs.has(dialog)) return;
    guardedDialogs.add(dialog);
    dialog.addEventListener("cancel", (event) => {
      const returnFocus = document.activeElement;
      const form = dialog.querySelector("form[data-wizard]");
      if (confirmClose(form)) return;
      event.preventDefault();
      if (returnFocus?.isConnected && typeof returnFocus.focus === "function") {
        returnFocus.focus({ preventScroll: true });
      }
    });
    dialog.addEventListener("click", (event) => {
      const closeButton = event.target.closest?.("[data-dialog-close]");
      if (!closeButton || !dialog.contains(closeButton)) return;
      event.preventDefault();
      requestClose(dialog);
    });
    dialog.addEventListener("submit", (event) => {
      if (!event.target.matches?.('form[method="dialog"]')) return;
      event.preventDefault();
      requestClose(dialog);
    });
  }

  function focusContent(content) {
    content.querySelector("input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled]), a[href]")?.focus();
  }

  function initialize(root = document) {
    for (const form of root.querySelectorAll("form[data-wizard]")) {
      if (initializedForms.has(form)) continue;
      initializedForms.add(form);
      window.SaveForm?.initialize(root);
      form.addEventListener("input", () => updateDirty(form));
      form.addEventListener("change", () => updateDirty(form));
      updateDirty(form);
    }
    for (const dialog of root.querySelectorAll("dialog")) {
      if (dialog.querySelector("form[data-wizard]")) guardDialog(dialog);
    }
  }

  function prepareSubmit(form) {
    if (!form?.matches("form[data-wizard]")) return;
    trackBeforeUnload(form, false);
    form.dataset.wizardSubmitting = "1";
  }

  function restore(form) {
    if (!form?.matches("form[data-wizard]")) return;
    delete form.dataset.wizardSubmitting;
    for (const button of form.querySelectorAll('button[type="submit"]:not([data-save-button])')) button.disabled = false;
    updateDirty(form);
    window.SaveForm?.restore(form, { retry: true });
  }

  // 見本も、帳票のポップアップと同じく DialogContent で開く（見出しの行へ移す・初期化・閉じる操作の確認）。
  function renderDemoResponse(dialog, content, html) {
    window.DialogContent.show(dialog, content, html);
    focusContent(content);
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
          const html = await response.text();
          if (!response.ok) throw new Error(html || "見本を開けませんでした。");
          renderDemoResponse(currentDialog, currentContent, html);
        } catch (error) {
          currentContent.textContent = error.message || "見本を開けませんでした。";
          if (!currentDialog.open) currentDialog.showModal();
        }
      });
    }

    dialog.addEventListener("submit", async (event) => {
      const form = event.target;
      if (!form.matches?.("form[data-wizard][data-calendar-form]")) return;
      event.preventDefault();
      if (form.dataset.submitting === "1") return;
      const submitter = event.submitter;
      const formData = submitter ? new FormData(form, submitter) : new FormData(form);
      form.dataset.submitting = "1";
      prepareSubmit(form);
      for (const button of form.querySelectorAll('button[type="submit"]')) button.disabled = true;
      try {
        const response = await fetch(form.action, {
          method: "POST",
          credentials: "same-origin",
          body: formData,
          headers: { Accept: "application/json" },
        });
        const body = await response.text();
        if (response.status === 422 || window.DialogContent?.isSaveConflict(response)) {
          delete form.dataset.submitting;
          renderDemoResponse(dialog, content, body);
          return;
        }
        if (!response.ok) throw new Error(body || "入力を送信できませんでした。");
        if ((response.headers.get("content-type") || "").includes("application/json")) {
          const result = JSON.parse(body);
          if (result.next_url) {
            const nextResponse = await fetch(result.next_url, { credentials: "same-origin" });
            const nextBody = await nextResponse.text();
            if (!nextResponse.ok) throw new Error(nextBody || "次の入力ページを開けませんでした。");
            renderDemoResponse(dialog, content, nextBody);
            return;
          }
        }
        renderDemoResponse(dialog, content, body);
      } catch (error) {
        delete form.dataset.submitting;
        restore(form);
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
    if (!event.defaultPrevented && event.target.matches?.("form[data-wizard]")) prepareSubmit(event.target);
  }, true);

  window.addEventListener("pagehide", () => {
    for (const form of beforeUnloadForms) trackBeforeUnload(form, false);
  });
  window.addEventListener("pageshow", () => {
    for (const form of document.querySelectorAll("form[data-wizard]")) {
      delete form.dataset.wizardSubmitting;
      updateDirty(form);
    }
  });

  window.FormWizard = { initialize, prepareSubmit, restore, isDirty, confirmClose, requestClose, guardDialog };
  initializeDemoDialog();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initialize());
  else initialize();
})();
