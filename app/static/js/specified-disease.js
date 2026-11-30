(() => {
  const form = document.querySelector(".summary-editor form");
  if (!form) return;

  const input = (key) => form.querySelector(`[name="${key}"]`);
  const value = (key) => input(key)?.value?.trim() || "";
  const output = (key, text) => {
    const target = form.querySelector(`[data-calculated="${key}"]`);
    if (target) target.textContent = text;
  };
  const parseDate = (raw) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
    if (!match) return null;
    const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
    return date.toISOString().slice(0, 10) === raw ? date : null;
  };
  const addDays = (date, days) => new Date(date.getTime() + days * 86400000);
  const format = (date) => `${date.getUTCFullYear()}/${date.getUTCMonth() + 1}/${date.getUTCDate()}`;
  const daysBetween = (start, end) => Math.round((end - start) / 86400000) + 1;
  const displayPeriod = (start, end) => start && end && end >= start
    ? `${format(start)} ～ ${format(end)}` : "";

  const diagnosis = input("diagnosis_date");
  const treatmentFrom = input("treatment_from");
  let lastDiagnosis = diagnosis?.value || "";
  let treatmentFromEdited = Boolean(treatmentFrom?.value && treatmentFrom.value !== lastDiagnosis);
  treatmentFrom?.addEventListener("input", () => { treatmentFromEdited = true; });

  const recalculate = () => {
    if (!treatmentFromEdited && treatmentFrom && diagnosis && diagnosis.value !== lastDiagnosis) {
      if (!treatmentFrom.value || treatmentFrom.value === lastDiagnosis) treatmentFrom.value = diagnosis.value;
    }
    lastDiagnosis = diagnosis?.value || "";

    const start = parseDate(value("treatment_from"));
    const end = parseDate(value("treatment_to"));
    const validRange = start && end && end >= start;
    const duration = validRange ? daysBetween(start, end) : null;
    const diagnosisDate = parseDate(value("diagnosis_date"));
    if (diagnosisDate) {
      const eras = [["令和", 2019, 5], ["平成", 1989, 1], ["昭和", 1926, 12], ["大正", 1912, 7]];
      const era = eras.find(([, year, month]) => diagnosisDate.getUTCFullYear() > year
        || (diagnosisDate.getUTCFullYear() === year && diagnosisDate.getUTCMonth() + 1 >= month));
      const month = diagnosisDate.getUTCMonth() + 1;
      output("report_month", era
        ? `${era[0]}${diagnosisDate.getUTCFullYear() - era[1] + 1}年${month}月分`
        : `${diagnosisDate.getUTCFullYear()}年${month}月分`);
    } else output("report_month", "");

    for (const number of [1, 2]) {
      const delayValue = Number(value(`drug_${number}_delay`));
      const delay = Number.isFinite(delayValue) ? delayValue : 0;
      output(`drug_${number}_days`, duration === null ? "" : String(duration));
      const doseStart = validRange ? addDays(start, delay) : null;
      const doseEnd = validRange ? addDays(doseStart, duration - 1) : null;
      output(`drug_${number}_period`, displayPeriod(doseStart, doseEnd));
    }

    for (const key of ["lactec_d", "lactec", "ceftriaxone", "unasyn"]) {
      const delayValue = Number(value(`${key}_delay`));
      const daysValue = Number(value(`${key}_days`));
      const delay = Number.isFinite(delayValue) ? delayValue : 0;
      const treatmentDays = Number.isFinite(daysValue) ? daysValue : 0;
      const procedureStart = validRange ? addDays(start, delay) : null;
      const procedureEnd = validRange
        ? treatmentDays > 0 ? addDays(procedureStart, treatmentDays - 1) : end
        : null;
      output(`${key}_period`, displayPeriod(procedureStart, procedureEnd));
    }
  };

  for (const key of ["diagnosis_date", "treatment_from", "treatment_to", "drug_1_delay", "drug_2_delay",
    "lactec_d_days", "lactec_d_delay", "lactec_days", "lactec_delay", "ceftriaxone_days",
    "ceftriaxone_delay", "unasyn_days", "unasyn_delay"]) {
    input(key)?.addEventListener("input", recalculate);
    input(key)?.addEventListener("change", recalculate);
  }
  recalculate();

  // 病名の目安に無い薬剤の警告（保存はできる）。目安は埋め込みの表（specified_disease.DISEASE_DRUGS）が正本。
  // 病名・薬剤を変えたら、この病名の警告をいったん消して出し直す。
  const drugTable = (() => {
    const el = document.getElementById("disease-drugs");
    if (!el) return {};
    try { return JSON.parse(el.textContent); } catch { return {}; }
  })();
  const checkedValue = (key) => form.querySelector(`[name="${key}"]:checked`)?.value || "";
  const warnDrugs = () => {
    if (!window.FormMessages) return;
    FormMessages.clearAll("disease");
    const allowed = drugTable[checkedValue("disease_name")] || [];
    if (allowed.length === 0) return;   // 目安が空の病名（慢性心不全の増悪）は、投薬の算定要件として保存時に扱う
    for (const number of [1, 2]) {
      const drug = checkedValue(`drug_${number}`);
      if (drug && !allowed.includes(drug)) {
        FormMessages.set(`drug_${number}`, { kind: "warning", id: "disease", text: "この病名では通常使わない薬剤です。" });
      }
    }
  };
  for (const el of form.querySelectorAll('[name="disease_name"], [name="drug_1"], [name="drug_2"]')) {
    el.addEventListener("change", warnDrugs);
  }
  warnDrugs();
})();
