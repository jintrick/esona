// クレアチニンクリアランスの計算のポップアップ（docs/adr/0031）。
// window.CreatinineClearance.open(ptid) で、その利用者の計算のフォームの断片を読み込んでポップアップを開く。
// 計算・注意・結果のコピー欄の状態は、読み込んだ断片ごとに持つ。断片を入れ替えると、前の利用者の値・結果・処理は残らない。
// 性別・年齢・初期の体重は、サーバーが断片の data 属性に入れた i-MEDIC の値。結果は保持しない。
// 計算式は Excel（calculate.xlsm）と同じ Cockcroft-Gault 式: (140 − 年齢) × 体重 ÷ (72 × 血清クレアチニン値)、女性は 0.85 を掛ける。
// 数の読み取り・四捨五入・ポップアップは calc-popup.js（window.CalcPopup）が行う。
(() => {
  'use strict';
  const dialog = document.getElementById('creatinine-clearance-dialog');
  const content = document.getElementById('creatinine-clearance-content');
  if (!dialog || !content || !window.CalcPopup || !window.DialogContent || !window.FormMessages) return;
  const { parse, isInitial, roundScaled, format, setFieldMessage, reasonFor,
    showImported, setValues, copyValueParts, showCopyValue, createOpener } = window.CalcPopup;

  // 項目の名前（FormMessages が画面全体から探すため、呼び出すページの項目と重ならない名前にする）
  const KEY_WEIGHT = 'creatinine-clearance-weight';
  const KEY_SERUM = 'creatinine-clearance-serum';

  const TEN = BigInt(10);

  // 0.6 未満か。値 = digits / 10^scale なので、10 × digits < 6 × 10^scale と比べる。
  function belowZeroPointSix(value) {
    return TEN * value.digits < BigInt(6) * TEN ** BigInt(value.scale);
  }

  // 結果 = (140 − 年齢) × 体重 ÷ (72 × 血清クレアチニン値)。女性は × 0.85（= 85 ÷ 100）。
  // 戻り値は小数第2位への四捨五入（0.5 は上へ）の結果を、100 倍した整数。
  function clearanceHundredths(weight, creatinine, sex, age) {
    let numerator = BigInt(140 - age) * weight.digits * TEN ** BigInt(creatinine.scale);
    let denominator = BigInt(72) * creatinine.digits * TEN ** BigInt(weight.scale);
    if (sex === '女') {
      numerator *= BigInt(85);
      denominator *= BigInt(100);
    }
    return roundScaled(numerator, denominator, 2);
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
    const result = copyValueParts(root);
    const processBox = root.querySelector('[data-creatinine-process]');

    const initialWeight = parse(root.dataset.initialWeight || '');

    function compute() {
      const weight = parse(weightInput.value);
      const creatinine = parse(creatinineInput.value);
      setFieldMessage(KEY_WEIGHT, weight);
      setFieldMessage(KEY_SERUM, creatinine);
      showImported(weightField, weightSource, isInitial(weight, initialWeight), initialWeight);

      const reasons = [];
      if (sex !== '男' && sex !== '女') reasons.push('i-MEDIC に性別が無いため、計算できません。');
      if (!Number.isInteger(age)) reasons.push('i-MEDIC に生年月日が無いため、計算できません。');
      if (weight.state !== 'ok') reasons.push(reasonFor('体重', weight));
      if (creatinine.state !== 'ok') reasons.push(reasonFor('血清クレアチニン値', creatinine));
      reason.textContent = reasons.join(' ');

      caution.hidden = !(creatinine.state === 'ok' && belowZeroPointSix(creatinine));

      if (reasons.length > 0) {
        showCopyValue(result, '');
        setValues(root, 'weight', '');
        setValues(root, 'serum', '');
        setValues(root, 'result', '');
        processBox.hidden = true;
        return;
      }
      const shown = format(clearanceHundredths(weight, creatinine, sex, age), 2);
      showCopyValue(result, shown);
      // 計算過程の値は、上の計算に使った値と結果をそのまま入れる（同じ値を別に計算し直さない）
      setValues(root, 'weight', weight.text);
      setValues(root, 'serum', creatinine.text);
      setValues(root, 'result', shown);
      processBox.hidden = false;
    }

    weightInput.addEventListener('input', compute);
    creatinineInput.addEventListener('input', compute);
    compute();
  }

  window.CreatinineClearance = {
    open: createOpener({
      dialog,
      urlPrefix: content.dataset.creatinineUrlPrefix || '',
      initialize: setUp,
      // 共通部品の既定の選び方は、画面で先の入力欄（体重）を選ぶため使わず、血清クレアチニン値の欄へ移す
      focusAfterLoad: (form) => form?.querySelector('[data-creatinine-input="creatinine"]')?.focus(),
    }),
  };

  // ページに置いたボタン（data-creatinine-open="利用者の ptid"）から開く。
  for (const button of document.querySelectorAll('[data-creatinine-open]')) {
    button.addEventListener('click', () => window.CreatinineClearance.open(Number(button.dataset.creatinineOpen)));
  }
})();
