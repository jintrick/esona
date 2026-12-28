import { afterEach, beforeAll, describe, expect, it } from "vitest";

const stored = () => document.cookie.split("; ").find((item) => item.startsWith("esona_home_group="))?.split("=")[1];
const show = () => window.dispatchEvent(new window.Event("pageshow"));

beforeAll(async () => {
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
