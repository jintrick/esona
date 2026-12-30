import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const SHINKAN = "新館フロア";
const FLOORS = JSON.stringify({
  "２Fフロア": ["２Fフロア"],
  "新館フロア": ["新館１Fフロア", "新館２Fフロア"],
});

beforeAll(async () => {
  await import("../../app/static/js/floor-memory.js");
});

afterEach(() => {
  document.body.innerHTML = "";
  document.cookie = "esona_floor=; Path=/; Max-Age=0";
  window.history.replaceState(null, "", "/");
  vi.restoreAllMocks();
});

function radios(name, values, checked, attrs = "") {
  const inputs = values.map((value) => `<label class="pill"><input type="radio" name="${name}" value="${value}"${value === checked ? " checked" : ""}><span>${value || "すべて"}</span></label>`).join("");
  return `<span data-ui="switcher" role="radiogroup" ${attrs}>${inputs}</span>`;
}

function clickRadio(value) {
  document.querySelector(`input[value="${value}"]`).click();
}

function remembered() {
  return window.FloorMemory.read();
}

function setRemembered(value) {
  document.cookie = `esona_floor=${encodeURIComponent(value)}; Path=/`;
}

describe("floor memory: the cookie", () => {
  it("stores the chosen ward in a cookie that reads back and lasts past closing the browser", () => {
    const writes = [];
    const native = Object.getOwnPropertyDescriptor(window.Document.prototype, "cookie");
    Object.defineProperty(document, "cookie", {
      configurable: true,
      get: () => native.get.call(document),
      set: (value) => { writes.push(value); native.set.call(document, value); },
    });
    try {
      document.body.innerHTML = radios("ward", ["", "２Fフロア", SHINKAN], "", 'data-floor-memory');
      clickRadio(SHINKAN);
      const [pair, ...attributes] = writes.at(-1).split(";").map((part) => part.trim());
      expect(decodeURIComponent(pair.slice("esona_floor=".length))).toBe(SHINKAN);
      expect(remembered()).toBe(SHINKAN);
      const maxAge = attributes.find((attribute) => /^max-age=/i.test(attribute));
      const expires = attributes.find((attribute) => /^expires=/i.test(attribute));
      const lastsPastClose = maxAge !== undefined
        ? Number(maxAge.split("=")[1]) > 0
        : expires !== undefined && Date.parse(expires.slice("expires=".length)) > Date.now();
      expect(lastsPastClose).toBe(true);
    } finally {
      delete document.cookie;
    }
  });

  it("stores 'すべて' as an empty value, which is different from having remembered nothing", () => {
    document.body.innerHTML = radios("ward", ["", "２Fフロア"], "２Fフロア", "data-floor-memory");
    expect(remembered()).toBeNull();
    clickRadio("");
    expect(remembered()).toBe("");
  });

  it("does not store anything for a switcher without the floor-memory mark (weekday)", () => {
    document.body.innerHTML = radios("weekday", ["1", "2"], "1");
    clickRadio("2");
    expect(remembered()).toBeNull();
  });

  it("reflects a weekday in the URL without changing the remembered floor", () => {
    setRemembered("２Fフロア");
    window.history.replaceState(null, "", "/residents/?ward=２Fフロア");
    document.body.innerHTML = radios("ward", ["", "２Fフロア", "daycare-1"], "２Fフロア",
      'data-floor-memory data-floor-url="ward"');
    document.querySelector('input[value="daycare-1"]').setAttribute("data-floor-memory-skip", "");

    clickRadio("daycare-1");

    expect(new window.URL(window.location.href).searchParams.get("ward")).toBe("daycare-1");
    expect(remembered()).toBe("２Fフロア");
  });

  it("does not change the URL's unrelated query values while reflecting a weekday", () => {
    window.history.replaceState(null, "", "/residents/?ward=&source=home");
    document.body.innerHTML = radios("ward", ["", "daycare-1"], "",
      'data-floor-memory data-floor-url="ward"');
    document.querySelector('input[value="daycare-1"]').setAttribute("data-floor-memory-skip", "");

    clickRadio("daycare-1");

    const url = new window.URL(window.location.href);
    expect(url.searchParams.get("ward")).toBe("daycare-1");
    expect(url.searchParams.get("source")).toBe("home");
  });

  it("does not store anything when the page only opens", () => {
    setRemembered("２Fフロア");
    document.body.innerHTML = radios("ward", ["", "２Fフロア", SHINKAN], SHINKAN, "data-floor-memory");
    document.dispatchEvent(new Event("DOMContentLoaded"));
    expect(remembered()).toBe("２Fフロア");
  });
});

