import { afterEach, describe, expect, it, vi } from "vitest";
import "../../app/static/js/clipboard.js";

function renderCopyPanel({ inDialog = false, text = "[入所連絡] SS\n[I D] 123", byteLimit = 400 } = {}) {
  const limitAttr = byteLimit === null ? "" : ` data-copy-byte-limit="${byteLimit}"`;
  const footer = byteLimit === null
    ? ""
    : '<div class="copy-panel__footer"><span class="copy-panel__bytes" data-copy-bytes></span></div>';
  const html = `
    <section class="panel copy-panel" data-copy-panel>
      <div class="copy-panel__header">
        <h2 class="copy-panel__title">掲示板に貼る連絡文</h2>
        <div class="copy-panel__actions">
          <button type="button" class="btn btn--secondary" data-copy-trigger>連絡文をクリップボードにコピー</button>
          <span class="copy-panel__status" data-copy-status role="status"></span>
        </div>
      </div>
      <textarea class="input input--paragraph copy-panel__text" data-copy-text rows="10"${limitAttr}></textarea>
      ${footer}
    </section>`;
  if (inDialog) {
    document.body.innerHTML = `<dialog open>${html}</dialog>`;
  } else {
    document.body.innerHTML = html;
  }
  const textarea = document.querySelector("[data-copy-text]");
  textarea.value = text;
  window.CopyPanel.initialize();
}

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("clipboard copy", () => {
  it("copies the text of a copy_value output element", async () => {
    document.body.innerHTML = `
      <div class="copy-value" data-ui="copy_value" data-copy-panel>
        <label class="copy-value__field"><span>クレアチニンクリアランス（mL/min）</span><output data-copy-text>41.67mL/min</output></label>
        <button type="button" data-copy-trigger>クリップボードにコピー</button>
        <span class="copy-panel__status" data-copy-status role="status"></span>
      </div>`;
    window.CopyPanel.initialize();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText } });

    document.querySelector("[data-copy-trigger]").click();

    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith("41.67mL/min"));
    await vi.waitFor(() =>
      expect(document.querySelector("[data-copy-status]").classList.contains("copy-panel__status--ok")).toBe(true),
    );
  });

  it("copies via navigator.clipboard in a secure context and shows status", async () => {
    renderCopyPanel();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText } });

    document.querySelector("[data-copy-trigger]").click();

    await vi.waitFor(() =>
      expect(document.querySelector("[data-copy-status]").textContent.trim().length).toBeGreaterThan(0),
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
    expect(dialog.querySelectorAll("textarea")).toHaveLength(1);
    expect(document.querySelector("[data-copy-status]").textContent.trim().length).toBeGreaterThan(0);
    expect(document.querySelector("[data-copy-status]").classList.contains("copy-panel__status--ok")).toBe(true);
  });

  it("shows an error status when clipboard copy fails", () => {
    renderCopyPanel({ inDialog: true });
    vi.stubGlobal("isSecureContext", false);
    vi.stubGlobal("navigator", {});
    document.execCommand = vi.fn(() => false);

    document.querySelector("[data-copy-trigger]").click();

    const status = document.querySelector("[data-copy-status]");
    expect(status.textContent.trim().length).toBeGreaterThan(0);
    expect(status.classList.contains("copy-panel__status--error")).toBe(true);
  });

  it("counts Shift_JIS bytes with 2-byte spaces and line breaks and updates on input", () => {
    renderCopyPanel({ text: "Aあｱ \n" });
    const textarea = document.querySelector("[data-copy-text]");
    const bytes = document.querySelector("[data-copy-bytes]");

    // A(1) + あ(2) + ｱ(1) + 半角スペース(2) + 改行(2) = 8Byte
    expect(bytes.textContent).toBe("8Byte");

    textarea.value = "Aあｱ \r\nB";
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    expect(bytes.textContent).toBe("9Byte");

    textarea.value = "A";
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    expect(bytes.textContent).toBe("1Byte");
  });

  it("toggles the over-limit state at 400 bytes without disabling copy", async () => {
    renderCopyPanel({ text: "a".repeat(399) });
    const textarea = document.querySelector("[data-copy-text]");
    const bytes = document.querySelector("[data-copy-bytes]");
    const trigger = document.querySelector("[data-copy-trigger]");
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText } });

    expect(bytes.textContent).toBe("399Byte");
    expect(textarea.classList.contains("copy-panel__text--over-limit")).toBe(false);

    textarea.value = "a".repeat(400);
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    expect(bytes.textContent).toBe("400Byte（400Byte以上）");
    expect(textarea.classList.contains("copy-panel__text--over-limit")).toBe(true);
    expect(trigger.disabled).toBe(false);

    trigger.click();
    await vi.waitFor(() =>
      expect(document.querySelector("[data-copy-status]").classList.contains("copy-panel__status--ok")).toBe(true),
    );
    expect(document.querySelector("[data-copy-status]").textContent.trim().length).toBeGreaterThan(0);
    expect(writeText).toHaveBeenCalledWith("a".repeat(400));

    textarea.value = "a".repeat(399);
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    expect(bytes.textContent).toBe("399Byte");
    expect(textarea.classList.contains("copy-panel__text--over-limit")).toBe(false);
  });

  it("copies edited text over both https and http", async () => {
    renderCopyPanel({ inDialog: true, text: "元の連絡文" });
    const textarea = document.querySelector("[data-copy-text]");
    const trigger = document.querySelector("[data-copy-trigger]");
    textarea.value = "編集後の連絡文";
    textarea.dispatchEvent(new Event("input", { bubbles: true }));

    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    trigger.click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith("編集後の連絡文"));

    vi.stubGlobal("isSecureContext", false);
    vi.stubGlobal("navigator", {});
    let copiedByExec = "";
    document.execCommand = vi.fn(() => {
      copiedByExec = document.activeElement?.value ?? "";
      return true;
    });
    trigger.click();
    expect(copiedByExec).toBe("編集後の連絡文");
  });
});
