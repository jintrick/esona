import { beforeEach, describe, expect, it, vi } from "vitest";

describe("style guide message examples", () => {
  beforeEach(() => {
    document.body.innerHTML = [
      '<div class="field-group">',
      '<div class="field-label">見本の入力欄</div>',
      '<div class="form-field" data-key="sg_live"><input></div>',
      '</div>',
      '<button data-demo="warning">警告を出す</button>',
      '<button data-demo="error">誤りを出す</button>',
      '<button data-demo="clear">消す</button>',
    ].join("");
  });

  it("shows and clears warning and error messages for the selected field", async () => {
    vi.resetModules();
    await import("../../app/static/js/form-messages.js");
    await import("../../app/static/js/styleguide.js");

    const field = document.querySelector('[data-key="sg_live"]');
    const messages = () => field.closest(".field-group").querySelectorAll(".msg");

    document.querySelector('[data-demo="warning"]').click();
    expect(messages()).toHaveLength(1);
    expect(messages()[0].getAttribute("role")).toBe("status");
    expect(messages()[0].textContent).toContain("警告の例です。保存はできます。");

    document.querySelector('[data-demo="error"]').click();
    expect(messages()).toHaveLength(1);
    expect(messages()[0].getAttribute("role")).toBe("alert");
    expect(messages()[0].textContent).toContain("誤りの例です。このままでは保存できません。");

    document.querySelector('[data-demo="clear"]').click();
    expect(messages()).toHaveLength(0);
  });
});

describe("style guide toast examples", () => {
  it("repeats one toast and shows another one inside the sample dialog", async () => {
    document.body.innerHTML = [
      '<button data-toast-demo="repeat">同じ通知を繰り返す</button>',
      '<button data-toast-demo="dialog">ダイアログの中で出す</button>',
      '<dialog data-toast-demo-dialog><button data-toast-demo="in-dialog">出す</button></dialog>',
    ].join("");
    const dialog = document.querySelector("dialog");
    dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
    delete window.Toast;
    vi.resetModules();
    await import("../../app/static/js/wizard.js");
    await import("../../app/static/js/toast.js");
    await import("../../app/static/js/styleguide.js");

    const repeat = document.querySelector('[data-toast-demo="repeat"]');
    repeat.click();
    repeat.click();
    expect(document.querySelectorAll(".toast")).toHaveLength(1);
    expect(document.querySelector(".toast").dataset.toastCount).toBe("2");

    document.querySelector('[data-toast-demo="dialog"]').click();
    document.querySelector('[data-toast-demo="in-dialog"]').click();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelectorAll(".toast")).toHaveLength(2);
  });
});
