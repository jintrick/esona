import { beforeEach, describe, expect, it, vi } from "vitest";

function specifiedDiseaseForm({ disease = "肺炎", drug1 = "薬剤B", drug2 = "", start = "", end = "" } = {}) {
  return `
    <div class="summary-editor"><form>
      <div class="field-group"><div class="field-label">病名</div><div class="form-field" data-key="disease_name">
        <input type="radio" name="disease_name" value="肺炎" ${disease === "肺炎" ? "checked" : ""}>
        <input type="radio" name="disease_name" value="対象外" ${disease === "対象外" ? "checked" : ""}>
      </div></div>
      <div class="field-group"><div class="field-label">投薬1</div><div class="form-field" data-key="drug_1">
        <input type="radio" name="drug_1" value="薬剤A" ${drug1 === "薬剤A" ? "checked" : ""}>
        <input type="radio" name="drug_1" value="薬剤B" ${drug1 === "薬剤B" ? "checked" : ""}>
      </div></div>
      <div class="field-group"><div class="field-label">投薬2</div><div class="form-field" data-key="drug_2">
        <input type="radio" name="drug_2" value="薬剤A" ${drug2 === "薬剤A" ? "checked" : ""}>
        <input type="radio" name="drug_2" value="薬剤B" ${drug2 === "薬剤B" ? "checked" : ""}>
      </div></div>
      <input name="diagnosis_date" type="date" value="2026-04-01">
      <input name="treatment_from" type="date" value="${start}">
      <input name="treatment_to" type="date" value="${end}">
      <input name="drug_1_delay" value="0"><input name="drug_2_delay" value="0">
      <input name="lactec_d_days" value="0"><input name="lactec_d_delay" value="0">
      <input name="lactec_days" value="0"><input name="lactec_delay" value="0">
      <input name="ceftriaxone_days" value="0"><input name="ceftriaxone_delay" value="0">
      <input name="unasyn_days" value="0"><input name="unasyn_delay" value="0">
      ${["report_month", "drug_1_days", "drug_2_days", "drug_1_period", "drug_2_period", "lactec_d_period", "lactec_period", "ceftriaxone_period", "unasyn_period"]
        .map((key) => `<output data-calculated="${key}"></output>`).join("")}
    </form></div>
    <script type="application/json" id="disease-drugs">{"肺炎":["薬剤A"]}</script>`;
}

async function loadScripts() {
  vi.resetModules();
  await import("../../app/static/js/form-messages.js");
  await import("../../app/static/js/specified-disease.js");
}

beforeEach(() => {
  document.body.innerHTML = specifiedDiseaseForm();
});

describe("specified disease form", () => {
  it("warns for an unlisted drug, clears stale warnings, and keeps other validation messages", async () => {
    await import("../../app/static/js/form-messages.js");
    window.FormMessages.set("drug_2", { kind: "error", id: "rule", text: "入力内容を確認してください" });
    await import("../../app/static/js/specified-disease.js");

    const first = document.querySelector('[data-key="drug_1"]');
    const second = document.querySelector('[data-key="drug_2"]');
    expect(first.closest(".field-group").querySelector('[data-msg-id="disease"]').textContent)
      .toContain("この病名では通常使わない薬剤です。");
    expect(second.closest(".field-group").querySelector('[data-msg-id="rule"]')).not.toBeNull();

    const allowedDrug = first.querySelector('[name="drug_1"][value="薬剤A"]');
    allowedDrug.checked = true;
    allowedDrug.dispatchEvent(new Event("change", { bubbles: true }));
    expect(first.closest(".field-group").querySelector('[data-msg-id="disease"]')).toBeNull();

    const disallowedSecondDrug = second.querySelector('[name="drug_2"][value="薬剤B"]');
    disallowedSecondDrug.checked = true;
    disallowedSecondDrug.dispatchEvent(new Event("change", { bubbles: true }));
    expect(second.closest(".field-group").querySelector('[data-msg-id="disease"]')).not.toBeNull();
    expect(second.closest(".field-group").querySelector('[data-msg-id="rule"]')).not.toBeNull();

    const noReferenceDisease = document.querySelector('[name="disease_name"][value="対象外"]');
    noReferenceDisease.checked = true;
    noReferenceDisease.dispatchEvent(new Event("change", { bubbles: true }));
    expect(document.querySelectorAll('[data-msg-id="disease"]')).toHaveLength(0);
    expect(second.closest(".field-group").querySelector('[data-msg-id="rule"]')).not.toBeNull();
  });

  it("uses inclusive treatment dates and updates the report month", async () => {
    document.body.innerHTML = specifiedDiseaseForm({ start: "2026-04-01", end: "2026-04-03" });
    await loadScripts();

    expect(document.querySelector('[data-calculated="report_month"]').textContent).toBe("令和8年4月分");
    expect(document.querySelector('[data-calculated="drug_1_days"]').textContent).toBe("3");
    expect(document.querySelector('[data-calculated="drug_1_period"]').textContent).toBe("2026/4/1 ～ 2026/4/3");

    const end = document.querySelector('[name="treatment_to"]');
    end.value = "2026-03-31";
    end.dispatchEvent(new Event("input", { bubbles: true }));
    expect(document.querySelector('[data-calculated="drug_1_days"]').textContent).toBe("");
    expect(document.querySelector('[data-calculated="drug_1_period"]').textContent).toBe("");
  });

  it("follows a changed diagnosis date until the treatment start is edited", async () => {
    document.body.innerHTML = specifiedDiseaseForm({ start: "2026-04-01", end: "2026-04-03" });
    await loadScripts();

    const diagnosis = document.querySelector('[name="diagnosis_date"]');
    const treatmentFrom = document.querySelector('[name="treatment_from"]');
    diagnosis.value = "2026-04-05";
    diagnosis.dispatchEvent(new Event("input", { bubbles: true }));
    expect(treatmentFrom.value).toBe("2026-04-05");
    expect(document.querySelector('[data-calculated="report_month"]').textContent).toBe("令和8年4月分");

    treatmentFrom.value = "2026-04-06";
    treatmentFrom.dispatchEvent(new Event("input", { bubbles: true }));
    diagnosis.value = "2026-04-07";
    diagnosis.dispatchEvent(new Event("input", { bubbles: true }));
    expect(treatmentFrom.value).toBe("2026-04-06");
  });
});
