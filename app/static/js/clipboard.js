(() => {
  function countMessageBytes(text) {
    // 以前のアプリ（StrConv/vbFromUnicode）は CP932 外の文字を "?"（1バイト）として数えるが、本関数はコードポイント単位で 2 バイトとして数える。
    const normalized = String(text ?? "").replace(/\r\n|\r|\n/g, "\r\n");
    let bytes = 0;
    for (const ch of normalized) {
      if (ch === " ") {
        bytes += 2;
        continue;
      }
      const code = ch.codePointAt(0);
      const isSingleByte = code <= 0x7f || (code >= 0xff61 && code <= 0xff9f) || code === 0x00a5 || code === 0x203e;
      bytes += isSingleByte ? 1 : 2;
    }
    return bytes;
  }

  function readCopyText(textElement) {
    if (!textElement) return "";
    return "value" in textElement ? String(textElement.value ?? "") : String(textElement.textContent ?? "");
  }

  function updateByteCount(panel) {
    if (!panel) return;
    const textElement = panel.querySelector("[data-copy-text]");
    const bytesElement = panel.querySelector("[data-copy-bytes]");
    if (!textElement || !bytesElement) return;
    const limit = Number(textElement.dataset.copyByteLimit);
    if (!Number.isFinite(limit) || limit <= 0) return;
    const bytes = countMessageBytes(readCopyText(textElement));
    const over = bytes >= limit;
    textElement.classList.toggle("copy-panel__text--over-limit", over);
    bytesElement.classList.toggle("copy-panel__bytes--over-limit", over);
    bytesElement.textContent = over ? `${bytes}Byte（${limit}Byte以上）` : `${bytes}Byte`;
  }

  function initialize(root = document) {
    for (const panel of root.querySelectorAll("[data-copy-panel]")) {
      updateByteCount(panel);
    }
  }

  window.CopyPanel = { initialize, countMessageBytes };

  if (document.documentElement.dataset.clipboardReady === "1") return;
  document.documentElement.dataset.clipboardReady = "1";

  const successTimers = new WeakMap();
  const generations = new WeakMap();
  const ANNOUNCE_DELAY_MS = 100;
  const SUCCESS_DURATION_MS = 2000;
  const COPY_ERROR = "クリップボードにコピーできませんでした。内容を選択してクリップボードにコピーしてください。";

  function resetButton(trigger) {
    generations.set(trigger, (generations.get(trigger) || 0) + 1);
    clearTimeout(successTimers.get(trigger));
    successTimers.delete(trigger);
    const label = trigger.querySelector(".copy-trigger__label");
    if (label) label.textContent = trigger.dataset.copyLabel || "";
    const announcement = trigger.parentElement?.querySelector("[data-copy-announcement]");
    if (announcement) {
      clearTimeout(announcement._copyTimer);
      announcement._copyTimer = undefined;
      announcement.textContent = "";
    }
  }

  function announce(trigger, text) {
    const announcement = trigger.parentElement?.querySelector("[data-copy-announcement]");
    if (!announcement) return;
    clearTimeout(announcement._copyTimer);
    announcement.textContent = "";
    announcement._copyTimer = setTimeout(() => {
      if (trigger.isConnected) announcement.textContent = text;
      announcement._copyTimer = undefined;
    }, ANNOUNCE_DELAY_MS);
  }

  function showSuccess(trigger) {
    clearTimeout(successTimers.get(trigger));
    const label = trigger.querySelector(".copy-trigger__label");
    if (label) label.textContent = "✓ クリップボードにコピーしました";
    announce(trigger, "✓ クリップボードにコピーしました");
    successTimers.set(trigger, setTimeout(() => {
      if (trigger.isConnected) {
        const label = trigger.querySelector(".copy-trigger__label");
        if (label) label.textContent = trigger.dataset.copyLabel || "";
      }
      successTimers.delete(trigger);
    }, SUCCESS_DURATION_MS));
  }

  function reportResult(trigger, copied) {
    if (copied) {
      window.Toast?.dismiss?.("clipboard-copy-error");
      showSuccess(trigger);
    } else {
      resetButton(trigger);
      window.Toast?.show?.({ kind: "warning", id: "clipboard-copy-error", text: COPY_ERROR });
    }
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

  document.addEventListener("input", (event) => {
    const textElement = event.target?.closest?.("[data-copy-text]");
    if (!textElement) return;
    updateByteCount(textElement.closest("[data-copy-panel]"));
    for (const trigger of textElement.closest("[data-copy-panel]")?.querySelectorAll("[data-copy-trigger]") || []) resetButton(trigger);
  });

  document.addEventListener("change", (event) => {
    for (const trigger of event.target?.querySelectorAll?.("[data-copy-trigger]") || []) resetButton(trigger);
  });

  document.addEventListener("click", (event) => {
    const trigger = event.target?.closest?.("[data-copy-trigger]");
    if (!trigger || trigger.disabled) return;

    const panel = trigger.closest("[data-copy-panel]");
    const form = panel?.closest("[data-print-form]")?.querySelector("form[data-save-form]")
      || trigger.closest("dialog")?.querySelector("form[data-save-form]");
    if (window.SaveForm && !window.SaveForm.allowOutput(form)) return;
    const textElement = panel?.querySelector("[data-copy-text]");
    const generation = (generations.get(trigger) || 0) + 1;
    generations.set(trigger, generation);
    const text = readCopyText(textElement);
    const container = trigger.closest("dialog") || document.body;

    if (window.isSecureContext && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      navigator.clipboard.writeText(text).then(
        () => { if (trigger.isConnected && generations.get(trigger) === generation) reportResult(trigger, true); },
        () => { if (trigger.isConnected && generations.get(trigger) === generation) reportResult(trigger, copyWithExecCommand(text, container)); },
      );
      return;
    }

    if (trigger.isConnected && generations.get(trigger) === generation) reportResult(trigger, copyWithExecCommand(text, container));
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => initialize(document));
  } else {
    initialize(document);
  }
})();
