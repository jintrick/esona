import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

async function popupFixture() {
  document.body.innerHTML = `
    <dialog><form method="dialog"><h2 data-dialog-title></h2><button type="submit">閉じる</button></form>
      <div class="dialog__content"></div>
    </dialog>`;
  const dialog = document.querySelector("dialog");
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  vi.resetModules();
  await import("../../app/static/js/dialog-content.js");
  return window.DialogContent.attach(dialog);
}

describe("popup", () => {
  it("displays local content, then replaces it with fetched content in the same open dialog", async () => {
    const popup = await popupFixture();
    const fragment = document.createDocumentFragment();
    const input = document.createElement("input");
    fragment.append(input);
    popup.show({ title: "手元", content: fragment });
    expect(popup.element.open).toBe(true);
    expect(document.activeElement).toBe(input);
    expect(popup.element.querySelector("[data-dialog-title]").textContent).toBe("手元");

    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: true, text: async () => '<h2 class="dialog__title">取得した題</h2><input type="hidden"><input name="answer">',
    }));
    let initialized;
    const result = await popup.load("/fragment", { initialize: (root) => { initialized = root; } });
    expect(result).toBe(popup.content);
    expect(initialized).toBe(popup.content);
    expect(popup.element.open).toBe(true);
    expect(input.isConnected).toBe(false);
    expect(popup.element.querySelector("[data-dialog-title]").textContent).toBe("取得した題");
    expect(document.activeElement).toBe(popup.content.querySelector('[name="answer"]'));
  });

  it("respects a cancelled close request and allows the caller to close directly", async () => {
    const popup = await popupFixture();
    popup.show({ title: "入力", content: '<input value="残す">' });
    popup.element.addEventListener("cancel", (event) => event.preventDefault());
    popup.element.querySelector('button[type="submit"]').click();
    expect(popup.element.open).toBe(true);
    expect(popup.content.querySelector("input").value).toBe("残す");
    popup.close();
    expect(popup.element.open).toBe(false);
  });

  it("shows a failed request in the popup and permits closing", async () => {
    const popup = await popupFixture();
    const address = window.location.href;
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("接続エラー")));
    expect(await popup.load("/fragment")).toBeNull();
    expect(popup.element.open).toBe(true);
    expect(popup.content.textContent).toContain("接続エラー");
    expect(window.location.href).toBe(address);
    popup.element.querySelector('button[type="submit"]').click();
    expect(popup.element.open).toBe(false);
  });
});
