import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(async () => {
  vi.useFakeTimers();
  document.body.innerHTML = `
    <input id="outside">
    <dialog><input id="inside"></dialog>`;
  delete window.Toast;
  vi.resetModules();
  await import("../../app/static/js/toast.js");
});

afterEach(() => {
  vi.useRealTimers();
});

const toasts = () => document.querySelectorAll(".toast");
const textOf = (toast) => toast.querySelector(".toast__text").textContent;
const warn = (text, id) => window.Toast.show({ kind: "warning", text, id });
const openDialog = () => {
  const dialog = document.querySelector("dialog");
  dialog.setAttribute("open", "");
  return dialog;
};

describe("Toast", () => {
  it("shows a warning as text in a status region without moving focus", () => {
    const input = document.querySelector("#outside");
    input.focus();

    warn("<b>注意</b>", "a");
    vi.advanceTimersByTime(100);

    expect(toasts()).toHaveLength(1);
    const [toast] = toasts();
    expect(toast.classList.contains("toast--warning")).toBe(true);
    expect(toast.querySelector(".toast__text").getAttribute("role")).toBe("status");
    expect(textOf(toast)).toBe("<b>注意</b>");
    expect(toast.querySelector("b")).toBeNull();
    const icon = toast.querySelector(".toast__icon");
    expect(icon.textContent.trim()).not.toBe("");
    expect(icon.getAttribute("aria-hidden")).toBe("true");
    expect(document.querySelector(".toast-region").parentElement).toBe(document.body);
    expect(document.activeElement).toBe(input);
  });

  it("keeps one toast for the same id, shows the repeat count and announces the text again", () => {
    warn("同じ警告", "a");
    vi.advanceTimersByTime(100);
    warn("同じ警告", "a");

    expect(toasts()).toHaveLength(1);
    const [toast] = toasts();
    expect(toast.querySelector(".toast__count").hidden).toBe(false);
    expect(toast.querySelector(".toast__count").textContent).toContain("2");
    expect(textOf(toast)).toBe("");
    vi.advanceTimersByTime(100);
    expect(textOf(toast)).toBe("同じ警告");
  });

  it("replaces the text and restarts the count when the same id carries a new text", () => {
    warn("古い文言", "a");
    warn("古い文言", "a");
    warn("新しい文言", "a");
    vi.advanceTimersByTime(100);

    expect(toasts()).toHaveLength(1);
    expect(textOf(toasts()[0])).toBe("新しい文言");
    expect(toasts()[0].querySelector(".toast__count").hidden).toBe(true);
  });

  it("lines up different notifications and dismisses by the returned id", () => {
    warn("一つ目", "a");
    warn("二つ目", "b");
    const generated = warn("三つ目");
    warn("四つ目");

    expect(toasts()).toHaveLength(4);
    expect(window.Toast.dismiss(generated)).toBe(true);
    expect(window.Toast.dismiss("missing")).toBe(false);
    vi.advanceTimersByTime(100);
    expect(Array.from(toasts(), textOf)).toEqual(["一つ目", "二つ目", "四つ目"]);
  });

  it.each([
    ["the unnamed one first", [undefined, "toast-1"]],
    ["the named one first", ["toast-1", undefined]],
  ])("keeps both an unnamed notification and one named like a serial number, %s", (_, [first, second]) => {
    warn("一つ目", first);
    warn("二つ目", second);
    vi.advanceTimersByTime(100);

    expect(Array.from(toasts(), textOf)).toEqual(["一つ目", "二つ目"]);
  });

  it("shows inside the open dialog and stays on the page after the dialog closes", async () => {
    const dialog = openDialog();
    warn("ダイアログ内の警告", "a");

    expect(dialog.contains(toasts()[0])).toBe(true);
    expect(dialog.contains(toasts()[0].querySelector(".toast__close"))).toBe(true);

    dialog.removeAttribute("open");
    await Promise.resolve(); // MutationObserver の通知を待つ

    expect(toasts()).toHaveLength(1);
    expect(document.querySelector(".toast-region").parentElement).toBe(document.body);
  });

  it("moves a toast already on the page into a dialog opened later, and back when it closes", async () => {
    warn("ページの警告", "a");
    const dialog = openDialog();
    await Promise.resolve();

    expect(dialog.contains(toasts()[0])).toBe(true);

    dialog.removeAttribute("open");
    await Promise.resolve();
    expect(toasts()).toHaveLength(1);
    expect(document.querySelector(".toast-region").parentElement).toBe(document.body);

    openDialog();
    await Promise.resolve();
    dialog.querySelector(".toast__close").click();
    expect(toasts()).toHaveLength(0);
  });

  it.each([
    ["on the page", "#outside", false],
    ["inside a dialog", "#inside", true],
  ])("removes a closed toast and returns focus to where it was %s", (_, selector, inDialog) => {
    if (inDialog) openDialog();
    const input = document.querySelector(selector);
    input.focus();
    warn("警告", "a");

    const close = document.querySelector(".toast__close");
    close.focus();
    close.click();

    expect(toasts()).toHaveLength(0);
    expect(document.activeElement).toBe(input);
  });

  it("closes before running the action once, so focus moved by the action stays", () => {
    const outside = document.querySelector("#outside");
    outside.focus();
    const target = document.body.appendChild(document.createElement("input"));
    let calls = 0;
    window.Toast.show({ kind: "info", text: "知らせ", action: { label: "戻す", onSelect: () => { calls += 1; target.focus(); } } });
    const button = [...toasts()[0].querySelectorAll("button")].find((item) => item.textContent === "戻す");
    button.focus();
    button.click();
    expect(toasts()).toHaveLength(0);
    expect(calls).toBe(1);
    expect(document.activeElement).toBe(target);
  });

  it.each([
    ["no kind", { text: "警告" }],
    ["a kind it does not handle", { kind: "danger", text: "警告" }],
    ["an action without a label", { kind: "info", text: "知らせ", action: { label: "", onSelect: () => {} } }],
    ["an action without a handler", { kind: "info", text: "知らせ", action: { label: "戻す" } }],
    ["an empty text", { kind: "warning", text: "" }],
  ])("throws and shows nothing for %s", (_, options) => {
    expect(() => window.Toast.show(options)).toThrow(TypeError);
    expect(toasts()).toHaveLength(0);
  });
});
