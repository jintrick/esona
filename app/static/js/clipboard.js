(() => {
  if (document.documentElement.dataset.clipboardReady === "1") return;
  document.documentElement.dataset.clipboardReady = "1";

  function setStatus(status, message, kind) {
    if (!status) return;
    status.textContent = message;
    status.classList.remove("copy-panel__status--ok", "copy-panel__status--error");
    if (kind) status.classList.add(`copy-panel__status--${kind}`);
  }

  function copyWithExecCommand(text, container) {
    if (typeof document.execCommand !== "function") return false;
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.left = "-9999px";
    textarea.style.top = "0";
    textarea.style.opacity = "0";
    const previousFocus = document.activeElement;
    // Top-layer <dialog> makes elements outside it inert, so keep the temporary textarea inside the dialog when present.
    container.append(textarea);
    textarea.focus({ preventScroll: true });
    textarea.select();
    textarea.setSelectionRange(0, text.length);
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    } finally {
      textarea.remove();
      if (previousFocus && typeof previousFocus.focus === "function" && previousFocus.isConnected) {
        previousFocus.focus({ preventScroll: true });
      }
    }
    return copied;
  }

  function reportResult(status, copied) {
    if (copied) {
      setStatus(status, "コピーしました", "ok");
    } else {
      setStatus(status, "コピーできませんでした。連絡文を選択してコピーしてください。", "error");
    }
  }

  document.addEventListener("click", (event) => {
    const trigger = event.target?.closest?.("[data-copy-trigger]");
    if (!trigger || trigger.disabled) return;

    const panel = trigger.closest("[data-copy-panel]");
    const textElement = panel?.querySelector("[data-copy-text]");
    const status = panel?.querySelector("[data-copy-status]");
    const text = textElement?.textContent ?? "";
    const container = trigger.closest("dialog") || document.body;

    if (window.isSecureContext && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      navigator.clipboard.writeText(text).then(
        () => reportResult(status, true),
        () => reportResult(status, copyWithExecCommand(text, container)),
      );
      return;
    }

    reportResult(status, copyWithExecCommand(text, container));
  });
})();
