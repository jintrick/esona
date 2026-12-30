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
          <button type="button" class="btn btn--secondary copy-trigger" data-copy-trigger data-copy-label="連絡文をクリップボードにコピー"><span class="copy-trigger__label">連絡文をクリップボードにコピー</span><span class="copy-trigger__measure" aria-hidden="true">✓ クリップボードにコピーしました</span></button>
          <span class="visually-hidden" data-copy-announcement role="status" aria-live="polite"></span>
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
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("clipboard copy", () => {
  it("copies the text of a copy_value output element", async () => {
    document.body.innerHTML = `
      <div class="copy-value" data-ui="copy_value" data-copy-panel>
        <label class="copy-value__field"><span>クレアチニンクリアランス（mL/min）</span><output data-copy-text>41.67mL/min</output></label>
        <button type="button" class="copy-trigger" data-copy-trigger data-copy-label="クリップボードにコピー"><span class="copy-trigger__label">クリップボードにコピー</span><span class="copy-trigger__measure" aria-hidden="true">✓ クリップボードにコピーしました</span></button>
        <span class="visually-hidden" data-copy-announcement role="status" aria-live="polite"></span>
      </div>`;
    window.CopyPanel.initialize();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText } });

    document.querySelector("[data-copy-trigger]").click();

    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith("41.67mL/min"));
    await vi.waitFor(() => expect(document.querySelector(".copy-trigger__label").textContent).toBe("✓ クリップボードにコピーしました"));
  });

  it("copies via navigator.clipboard in a secure context and announces success", async () => {
    renderCopyPanel();
    vi.useFakeTimers();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText } });

    document.querySelector("[data-copy-trigger]").click();

    await Promise.resolve();
    expect(document.querySelector(".copy-trigger__label").textContent).toBe("✓ クリップボードにコピーしました");
    expect(writeText).toHaveBeenCalledWith("[入所連絡] SS\n[I D] 123");
    await vi.advanceTimersByTimeAsync(100);
    expect(document.querySelector("[data-copy-announcement]").textContent).toContain("コピーしました");
    await vi.advanceTimersByTimeAsync(1899);
    expect(document.querySelector(".copy-trigger__label").textContent).toBe("✓ クリップボードにコピーしました");
    await vi.advanceTimersByTimeAsync(1);
    expect(document.querySelector(".copy-trigger__label").textContent).toBe("連絡文をクリップボードにコピー");
  });

  it("restarts the success period when the same button is pressed again", async () => {
    renderCopyPanel();
    vi.useFakeTimers();
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
    const trigger = document.querySelector("[data-copy-trigger]");

    trigger.click();
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(1500);
    trigger.click();
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(1999);
    expect(trigger.querySelector(".copy-trigger__label").textContent).toBe("✓ クリップボードにコピーしました");
    await vi.advanceTimersByTimeAsync(1);
    expect(trigger.querySelector(".copy-trigger__label").textContent).toBe("連絡文をクリップボードにコピー");
  });

  it("does not update a removed button when its success period expires", async () => {
    renderCopyPanel();
    vi.useFakeTimers();
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
    const trigger = document.querySelector("[data-copy-trigger]");

    trigger.click();
    await Promise.resolve();
    trigger.remove();
    await vi.advanceTimersByTimeAsync(2100);

    expect(document.querySelector("[data-copy-trigger]")).toBeNull();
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
    expect(document.querySelector(".copy-trigger__label").textContent).toBe("✓ クリップボードにコピーしました");
  });

  it("shows a warning toast on failure and closes it after a later success", async () => {
    renderCopyPanel({ inDialog: true });
    vi.stubGlobal("isSecureContext", false);
    vi.stubGlobal("navigator", {});
    document.execCommand = vi.fn(() => false);
    const toast = { show: vi.fn(), dismiss: vi.fn() };
    vi.stubGlobal("Toast", toast);

    document.querySelector("[data-copy-trigger]").click();

    expect(toast.show).toHaveBeenCalledWith(expect.objectContaining({ kind: "warning" }));
    expect(document.querySelector(".copy-trigger__label").textContent).toBe("連絡文をクリップボードにコピー");

    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
    document.querySelector("[data-copy-trigger]").click();
    await Promise.resolve();
    expect(toast.dismiss).toHaveBeenCalledWith("clipboard-copy-error");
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
    await vi.waitFor(() => expect(trigger.querySelector(".copy-trigger__label").textContent).toBe("✓ クリップボードにコピーしました"));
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
    await vi.waitFor(() => expect(trigger.querySelector(".copy-trigger__label").textContent).toBe("✓ クリップボードにコピーしました"));

    textarea.value = "もう一度編集した連絡文";
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    expect(trigger.querySelector(".copy-trigger__label").textContent).toBe("連絡文をクリップボードにコピー");

    vi.stubGlobal("isSecureContext", false);
    vi.stubGlobal("navigator", {});
    let copiedByExec = "";
    document.execCommand = vi.fn(() => {
      copiedByExec = document.activeElement?.value ?? "";
      return true;
    });
    trigger.click();
    expect(copiedByExec).toBe("もう一度編集した連絡文");
  });
});