describe("floor memory: daily log floors that combine several wards", () => {
  const dailyLog = `data-floor-memory data-floor-url="floor" data-floor-wards='${FLOORS}'`;

  it("keeps the remembered ward when its floor is chosen again", () => {
    setRemembered("新館２Fフロア");
    document.body.innerHTML = radios("floor", ["", "２Fフロア", SHINKAN], "", dailyLog);
    clickRadio(SHINKAN);
    expect(remembered()).toBe("新館２Fフロア");
  });

  it("remembers the first ward of the floor when the remembered ward is not in it", () => {
    setRemembered("２Fフロア");
    document.body.innerHTML = radios("floor", ["", "２Fフロア", SHINKAN], "", dailyLog);
    clickRadio(SHINKAN);
    expect(remembered()).toBe("新館１Fフロア");
  });

  it("remembers 'すべて' as empty", () => {
    setRemembered("２Fフロア");
    document.body.innerHTML = radios("floor", ["", "２Fフロア", SHINKAN], "２Fフロア", dailyLog);
    clickRadio("");
    expect(remembered()).toBe("");
  });

  it("does not remember a floor that is not in the setting, but still reflects it in the URL", () => {
    setRemembered("２Fフロア");
    window.history.replaceState(null, "", "/daily_log/?month=2031-02");
    document.body.innerHTML = radios("floor", ["", "２Fフロア", "設定から外れたフロア"], "", dailyLog);
    clickRadio("設定から外れたフロア");
    expect(remembered()).toBe("２Fフロア");
    expect(new window.URL(window.location.href).searchParams.get("floor")).toBe("設定から外れたフロア");
    expect(new window.URL(window.location.href).searchParams.get("month")).toBe("2031-02");
  });
});

describe("floor memory: the URL", () => {
  it("writes the chosen value to the URL and keeps the other parameters", () => {
    window.history.replaceState(null, "", "/daily_log/?month=2031-02&floor=２Fフロア");
    document.body.innerHTML = radios("floor", ["", "２Fフロア", SHINKAN], "２Fフロア",
      'data-floor-memory data-floor-url="floor" data-floor-wards=\'' + FLOORS + "'");
    clickRadio(SHINKAN);
    const url = new window.URL(window.location.href);
    expect(url.searchParams.get("floor")).toBe(SHINKAN);
    expect(url.searchParams.get("month")).toBe("2031-02");
  });

  it("points the previous and next month links at the same floor", () => {
    document.body.innerHTML = `
      <a href="/daily_log/?month=2031-01&amp;floor=２Fフロア" data-floor-link>前の月</a>
      <a href="/daily_log/?month=2031-03&amp;floor=２Fフロア" data-floor-link>次の月</a>
      ${radios("floor", ["", "２Fフロア", SHINKAN], "２Fフロア", 'data-floor-memory data-floor-url="floor"')}`;
    clickRadio("");
    const links = [...document.querySelectorAll("a[data-floor-link]")].map((a) => a.getAttribute("href"));
    expect(links).toEqual(["/daily_log/?month=2031-01&floor=", "/daily_log/?month=2031-03&floor="]);
  });

  it("leaves the URL alone for a picker in a popup (no floor-url)", () => {
    window.history.replaceState(null, "", "/ns_summary/pick?ward=");
    document.body.innerHTML = radios("ward", ["", "２Fフロア"], "", "data-floor-memory");
    clickRadio("２Fフロア");
    expect(window.location.search).toBe("?ward=");
    expect(remembered()).toBe("２Fフロア");
  });
});
