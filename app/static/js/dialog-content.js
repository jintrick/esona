// ポップアップの枠と内容の表示。画面固有の初期化は呼び出し側から渡す。
(() => {
  const attached = new WeakMap();

  function attach(element) {
    if (attached.has(element)) return attached.get(element);
    const content = element.querySelector(".dialog__content");
    const heading = element.querySelector("[data-dialog-title]");
    if (!content || !heading) throw new Error("ポップアップの枠が不完全です。");

    function requestClose() {
      if (!element.open) return;
      if (typeof element.requestClose === "function") {
        element.requestClose();
      } else {
        const event = new Event("cancel", { cancelable: true });
        if (element.dispatchEvent(event) && element.open) element.close();
      }
    }

    element.addEventListener("submit", (event) => {
      if (!event.target.matches?.('form[method="dialog"]')) return;
      event.preventDefault();
      requestClose();
    });
    element.addEventListener("click", (event) => {
      if (!event.target.closest?.("[data-dialog-close]")) return;
      event.preventDefault();
      requestClose();
    });

    function show({ title, content: nextContent, initialize, focus = true } = {}) {
      if (nextContent !== undefined) {
        if (typeof nextContent === "string") content.innerHTML = nextContent;
        else content.replaceChildren(nextContent);
      }
      const sourceHeading = content.querySelector(".page-title, .dialog__title");
      if (title !== undefined) heading.textContent = title;
      else if (sourceHeading) {
        heading.replaceChildren(...sourceHeading.childNodes);
        sourceHeading.remove();
      } else if (nextContent !== undefined) heading.replaceChildren();
      if (!element.open) element.showModal();
      content.scrollTop = 0;
      initialize?.(content);
      if (focus) {
        const target = content.querySelector("[autofocus]:not([disabled]), input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled]), a[href]");
        (target || element.querySelector('[type="submit"]'))?.focus();
      }
      return content;
    }

    function showError(message) {
      heading.replaceChildren();
      content.textContent = message;
      if (!element.open) element.showModal();
      element.querySelector('[type="submit"]')?.focus();
    }

    async function load(url, options = {}) {
      try {
        const response = await fetch(url, { credentials: "same-origin" });
        const body = await response.text();
        if (!response.ok) throw new Error(body || "画面を読み込めませんでした。");
        return show({ ...options, content: body });
      } catch (error) {
        showError(error.message || "画面を読み込めませんでした。");
        return null;
      }
    }

    const popup = { element, content, show, load, showError, requestClose, close: () => element.close() };
    attached.set(element, popup);
    return popup;
  }

  window.DialogContent = { attach };
})();
