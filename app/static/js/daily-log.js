// 施設業務日誌: 打つ間に、介護度加重合計・看護/介護職員1人あたり・定期/臨時の面会・外出/外泊の件数を求める。
// 式は app/doctype/daily_log/daily_log.py の calculate と同じ（保存のときはサーバーが求め直す）。
(() => {
  const form = document.querySelector(".summary-editor form");
  if (!form) return;

  const WEIGHTS = [["care_level1", 1], ["care_level2", 4], ["care_level3", 9], ["care_level4", 16], ["care_level5", 25]];
  const field = (key) => form.querySelector(`[name="${key}"]`);
  const number = (key) => {
    const raw = field(key)?.value?.trim() ?? "";
    if (raw === "") return null;
    const value = Number(raw);
    return Number.isFinite(value) ? value : null;
  };
  const output = (key, text) => {
    const target = form.querySelector(`[data-calculated="${key}"]`);
    if (target) target.textContent = text;
  };
  // 小数第1位まで、四捨五入（0.05 のような2進数の誤差を避けるため、整数で丸める）
  const perStaff = (total, staff) => {
    if (total === null || staff === null || staff === 0) return "";
    return String(Math.round((total * 10) / staff + 1e-9) / 10);
  };
  // 可変行のうち、区分がその値の行の数。
  const count = (rows, kind) => String(Array.from(form.querySelectorAll(`[data-form-rows="${rows}"] [name$="-kind"]:checked`))
    .filter((input) => input.value === kind).length);

  const recalculate = () => {
    const levels = WEIGHTS.map(([key]) => number(key));
    const weighted = levels.every((level) => level === null) ? null
      : levels.reduce((sum, level, index) => sum + (level ?? 0) * WEIGHTS[index][1], 0);
    output("care_weighted_total", weighted === null ? "" : String(weighted));
    output("nurse_per_staff", perStaff(weighted, number("nurse_staff")));
    output("care_per_staff", perStaff(weighted, number("care_staff")));
    output("visit_regular_count", count("visit", "定期"));
    output("visit_temporary_count", count("visit", "臨時"));
    output("outing_count", count("outing", "外出"));
    output("overnight_count", count("outing", "外泊"));
  };

  form.addEventListener("input", recalculate);
  form.addEventListener("change", recalculate);
  form.addEventListener("row-added", recalculate);
  form.addEventListener("row-removed", recalculate);
  recalculate();
})();
