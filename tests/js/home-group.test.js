import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const stored = () => document.cookie.split("; ").find((item) => item.startsWith("esona_home_group="))?.split("=")[1];
const show = () => window.dispatchEvent(new window.Event("pageshow"));

beforeAll(async () => {
  await import("../../app/static/js/form-rows.js");
  await import("../../app/static/js/toast.js");
  await import("../../app/static/js/home-group.js");
});

afterEach(() => {
  document.body.innerHTML = "";
  document.cookie = "esona_home_group=; Path=/; Max-Age=0";
});

describe("home group memory", () => {
  it("remembers the shown group, again when the page is shown after going back", () => {
    document.body.innerHTML = '<div data-home-group="3"></div>';
    show();
    expect(stored()).toBe("3");
    document.cookie = "esona_home_group=5; Path=/";
    show();
    expect(stored()).toBe("3");
  });

  it("leaves the memory alone on a page without a group", () => {
    document.cookie = "esona_home_group=5; Path=/";
    show();
    expect(stored()).toBe("5");
  });
});

describe("removing a group", () => {
  const row = (index, id, name) => `<li data-row>
    <input type="hidden" name="groups-${index}-id" value="${id}">
    <input type="text" name="groups-${index}-name" value="${name}">
    <input type="checkbox" name="groups-${index}-items" value="x">
    <button type="button" data-row-remove>削除</button></li>`;
  const toasts = () => [...document.querySelectorAll(".toast")];
  const names = () => [...document.querySelectorAll('ol input[type="text"]')].map((input) => input.value);
  const remove = (index) => document.querySelectorAll("ol [data-row-remove]")[index].click();

  function page() {
    document.body.innerHTML = `<form data-home-group-form><div data-form-rows="groups" data-row-restorable>
      <ol>${row(0, "1", "入所")}${row(1, "2", "通所")}</ol>
      <template data-row-template>${row("__index__", "", "")}</template>
      <button type="button" data-row-add>追加</button></div></form>`;
    window.FormRows.initialize();
    return document.querySelector("form");
  }

  const submit = () => document.querySelector("form").dispatchEvent(
    new window.Event("submit", { bubbles: true, cancelable: true }),
  );

  afterEach(() => {
    for (const toast of toasts()) window.Toast.dismiss(toast.dataset.toastId);
  });

  it("names the group as typed, and the toast's button brings the row back", () => {
    vi.useFakeTimers();
    page();
    document.querySelector('[name="groups-0-name"]').value = "入所棟";
    remove(0);
    expect(toasts()).toHaveLength(1);
    vi.advanceTimersByTime(1000);
    expect(toasts()[0].textContent).toContain("入所棟");
    toasts()[0].querySelector(".toast__action").click();
    expect(names()).toEqual(["入所棟", "通所"]);
    vi.useRealTimers();
  });

  it("closes the removal toasts when the form is sent, and keeps them when the send is stopped", () => {
    const form = page();
    remove(0);
    remove(0);
    expect(toasts()).toHaveLength(2);
    const stop = (event) => event.preventDefault();
    form.addEventListener("submit", stop, { once: true });
    submit();
    expect(toasts()).toHaveLength(2);
    submit();
    expect(toasts()).toHaveLength(0);
  });

  it("says nothing when an empty row is removed", () => {
    page();
    document.querySelector("[data-row-add]").click();
    remove(2);
    expect(toasts()).toHaveLength(0);
  });
});
