// クレアチニンクリアランスの計算（Issue #366）。計算・注意・結果のコピー欄の状態を、ブラウザ側で決める。
// 性別・年齢・初期の体重は、サーバーが data 属性に入れた i-MEDIC の値。結果は保持しない。
// 計算式は Excel（calculate.xlsm）と同じ Cockcroft-Gault 式: (140 − 年齢) × 体重 ÷ (72 × 血清クレアチニン値)、女性は 0.85 を掛ける。
(() => {
  const root = document.querySelector("[data-creatinine-clearance]");
  if (!root) return;

  const sex = root.dataset.sex || "";
  const age = root.dataset.age === "" ? null : Number(root.dataset.age);
  const initialWeight = root.dataset.initialWeight || "";
  const weightInput = root.querySelector('[data-creatinine-input="weight"]');
  const creatinineInput = root.querySelector('[data-creatinine-input="creatinine"]');
  const weightField = weightInput.closest(".form-field");
  const weightSource = root.querySelector("[data-weight-source]");
  const reason = root.querySelector("[data-creatinine-reason]");
  const caution = root.querySelector("[data-creatinine-caution]");
  const resultText = root.querySelector("[data-copy-text]");
  const resultButton = root.querySelector("[data-copy-trigger]");
  const resultStatus = root.querySelector("[data-copy-status]");

  // 空・数値でない・0以下を分けて判定する。全角の数字は NFKC で半角にそろえてから見る。
  function parse(raw) {
    const text = String(raw ?? "").normalize("NFKC").trim();
    if (text === "") return { state: "empty" };
    if (!/^-?[0-9]+(\.[0-9]+)?$/.test(text)) return { state: "invalid" };
    const value = Number(text);
    if (!(value > 0)) return { state: "nonpositive" };
    return { state: "ok", value };
  }

  const FIELD_MESSAGE = {
    invalid: "数値を入力してください。",
    nonpositive: "0より大きい値を入力してください。",
  };

  // 項目の下の誤りは、入力の判定と同じ id（calc）で出す・消す（docs/ui-guidelines.md 6.3）。
  function setFieldMessage(key, parsed) {
    if (parsed.state === "invalid" || parsed.state === "nonpositive") {
      window.FormMessages.set(key, { kind: "error", text: FIELD_MESSAGE[parsed.state], id: "calc" });
    } else {
      window.FormMessages.clear(key, "calc");
    }
  }

  function updateWeightSource() {
    const changed = weightInput.value !== initialWeight;
    weightField.classList.toggle("imported", !changed && initialWeight !== "");
    if (weightSource) weightSource.hidden = changed;
  }

  function showResult(text) {
    resultText.value = text;
    resultButton.disabled = text === "";
    if (resultStatus) resultStatus.textContent = "";
  }

  function compute() {
    const weight = parse(weightInput.value);
    const creatinine = parse(creatinineInput.value);
    setFieldMessage("weight", weight);
    setFieldMessage("creatinine", creatinine);
    updateWeightSource();

    const reasons = [];
    if (sex !== "男" && sex !== "女") reasons.push("i-MEDIC に性別が無いため、計算できません。");
    if (age === null || Number.isNaN(age)) reasons.push("i-MEDIC に生年月日が無いため、計算できません。");
    if (weight.state === "empty") reasons.push("体重を入力してください。");
    else if (weight.state !== "ok") reasons.push("体重を直してください。");
    if (creatinine.state === "empty") reasons.push("血清クレアチニン値を入力してください。");
    else if (creatinine.state !== "ok") reasons.push("血清クレアチニン値を直してください。");
    reason.textContent = reasons.join(" ");

    caution.hidden = !(creatinine.state === "ok" && creatinine.value < 0.6);

    if (reasons.length > 0) {
      showResult("");
      return;
    }
    const base = ((140 - age) * weight.value) / (72 * creatinine.value);
    const adjusted = sex === "女" ? base * 0.85 : base;
    const rounded = Math.round(adjusted * 100 + Number.EPSILON) / 100;
    showResult(`${rounded}mL/min`);
  }

  weightInput.addEventListener("input", compute);
  creatinineInput.addEventListener("input", compute);
  compute();
})();
