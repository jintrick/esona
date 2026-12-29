// クレアチニンクリアランスの計算のポップアップ（docs/adr/0031）。
// window.CreatinineClearance.open(ptid) で、その利用者の計算のフォームの断片を読み込んでポップアップを開く。
// 計算・注意・結果のコピー欄の状態は、読み込んだ断片ごとに持つ。断片を入れ替えると、前の利用者の値・結果・処理は残らない。
// 性別・年齢・初期の体重は、サーバーが断片の data 属性に入れた i-MEDIC の値。結果は保持しない。
// 計算式は Excel（calculate.xlsm）と同じ Cockcroft-Gault 式: (140 − 年齢) × 体重 ÷ (72 × 血清クレアチニン値)、女性は 0.85 を掛ける。
// 浮動小数点は使わない。入力の十進数は「整数の桁（digits）÷ 10^小数の桁数（scale）」として持ち、BigInt で計算する。
(() => {
  'use strict';
  const dialog = document.getElementById('creatinine-clearance-dialog');
  const content = document.getElementById('creatinine-clearance-content');
  if (!dialog || !content || !window.DialogContent || !window.FormMessages) return;

  // 項目の名前（FormMessages が画面全体から探すため、呼び出すページの項目と重ならない名前にする）
  const KEY_WEIGHT = 'creatinine-clearance-weight';
  const KEY_SERUM = 'creatinine-clearance-serum';

  const popup = window.DialogContent.attach(dialog);
  const urlPrefix = content.dataset.creatinineUrlPrefix || '';
  let loading = false;

  const TEN = BigInt(10);

  // 空・数値でない・0以下を分けて判定する。全角の数字は NFKC で半角にそろえてから読む。
  function parse(raw) {
    const text = String(raw ?? "").normalize("NFKC").trim();
    if (text === "") return { state: "empty" };
    // 整数部か小数部の一方の省略（.5・5.）は受け付ける（app/value_parsing.py の parse_number_value と同じ）
    const match = /^(-?)(?:([0-9]+)(?:\.([0-9]*))?|\.([0-9]+))$/.exec(text);
    if (!match) return { state: "invalid" };
    const whole = match[2] ?? "";
    const fraction = match[3] ?? match[4] ?? "";
    const digits = BigInt(match[1] ? "-" + (whole + fraction || "0") : (whole + fraction || "0"));
    if (digits <= BigInt(0)) return { state: "nonpositive" };
    return { state: "ok", digits, scale: fraction.length, text };
  }

  // 同じ値か（50.0 と 50 は同じ。桁を揃えて整数どうしで比べる）
  function sameValue(a, b) {
    const scale = Math.max(a.scale, b.scale);
    return a.digits * TEN ** BigInt(scale - a.scale) === b.digits * TEN ** BigInt(scale - b.scale);
  }

  // 0.6 未満か。値 = digits / 10^scale なので、10 × digits < 6 × 10^scale と比べる。
  function belowZeroPointSix(value) {
    return TEN * value.digits < BigInt(6) * TEN ** BigInt(value.scale);
  }

  // 結果 = (140 − 年齢) × 体重 ÷ (72 × 血清クレアチニン値)。女性は × 0.85（= 85 ÷ 100）。
  // 小数第2位への四捨五入（0.5 は上へ）を、整数の割り算で行う。戻り値は小数第2位までの整数（結果 × 100）。
  function clearanceHundredths(weight, creatinine, sex, age) {
    let numerator = BigInt(140 - age) * weight.digits * TEN ** BigInt(creatinine.scale);
    let denominator = BigInt(72) * creatinine.digits * TEN ** BigInt(weight.scale);
    if (sex === "女") {
      numerator *= BigInt(85);
      denominator *= BigInt(100);
    }
    // round(numerator × 100 ÷ denominator)。正の数なので、(2 × 分子 + 分母) ÷ (2 × 分母) の切り捨てで 0.5 を上へ丸める。
    const scaled = BigInt(100) * numerator;
    return (BigInt(2) * scaled + denominator) / (BigInt(2) * denominator);
  }

  // 小数第2位の整数を、末尾の 0 を省いた十進数の文字列にする（41.67・41.5・40）
  function format(hundredths) {
    const whole = hundredths / BigInt(100);
    const fraction = String(hundredths % BigInt(100)).padStart(2, "0").replace(/0+$/, "");
    return fraction ? `${whole}.${fraction}` : `${whole}`;
  }

  // 断片の中の計算を、その断片の要素にだけ付ける（initialize には .dialog__content が渡る）。
  function setUp(content) {
    const root = content.querySelector('[data-creatinine-clearance]');
    if (!root) return;
    const sex = root.dataset.sex || '';
    const age = root.dataset.age === '' ? null : Number(root.dataset.age);
    const weightInput = root.querySelector('[data-creatinine-input="weight"]');
    const creatinineInput = root.querySelector('[data-creatinine-input="creatinine"]');
    const weightField = weightInput.closest('.form-field');
    const weightSource = root.querySelector('[data-weight-source]');
    const reason = root.querySelector('[data-creatinine-reason]');
    const caution = root.querySelector('[data-creatinine-caution]');
    const resultButton = root.querySelector('[data-copy-trigger]');
    const resultStatus = root.querySelector('[data-copy-status]');
    const resultNumber = root.querySelector('[data-copy-value-number]');
    const resultOutput = root.querySelector('[data-copy-text]');
    const resultUnit = resultOutput.querySelector('.unit');
    const processBox = root.querySelector('[data-creatinine-process]');

    const initialWeight = parse(root.dataset.initialWeight || "");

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

    // 体重が、画面を開いたときの値に戻っているか。戻っていれば、測定日とラベルを出す。
    function weightIsInitial(current) {
      if (initialWeight.state === "empty") return current.state === "empty";
      return current.state === "ok" && initialWeight.state === "ok" && sameValue(current, initialWeight);
    }

    function updateWeightSource(weight) {
      const unchanged = weightIsInitial(weight);
      weightField.classList.toggle("imported", unchanged && initialWeight.state !== "empty");
      if (weightSource) weightSource.hidden = !unchanged;
    }

    // 計算過程の値の要素に入れる（式の並びは断片のテンプレートが持つ）
    function setCalcValue(name, text) {
      for (const el of root.querySelectorAll(`[data-calc-value="${name}"]`)) el.textContent = text;
    }

    // 結果の数値。単位は部品が output の data-unit で持つ。結果が無いときは単位も空にする。
    function showResult(number) {
      resultNumber.textContent = number;
      resultUnit.textContent = number === "" ? "" : resultOutput.dataset.unit;
      resultButton.disabled = number === "";
      if (resultStatus) resultStatus.textContent = "";
    }

    function compute() {
      const weight = parse(weightInput.value);
      const creatinine = parse(creatinineInput.value);
      setFieldMessage(KEY_WEIGHT, weight);
      setFieldMessage(KEY_SERUM, creatinine);
      updateWeightSource(weight);

      const reasons = [];
      if (sex !== "男" && sex !== "女") reasons.push("i-MEDIC に性別が無いため、計算できません。");
      if (!Number.isInteger(age)) reasons.push("i-MEDIC に生年月日が無いため、計算できません。");
      if (weight.state === "empty") reasons.push("体重を入力してください。");
      else if (weight.state !== "ok") reasons.push("体重を直してください。");
      if (creatinine.state === "empty") reasons.push("血清クレアチニン値を入力してください。");
      else if (creatinine.state !== "ok") reasons.push("血清クレアチニン値を直してください。");
      reason.textContent = reasons.join(" ");

      caution.hidden = !(creatinine.state === "ok" && belowZeroPointSix(creatinine));

      if (reasons.length > 0) {
        showResult("");
        setCalcValue("weight", "");
        setCalcValue("serum", "");
        setCalcValue("result", "");
        processBox.hidden = true;
        return;
      }
      const shown = format(clearanceHundredths(weight, creatinine, sex, age));
      showResult(shown);
      // 計算過程の値は、上の計算に使った値と結果をそのまま入れる（同じ値を別に計算し直さない）
      setCalcValue("weight", weight.text);
      setCalcValue("serum", creatinine.text);
      setCalcValue("result", shown);
      processBox.hidden = false;
    }

    weightInput.addEventListener("input", compute);
    creatinineInput.addEventListener("input", compute);
    compute();
  }

  // ポップアップで、その利用者の計算の断片を読み込んで開く。読み込み中の別の指定は無視する
  // （応答の順が入れ替わって、別の利用者の計算が出るのを防ぐ）。
  async function open(ptid) {
    if (loading) return;
    loading = true;
    try {
      // 共通部品の既定の選び方は、画面で先の入力欄（体重）を選ぶため使わず、血清クレアチニン値の欄へ移す
      const form = await popup.load(`${urlPrefix}${Number(ptid)}`, { initialize: setUp, focus: false });
      form?.querySelector('[data-creatinine-input="creatinine"]')?.focus();
    } finally {
      loading = false;
    }
  }

  window.CreatinineClearance = { open };
})();
