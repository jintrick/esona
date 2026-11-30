import { afterEach, describe, expect, it, vi } from "vitest";
import "../../app/static/js/clipboard.js";

function renderCopyPanel({ inDialog = false, text = "[入所連絡] SS\n[I D] 123" } = {}) {
  const html = `
    <section class="panel copy-panel" data-copy-panel>
      <div class="copy-panel__header">
        <h2 class="copy-panel__title">掲示板に貼る連絡文</h2>
        <div class="copy-panel__actions">
          <button type="button" class="btn btn--secondary" data-copy-trigger>連絡文をコピー</button>
          <span class="copy-panel__status" data-copy-status role="status"></span>
        </div>
      </div>
      <pre class="copy-panel__text" data-copy-text></pre>
    </section>`;
  if (inDialog) {
    document.body.innerHTML = `<dialog open>${html}</dialog>`;
  } else {
    document.body.innerHTML = html;
  }
  document.querySelector("[data-copy-text]").textContent = text;
}

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("clipboard copy", () => {
  it("copies via navigator.clipboard in a secure context and shows status", async () => {
    renderCopyPanel();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText } });

    document.querySelector("[data-copy-trigger]").click();

    await vi.waitFor(() =>
      expect(document.querySelector("[data-copy-status]").textContent).toBe("コピーしました"),
    );
    expect(writeText).toHaveBeenCalledWith("[入所連絡] SS\n[I D] 123");
    expect(document.querySelector("[data-copy-status]").classList.contains("copy-panel__status--ok")).toBe(true);
  });

  it("falls back to execCommand inside an open dialog when opened over http", () => {
    renderCopyPanel({ inDialog: true });
    vi.stubGlobal("isSecureContext", false);
    vi.stubGlobal("navigator", {});
    const dialog = document.querySelector("dialog");
    let copiedText = "";
    let copiedInDialog = false;
    document.execCommand = vi.fn((command) => {
      expect(command).toBe("copy");
      const active = document.activeElement;
      copiedInDialog = Boolean(active && dialog.contains(active));
      copiedText = active?.value ?? "";
      return true;
    });

    const trigger = document.querySelector("[data-copy-trigger]");
    trigger.focus();
    trigger.click();

    expect(document.execCommand).toHaveBeenCalledWith("copy");
    expect(copiedText).toBe("[入所連絡] SS\n[I D] 123");
    expect(copiedInDialog).toBe(true);
    expect(dialog.querySelector("textarea")).toBeNull();
    expect(document.querySelector("[data-copy-status]").textContent).toBe("コピーしました");
  });

  it("shows an error status when clipboard copy fails", () => {
    renderCopyPanel({ inDialog: true });
    vi.stubGlobal("isSecureContext", false);
    vi.stubGlobal("navigator", {});
    document.execCommand = vi.fn(() => false);

    document.querySelector("[data-copy-trigger]").click();

    const status = document.querySelector("[data-copy-status]");
    expect(status.textContent).toBe("コピーできませんでした。連絡文を選択してコピーしてください。");
    expect(status.classList.contains("copy-panel__status--error")).toBe(true);
  });
});
