// BMI の計算のポップアップ（docs/adr/0031）。window.Bmi.open(ptid) で、その利用者の計算の断片を読み込んで開く。
// BMI = 体重(kg) ÷ (身長(m) × 身長(m))。小数第1位へ四捨五入する。
// 整数の桁の比で計算する（体重 = 体重の桁 ÷ 10^体重の小数の桁、身長も同じ）。浮動小数点は使わない。
// 数の読み取り・四捨五入・ポップアップは calc-popup.js（window.CalcPopup）が行う。
(() => {
  'use strict';
  const dialog = document.getElementById('bmi-dialog');
  const content = document.getElementById('bmi-content');
  if (!dialog || !content || !window.CalcPopup || !window.DialogContent || !window.FormMessages) return;
  const { parse, isInitial, roundScaled, format, setFieldMessage, reasonFor,
    showImported, setValues, copyValueParts, showCopyValue, createOpener } = window.CalcPopup;

  // 項目の名前（FormMessages が画面全体から探すため、呼び出すページの項目と重ならない名前にする）
  const KEY_WEIGHT = 'bmi-weight';
  const KEY_HEIGHT = 'bmi-height';

  const TEN = BigInt(10);

  // 断片の中の計算を、その断片の要素にだけ付ける（initialize には .dialog__content が渡る）。
  function setUp(content) {
    const root = content.querySelector('[data-bmi]');
    if (!root) return;
    const weightInput = root.querySelector('[data-calc-input="weight"]');
    const heightInput = root.querySelector('[data-calc-input="height"]');
    const weightField = weightInput.closest('.form-field');
    const heightField = heightInput.closest('.form-field');
    const weightSource = root.querySelector('[data-weight-source]');
    const heightSource = root.querySelector('[data-height-source]');
    const reason = root.querySelector('[data-calc-reason]');
    const result = copyValueParts(root);
    const processBox = root.querySelector('[data-calc-process]');

    const initialWeight = parse(root.dataset.initialWeight || '');
    const initialHeight = parse(root.dataset.initialHeight || '');

    function compute() {
      const weight = parse(weightInput.value);
      const height = parse(heightInput.value);
      setFieldMessage(KEY_WEIGHT, weight);
      setFieldMessage(KEY_HEIGHT, height);
      showImported(weightField, weightSource, isInitial(weight, initialWeight), initialWeight);
      showImported(heightField, heightSource, isInitial(height, initialHeight), initialHeight);

      const reasons = [];
      if (weight.state !== 'ok') reasons.push(reasonFor('体重', weight));
      if (height.state !== 'ok') reasons.push(reasonFor('身長', height));
      reason.textContent = reasons.join(' ');

      if (reasons.length > 0) {
        showCopyValue(result, '');
        setValues(root, 'weight', '');
        setValues(root, 'height_m', '');
        setValues(root, 'result', '');
        processBox.hidden = true;
        return;
      }
      // BMI × 10 の整数 = (体重の桁 × 10^(2 × 身長の小数の桁 + 4)) ÷ (10^体重の小数の桁 × 身長の桁²) × 10。身長は cm のため 100² を 10^4 で表す。
      const numerator = weight.digits * TEN ** BigInt(2 * height.scale + 4);
      const denominator = TEN ** BigInt(weight.scale) * height.digits * height.digits;
      const shown = format(roundScaled(numerator, denominator, 1), 1);
      showCopyValue(result, shown);
      // 計算過程の値は、上の計算に使った値をそのまま設定する。身長の m は cm の桁を 10^2 で割った値（150.0 cm → 1.5）。
      setValues(root, 'weight', weight.text);
      setValues(root, 'height_m', format(height.digits, height.scale + 2));
      setValues(root, 'result', shown);
      processBox.hidden = false;
    }

    weightInput.addEventListener('input', compute);
    heightInput.addEventListener('input', compute);
    compute();
  }

  // 空の欄があれば、その欄へ移る。両方あれば、結果のコピーのボタンへ移る。
  function focusAfterLoad(form) {
    if (!form) return;
    const weight = form.querySelector('[data-calc-input="weight"]');
    const height = form.querySelector('[data-calc-input="height"]');
    if (weight && weight.value.trim() === '') weight.focus();
    else if (height && height.value.trim() === '') height.focus();
    else form.querySelector('[data-copy-trigger]')?.focus();
  }

  window.Bmi = {
    open: createOpener({
      dialog,
      urlPrefix: content.dataset.bmiUrlPrefix || '',
      initialize: setUp,
      focusAfterLoad,
    }),
  };

  // ページに置いたボタン（data-bmi-open="利用者の ptid"）から開く。
  for (const button of document.querySelectorAll('[data-bmi-open]')) {
    button.addEventListener('click', () => window.Bmi.open(Number(button.dataset.bmiOpen)));
  }
})();
