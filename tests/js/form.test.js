import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { URL } from "node:url";

const observerInstances = [];

beforeEach(() => {
  observerInstances.length = 0;
  class TestIntersectionObserver {
    constructor(callback, options) {
      this.callback = callback;
      this.options = options;
      this.observed = [];
      observerInstances.push(this);
    }

    observe(element) {
      this.observed.push(element);
    }
  }
  vi.stubGlobal("IntersectionObserver", TestIntersectionObserver);
  document.body.innerHTML = "";
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

async function loadFormScript() {
  vi.resetModules();
  await import("../../app/static/js/form.js");
}

function loadSummaryFormStyles() {
  for (const path of [
    "../../app/static/css/tokens.css",
    "../../app/static/css/base.css",
    "../../app/static/css/components.css",
    "../../app/static/css/pages/summary-form.css",
  ]) {
    const style = document.createElement("style");
    style.textContent = readFileSync(new URL(path, import.meta.url), "utf8");
    document.head.append(style);
  }
}

describe("form entry interactions", () => {
  it("warns while a text field with an empty warning is blank", async () => {
    await import("../../app/static/js/form-messages.js");
    document.body.innerHTML = `
      <div class="field-group"><div class="field-group__fields">
        <div class="form-field" data-key="note" data-empty-warning="empty"><input type="text"></div>
        <div class="form-field" data-key="filled" data-empty-warning="empty"><input type="text" value="x"></div>
      </div></div>`;
    await loadFormScript();
    const warned = (key) => document.querySelector(`[data-msg-key="${key}"]`) !== null;
    const input = document.querySelector('[data-key="note"] input');
    const type = (value) => {
      input.value = value;
      input.dispatchEvent(new Event("input"));
    };

    expect(warned("note")).toBe(true);
    expect(warned("filled")).toBe(false);
    type("7");
    expect(warned("note")).toBe(false);
    type("  ");
    expect(warned("note")).toBe(true);
  });

  it("enables a checked time and clears it when unchecked", async () => {
    await loadFormScript();
    document.body.innerHTML = `
      <form>
        <label><input type="checkbox" name="test_time_enabled" value="1" data-time-toggle>検査</label>
        <select name="test_time" disabled data-toggled-time><option value=""></option><option>10:00</option></select>
      </form>`;
    window.SummaryForm.initialize();
    const toggle = document.querySelector("[data-time-toggle]");
    const time = document.querySelector("[data-toggled-time]");
    expect(time.disabled).toBe(true);
    toggle.click();
    expect(time.disabled).toBe(false);
    time.value = "10:00";
    toggle.click();
    expect(time.disabled).toBe(true);
    expect(time.value).toBe("");
    toggle.click();
    expect(time.value).toBe("");
  });

  it("shows free text for the custom choice and submits only the current selection", async () => {
    await loadFormScript();
    document.body.innerHTML = `
      <form>
        <select name="transport" data-custom-choice>
          <option value="家族">家族</option><option value="__custom__">その他</option>
        </select>
        <input name="transport_custom" hidden disabled>
      </form>`;
    window.SummaryForm.initialize();
    const form = document.querySelector("form");
    const select = form.querySelector("select");
    const input = form.querySelector("input");
    const choose = (value) => {
      select.value = value;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    };
    choose("__custom__");
    expect(input.hidden).toBe(false);
    input.value = "施設車";
    expect(new window.FormData(form).get("transport_custom")).toBe("施設車");
    choose("家族");
    expect(input.hidden).toBe(true);
    expect(new window.FormData(form).get("transport_custom")).toBeNull();
    expect(new window.FormData(form).get("transport")).toBe("家族");
  });

  it.each([["00:00", "23:59"], ["08:00", "17:30"], ["08:30", "17:00"]])(
    "stops time navigation at %s and %s",
    async (first, last) => {
      await loadFormScript();
      document.body.innerHTML = `
        <select data-time-select>
          <option value="${first}">${first}</option><option value="" selected>--:--</option>
          <option value="10:00">10:00</option><option value="${last}">${last}</option>
        </select>`;
      window.SummaryForm.initialize();
      const select = document.querySelector("select");
      const press = (key) => select.dispatchEvent(new window.KeyboardEvent("keydown", { key, cancelable: true }));
      select.value = first;
      expect(press("ArrowUp")).toBe(false);
      expect(press("ArrowDown")).toBe(true);
      select.value = last;
      expect(press("ArrowDown")).toBe(false);
      expect(press("ArrowUp")).toBe(true);
    },
  );

  it("initializes common form behavior inside dynamically inserted dialog content", async () => {
    await loadFormScript();
    const dialogContent = document.createElement("div");
    dialogContent.innerHTML = `
      <form><input name="writer"><textarea id="f_note" data-count maxlength="20">架空</textarea></form>
      <span class="character-count" data-for="f_note"></span>`;
    window.SummaryForm.initialize(dialogContent);

    const enter = new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    dialogContent.querySelector('input[name="writer"]').dispatchEvent(enter);

    expect(enter.defaultPrevented).toBe(true);
    expect(dialogContent.querySelector(".character-count").textContent).toBe("2 / 20字");
  });

  it("makes a field unavailable while the field it depends on has a value", async () => {
    document.body.innerHTML = `
      <form>
        <input type="date" name="visit_date" value="">
        <input type="month" name="planned_month" value="2026-12" data-inactive-when="visit_date">
      </form>`;
    await loadFormScript();
    const visitDate = document.querySelector('[name="visit_date"]');
    const plannedMonth = document.querySelector('[name="planned_month"]');
    expect(plannedMonth.disabled).toBe(false);

    visitDate.value = "2026-12-03";
    visitDate.dispatchEvent(new Event("input", { bubbles: true }));
    expect(plannedMonth.disabled).toBe(true);

    visitDate.value = "";
    visitDate.dispatchEvent(new Event("input", { bubbles: true }));
    expect(plannedMonth.disabled).toBe(false);
  });

  it("grows a short multi-line box to fit what is typed", async () => {
    document.body.innerHTML = '<form><textarea id="f_notes" rows="1" data-autogrow></textarea></form>';
    await loadFormScript();
    const textarea = document.getElementById("f_notes");
    Object.defineProperty(textarea, "scrollHeight", { configurable: true, value: 64 });
    textarea.value = ["一行目", "二行目", "三行目"].join("\n");
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    expect(textarea.style.height).toBe("64px");
  });

  it("switches the time choices with another field and keeps saved odd times until that field changes", async () => {
    const rule = { field: "transport", byValue: { "公用車あり": ["08:30", "08:45", "17:00"] }, default: ["07:00", "08:30", "08:45", "19:00"] };
    document.body.innerHTML = `
      <form>
        <input type="radio" name="transport" value="公用車あり"><input type="radio" name="transport" value="自家用車" checked>
        <select name="departure_time" data-slots-rule='${JSON.stringify(rule)}'><option value="">--:--</option><option value="07:00" selected>7:00</option></select>
      </form>`;
    await loadFormScript();
    const select = document.querySelector('[name="departure_time"]');
    const values = () => Array.from(select.options, (option) => option.value);

    expect(values()).toEqual(["", "07:00", "08:30", "08:45", "19:00"]);   // 自家用車: 広い範囲
    expect(select.value).toBe("07:00");

    const official = document.querySelector('input[value="公用車あり"]');
    official.checked = true;
    official.dispatchEvent(new Event("change", { bubbles: true }));
    expect(values()).toEqual(["", "08:30", "08:45", "17:00"]);          // 公用車あり: 8:30〜17:00
    expect(select.value).toBe("");                                      // 範囲外だった 7:00 は消える

    select.value = "08:45";
    const family = document.querySelector('input[value="自家用車"]');
    family.checked = true;
    family.dispatchEvent(new Event("change", { bubbles: true }));
    expect(values()).toEqual(["", "07:00", "08:30", "08:45", "19:00"]);
    expect(select.value).toBe("08:45");                                 // 広い範囲にも含まれる時刻は、選ばれたまま
  });

  it("makes a field unavailable only for the listed values of the field it depends on", async () => {
    document.body.innerHTML = `
      <form>
        <input type="radio" name="schedule_type" value="定期" checked><input type="radio" name="schedule_type" value="緊急">
        <select name="appointment_time" data-inactive-when="schedule_type" data-inactive-values='["緊急"]'><option value="">--:--</option></select>
      </form>`;
    await loadFormScript();
    const select = document.querySelector('[name="appointment_time"]');
    expect(select.disabled).toBe(false);

    const urgent = document.querySelector('input[value="緊急"]');
    urgent.checked = true;
    urgent.dispatchEvent(new Event("change", { bubbles: true }));
    expect(select.disabled).toBe(true);

    const regular = document.querySelector('input[value="定期"]');
    regular.checked = true;
    regular.dispatchEvent(new Event("change", { bubbles: true }));
    expect(select.disabled).toBe(false);
  });

  it("keeps a gated block inert until every gating field has a value, without losing its values", async () => {
    document.body.innerHTML = `
      <form>
        <input type="radio" name="schedule_type" value="定期"><input type="radio" name="schedule_type" value="緊急">
        <input type="radio" name="transport" value="公用車あり"><input type="radio" name="transport" value="自家用車">
        <div class="field-group" data-gated-by="schedule_type transport"><input name="hospital" value="既存の病院"></div>
      </form>`;
    await loadFormScript();
    const block = document.querySelector("[data-gated-by]");
    const choose = (value) => {
      const radio = document.querySelector(`input[value="${value}"]`);
      radio.checked = true;
      radio.dispatchEvent(new Event("change", { bubbles: true }));
    };
    expect(block.hasAttribute("inert")).toBe(true);
    expect(new window.FormData(document.querySelector("form")).get("hospital")).toBe("既存の病院");   // 入力できなくても、値は送られる

    choose("定期");
    expect(block.hasAttribute("inert")).toBe(true);              // 送迎方法がまだ未選択
    choose("自家用車");
    expect(block.hasAttribute("inert")).toBe(false);
  });

  it("keeps conditional field groups hidden in the summary form styles", async () => {
    loadSummaryFormStyles();
    document.body.innerHTML = `
      <form>
        <select name="admission_transport"><option value="">未選択</option><option value="公用車">公用車</option><option value="家族">家族</option></select>
        <select name="discharge_transport"><option value="">未選択</option><option value="公用車">公用車</option><option value="家族">家族</option></select>
        <div class="field-group" id="pickup" data-visible-when='{"admission_transport":["公用車"]}' hidden></div>
        <div class="field-group" id="dropoff" data-visible-when='{"discharge_transport":["公用車"]}' hidden></div>
      </form>`;

    await loadFormScript();

    const form = document.querySelector("form");
    const choose = (name, value) => {
      const select = form.elements.namedItem(name);
      select.value = value;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    };
    const pickup = document.getElementById("pickup");
    const dropoff = document.getElementById("dropoff");
    const display = (group) => window.getComputedStyle(group).display;
    expect(display(pickup)).toBe("none");
    expect(display(dropoff)).toBe("none");

    choose("admission_transport", "公用車");
    expect(display(pickup)).not.toBe("none");
    expect(display(dropoff)).toBe("none");
    choose("discharge_transport", "公用車");
    expect(display(pickup)).not.toBe("none");
    expect(display(dropoff)).not.toBe("none");
    choose("admission_transport", "家族");
    expect(display(pickup)).toBe("none");
    expect(display(dropoff)).not.toBe("none");
    choose("discharge_transport", "家族");
    expect(display(dropoff)).toBe("none");
  });

  it("starts unavailable when the field it depends on already has a value", async () => {
    document.body.innerHTML = `
      <form>
        <input type="date" name="visit_date" value="2026-12-03">
        <input type="month" name="planned_month" value="" data-inactive-when="visit_date">
      </form>`;
    await loadFormScript();
    expect(document.querySelector('[name="planned_month"]').disabled).toBe(true);
  });

  it("shows the current text length on load and after input", async () => {
    document.body.innerHTML = `
      <textarea id="f_summary" data-count maxlength="20">前回</textarea>
      <span class="character-count" data-for="f_summary"></span>`;

    await loadFormScript();

    const textarea = document.getElementById("f_summary");
    const output = document.querySelector('.character-count[data-for="f_summary"]');
    expect(output.textContent).toBe("2 / 20字");
    textarea.value = "更新した文章";
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    expect(output.textContent).toBe("6 / 20字");
  });

  it("clears carried marks after confirmation or editing and updates the count", async () => {
    document.body.innerHTML = `
      <p id="remaining"></p>
      <div class="form-field carried"><input name="first"><button data-confirm>確認</button></div>
      <div class="form-field carried"><input name="second"><button data-confirm>確認</button></div>`;

    await loadFormScript();

    const [first, second] = document.querySelectorAll(".form-field");
    expect(document.getElementById("remaining").textContent).toBe("前回から引き継いだまま未確認の項目: 2件");
    first.querySelector("[data-confirm]").click();
    expect(first.classList.contains("carried")).toBe(false);
    expect(first.querySelector("[data-confirm]")).toBeNull();
    expect(document.getElementById("remaining").textContent).toBe("前回から引き継いだまま未確認の項目: 1件");

    second.querySelector("input").dispatchEvent(new Event("change", { bubbles: true }));
    expect(second.classList.contains("carried")).toBe(false);
    expect(document.getElementById("remaining").textContent).toBe("前回から引き継いだ項目はすべて確認済みです。");
  });

  it("keeps entered text when a previous narrative replacement is rejected", async () => {
    document.body.innerHTML = `
      <textarea id="f_note" data-count maxlength="40">入力済み</textarea>
      <span class="character-count" data-for="f_note"></span>
      <button data-copy="f_note">前回の文章を写す</button>
      <div id="prev_note">前回の文章</div>`;
    vi.stubGlobal("confirm", vi.fn(() => false));

    await loadFormScript();
    document.querySelector("[data-copy]").click();

    expect(confirm).toHaveBeenCalledOnce();
    expect(document.getElementById("f_note").value).toBe("入力済み");
    expect(document.activeElement).not.toBe(document.getElementById("f_note"));
  });

  it("copies a previous narrative into an empty field and refreshes its count", async () => {
    document.body.innerHTML = `
      <textarea id="f_note" data-count maxlength="40"></textarea>
      <span class="character-count" data-for="f_note"></span>
      <button data-copy="f_note">前回の文章を写す</button>
      <div id="prev_note">前回の文章</div>`;

    await loadFormScript();
    document.querySelector("[data-copy]").click();

    expect(document.getElementById("f_note").value).toBe("前回の文章");
    expect(document.querySelector('.character-count[data-for="f_note"]').textContent).toBe("5 / 40字");
    expect(document.activeElement).toBe(document.getElementById("f_note"));
  });

  it("follows section links and highlights the intersecting section", async () => {
    document.body.innerHTML = `
      <nav class="section-navigation">
        <a href="#sec1">概要</a><a href="#sec2">支援内容</a>
      </nav>
      <section class="form-section" id="sec1"></section>
      <section class="form-section" id="sec2"></section>`;

    await loadFormScript();

    const [firstLink, secondLink] = document.querySelectorAll(".section-navigation a");
    expect(secondLink.hash).toBe("#sec2");
    expect(document.querySelector(secondLink.hash)).toBe(document.getElementById("sec2"));
    expect(document.querySelector(firstLink.hash)).toBe(document.getElementById("sec1"));

    const observer = observerInstances[0];
    expect(observer.observed).toEqual(Array.from(document.querySelectorAll(".form-section")));
    expect(observer.options.rootMargin).toBe("-10% 0px -75% 0px");
    observer.callback([{ target: document.getElementById("sec1"), isIntersecting: true }]);
    expect(firstLink.classList.contains("current")).toBe(true);
    observer.callback([{ target: document.getElementById("sec2"), isIntersecting: true }]);
    expect(firstLink.classList.contains("current")).toBe(false);
    expect(secondLink.classList.contains("current")).toBe(true);
    observer.callback([{ target: document.getElementById("sec1"), isIntersecting: false }]);
    expect(secondLink.classList.contains("current")).toBe(true);
  });

  it("blocks Enter key submission on single-line inputs, selection controls, and IME confirmation", async () => {
    document.body.innerHTML = `
      <form method="post">
        <input type="text" name="writer" value="担当">
        <input type="date" name="written_on" value="2026-11-18">
        <input type="time" name="time" value="09:00">
        <input type="text" inputmode="decimal" name="weight" value="50">
        <input type="number" name="days" value="3">
        <label class="pill"><input type="radio" name="meal" value="自立" checked><span>自立</span></label>
        <label class="pill"><input type="checkbox" name="flag" value="1"><span>確認</span></label>
        <select name="kind"><option value="a">A</option></select>
        <button type="submit">保存して印刷イメージを表示</button>
      </form>`;

    const form = document.querySelector("form");
    const onSubmit = vi.fn((e) => e.preventDefault());
    form.addEventListener("submit", onSubmit);

    await loadFormScript();

    for (const selector of [
      'input[name="writer"]',
      'input[name="written_on"]',
      'input[name="time"]',
      'input[name="weight"]',
      'input[name="days"]',
      'input[name="meal"]',
      'input[name="flag"]',
      'select[name="kind"]',
    ]) {
      const enterEvent = new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
      document.querySelector(selector).dispatchEvent(enterEvent);
      expect(enterEvent.defaultPrevented, selector).toBe(true);
    }

    const composingEnter = new window.KeyboardEvent("keydown", {
      key: "Enter",
      isComposing: true,
      bubbles: true,
      cancelable: true,
    });
    document.querySelector('input[name="writer"]').dispatchEvent(composingEnter);
    expect(composingEnter.defaultPrevented).toBe(true);

    const tabEvent = new window.KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    document.querySelector('input[name="writer"]').dispatchEvent(tabEvent);
    expect(tabEvent.defaultPrevented).toBe(false);

    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("allows Enter inside textareas and Enter or click on the submit button", async () => {
    document.body.innerHTML = `
      <form method="post">
        <textarea name="note"></textarea>
        <button type="button">確認</button>
        <button type="submit">保存して印刷イメージを表示</button>
      </form>`;

    const form = document.querySelector("form");
    const onSubmit = vi.fn((e) => e.preventDefault());
    form.addEventListener("submit", onSubmit);

    await loadFormScript();

    const textareaEnter = new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    document.querySelector("textarea").dispatchEvent(textareaEnter);
    expect(textareaEnter.defaultPrevented).toBe(false);

    const confirmEnter = new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    document.querySelector('button[type="button"]').dispatchEvent(confirmEnter);
    expect(confirmEnter.defaultPrevented).toBe(false);

    const submitButton = document.querySelector('button[type="submit"]');
    const submitEnter = new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    submitButton.dispatchEvent(submitEnter);
    expect(submitEnter.defaultPrevented).toBe(false);

    submitButton.click();
    expect(onSubmit).toHaveBeenCalledOnce();
  });

  it("unchecks other options when an exclusive option is selected and vice versa, without affecting other multi fields", async () => {
    document.body.innerHTML = `
      <form>
        <span class="choices">
          <label class="pill"><input type="checkbox" name="field_a" value="選択肢1"><span>選択肢1</span></label>
          <label class="pill"><input type="checkbox" name="field_a" value="選択肢2"><span>選択肢2</span></label>
          <label class="pill"><input type="checkbox" name="field_a" value="なし" data-exclusive-option><span>なし</span></label>
        </span>
        <span class="choices">
          <label class="pill"><input type="checkbox" name="field_b" value="項目X"><span>項目X</span></label>
          <label class="pill"><input type="checkbox" name="field_b" value="項目Y"><span>項目Y</span></label>
        </span>
      </form>`;

    await loadFormScript();

    const opt1 = document.querySelector('input[name="field_a"][value="選択肢1"]');
    const opt2 = document.querySelector('input[name="field_a"][value="選択肢2"]');
    const none = document.querySelector('input[name="field_a"][value="なし"]');
    const otherX = document.querySelector('input[name="field_b"][value="項目X"]');
    const otherY = document.querySelector('input[name="field_b"][value="項目Y"]');
    const toggle = (box, checked) => {
      box.checked = checked;
      box.dispatchEvent(new Event("change", { bubbles: true }));
    };

    toggle(opt1, true);
    toggle(opt2, true);
    expect([opt1.checked, opt2.checked, none.checked]).toEqual([true, true, false]);

    toggle(otherX, true);
    toggle(otherY, true);
    expect([otherX.checked, otherY.checked]).toEqual([true, true]);

    toggle(none, true);
    expect([opt1.checked, opt2.checked, none.checked]).toEqual([false, false, true]);
    expect([otherX.checked, otherY.checked]).toEqual([true, true]);

    toggle(opt1, true);
    expect([opt1.checked, opt2.checked, none.checked]).toEqual([true, false, false]);

    toggle(opt2, true);
    expect([opt1.checked, opt2.checked, none.checked]).toEqual([true, true, false]);
  });

  it("keeps pre-existing conflicting multi selections checked on load until changed", async () => {
    document.body.innerHTML = `
      <form>
        <span class="choices">
          <label class="pill"><input type="checkbox" name="field_a" value="選択肢1" checked><span>選択肢1</span></label>
          <label class="pill"><input type="checkbox" name="field_a" value="選択肢2"><span>選択肢2</span></label>
          <label class="pill"><input type="checkbox" name="field_a" value="なし" data-exclusive-option checked><span>なし</span></label>
        </span>
      </form>`;

    await loadFormScript();

    const opt1 = document.querySelector('input[name="field_a"][value="選択肢1"]');
    const opt2 = document.querySelector('input[name="field_a"][value="選択肢2"]');
    const none = document.querySelector('input[name="field_a"][value="なし"]');
    expect([opt1.checked, opt2.checked, none.checked]).toEqual([true, false, true]);

    opt2.checked = true;
    opt2.dispatchEvent(new Event("change", { bubbles: true }));
    expect([opt1.checked, opt2.checked, none.checked]).toEqual([true, true, false]);
  });

  it("fills the target fields from the saved record picked with a radio, and empties them for none", async () => {
    vi.stubGlobal("confirm", vi.fn(() => false));
    await loadFormScript();
    document.body.innerHTML = `
      <form>
        <span class="choices" role="radiogroup">
          <label class="pill"><input type="radio" name="_saved_record_choice" value="12" data-copy-values='{"visit_date":"2026-12-15","hospital":"架空病院"}'><span>2026/12/15 架空病院</span></label>
          <label class="pill pill--clear"><input type="radio" name="_saved_record_choice" value="" data-copy-values='{"visit_date":"","hospital":""}'><span>選ばない</span></label>
        </span>
        <input type="date" name="visit_date" value="">
        <input type="text" name="hospital" value="">
      </form>`;
    window.SummaryForm.initialize();
    const [record, none] = document.querySelectorAll("input[name=_saved_record_choice]");
    const form = document.querySelector("form");
    record.click();
    expect([form.elements.visit_date.value, form.elements.hospital.value]).toEqual(["2026-12-15", "架空病院"]);
    none.click();
    expect([form.elements.visit_date.value, form.elements.hospital.value]).toEqual(["", ""]);
    expect(confirm).not.toHaveBeenCalled();
  });

  async function copyButton(current, address) {
    await loadFormScript();
    document.body.innerHTML = `
      <form>
        <input type="text" name="destination">
        <button type="button" data-copy-values='${JSON.stringify({ destination: address })}'
          data-replace-confirm='{"destination":"destination"}'>copy</button>
      </form>`;
    const input = document.querySelector("input");
    input.value = current;
    window.SummaryForm.initialize();
    document.querySelector("button").click();
    return input;
  }

  it.each([[false, "old place"], [true, "new address"]])(
    "asks with both values before a button replaces an entered value (answer %s)", async (answer, result) => {
      vi.stubGlobal("confirm", vi.fn(() => answer));
      const input = await copyButton("old place", "new address");

      expect(confirm).toHaveBeenCalledOnce();
      expect(confirm.mock.calls[0][0]).toContain("old place");
      expect(confirm.mock.calls[0][0]).toContain("new address");
      expect(input.value).toBe(result);
    },
  );

  it.each([["", "new address", "new address"], ["same", "same", "same"], ["old place", "", "old place"]])(
    "does not ask when nothing entered would change (%j, %j)", async (current, address, result) => {
      vi.stubGlobal("confirm", vi.fn(() => false));
      window.Toast = { show: vi.fn() };
      const input = await copyButton(current, address);

      expect(confirm).not.toHaveBeenCalled();
      expect(input.value).toBe(result);
      expect(window.Toast.show).toHaveBeenCalledTimes(address ? 0 : 1);
      delete window.Toast;
    },
  );

  it("keeps every field when a multi-field copy is rejected", async () => {
    vi.stubGlobal("confirm", vi.fn(() => false));
    await loadFormScript();
    document.body.innerHTML = `
      <form>
        <input type="text" name="from_note" value="from"><input type="text" name="to_note">
        <input type="radio" name="from_chair" value="a" checked>
        <input type="radio" name="to_chair" value="a"><input type="radio" name="to_chair" value="b" checked>
        <button type="button" data-copy-fields='[["to_note","from_note"],["to_chair","from_chair"]]'
          data-replace-confirm='{"to_note":"note","to_chair":"chair"}'>copy</button>
      </form>`;
    window.SummaryForm.initialize();
    const form = document.querySelector("form");
    document.querySelector("button").click();

    expect(confirm).toHaveBeenCalledOnce();
    expect([form.elements.to_note.value, form.elements.to_chair.value]).toEqual(["", "b"]);
  });
});
