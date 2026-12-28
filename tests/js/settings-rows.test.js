import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

beforeAll(async () => {
  await import("../../app/static/js/form-rows.js");
  await import("../../app/static/js/toast.js");
  await import("../../app/static/js/settings-rows.js");
});

afterEach(() => {
  document.body.innerHTML = "";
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
    document.body.innerHTML = `<form data-settings-rows data-row-label-fields="name" data-row-label-empty="名前の無いグループ"><div data-form-rows="groups" data-row-restorable>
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

  it("names a row from its chosen options, and restoring keeps the choices", () => {
    const transport = (index, weekday, time) => `<li data-row>
      <input type="hidden" name="transports-${index}-saved" value="1">
      <label><input type="radio" name="transports-${index}-weekday" value="3"${weekday === "3" ? " checked" : ""}><span>水曜日</span></label>
      <label><input type="radio" name="transports-${index}-weekday" value="5"${weekday === "5" ? " checked" : ""}><span>金曜日</span></label>
      <select name="transports-${index}-departure_time"><option value="">--:--</option><option value="${time}" selected>${time}</option></select>
      <button type="button" data-row-remove>削除</button></li>`;
    document.body.innerHTML = `<form data-settings-rows data-row-label-fields="weekday departure_time" data-row-label-empty="未入力">
      <div data-form-rows="transports" data-row-restorable>
      <ol>${transport(0, "5", "9:05")}${transport(1, "3", "15:00")}</ol>
      <template data-row-template>${transport("__index__", "", "")}</template>
      <button type="button" data-row-add>追加</button></div></form>`;
    window.FormRows.initialize();
    vi.useFakeTimers();
    remove(0);
    vi.advanceTimersByTime(1000);
    expect(toasts()[0].textContent).toContain("金曜日");
    expect(toasts()[0].textContent).toContain("9:05");
    toasts()[0].querySelector(".toast__action").click();
    expect([...document.querySelectorAll('input[type="radio"]:checked')].map((input) => input.value)).toEqual(["5", "3"]);
    vi.useRealTimers();
  });

  it("says nothing when an empty row is removed", () => {
    page();
    document.querySelector("[data-row-add]").click();
    remove(2);
    expect(toasts()).toHaveLength(0);
  });
});
