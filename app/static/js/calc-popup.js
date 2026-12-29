// 計算のポップアップの共通部品（docs/adr/0031、docs/ui-guidelines.md 6.12）。
// クレアチニンクリアランスの計算（creatinine-clearance.js）と BMI の計算（bmi.js）が使う。全ページの共通ではなく、計算の断片を含むページだけで読む。
// 値は「整数の桁（digits）÷ 10^小数の桁数（scale）」で持ち、BigInt で計算する。浮動小数点は使わない。
(() => {
  'use strict';
  const TEN = BigInt(10);

  // 空・数値でない・0以下を分けて判定する。全角の数字は NFKC で半角にそろえてから読む。
  function parse(raw) {
    const text = String(raw ?? '').normalize('NFKC').trim();
    if (text === '') return { state: 'empty' };
    // 整数部か小数部の一方の省略（.5・5.）は受け付ける（app/value_parsing.py の parse_number_value と同じ）
    const match = /^(-?)(?:([0-9]+)(?:\.([0-9]*))?|\.([0-9]+))$/.exec(text);
    if (!match) return { state: 'invalid' };
    const whole = match[2] ?? '';
    const fraction = match[3] ?? match[4] ?? '';
    const digits = BigInt(match[1] ? '-' + (whole + fraction || '0') : (whole + fraction || '0'));
    if (digits <= BigInt(0)) return { state: 'nonpositive' };
    return { state: 'ok', digits, scale: fraction.length, text };
  }

  // 同じ値か（50.0 と 50 は同じ。桁を揃えて整数どうしで比べる）
  function sameValue(a, b) {
    const scale = Math.max(a.scale, b.scale);
    return a.digits * TEN ** BigInt(scale - a.scale) === b.digits * TEN ** BigInt(scale - b.scale);
  }

  // 画面を開いたときの i-MEDIC の値と同じか。初期値が空のときは、空のままのときだけ同じとする。
  function isInitial(current, initial) {
    if (initial.state === 'empty') return current.state === 'empty';
    return current.state === 'ok' && initial.state === 'ok' && sameValue(current, initial);
  }

  // 正の数 numerator ÷ denominator を 10^places 倍し、小数の次の桁で四捨五入する（0.5 は上へ）。戻り値は整数。
  function roundScaled(numerator, denominator, places) {
    const scaled = numerator * TEN ** BigInt(places);
    return (BigInt(2) * scaled + denominator) / (BigInt(2) * denominator);
  }

  // 10^places 倍の整数を、小数 places 桁の十進数の文字列にする。末尾の 0 は省く（places=1: 221 → 22.1、220 → 22）。
  function format(scaledInteger, places) {
    if (places === 0) return String(scaledInteger);
    const unit = TEN ** BigInt(places);
    const whole = scaledInteger / unit;
    const fraction = String(scaledInteger % unit).padStart(places, '0').replace(/0+$/, '');
    return fraction ? `${whole}.${fraction}` : `${whole}`;
  }

  const FIELD_MESSAGE = {
    invalid: '数値を入力してください。',
    nonpositive: '0より大きい値を入力してください。',
  };

  // 項目の下の誤りを、入力の判定と同じ id（calc）で表示する・消去する（docs/ui-guidelines.md 6.3）。
  function setFieldMessage(key, parsed) {
    if (parsed.state === 'invalid' || parsed.state === 'nonpositive') {
      window.FormMessages.set(key, { kind: 'error', text: FIELD_MESSAGE[parsed.state], id: 'calc' });
    } else {
      window.FormMessages.clear(key, 'calc');
    }
  }

  // 結果が表示されない理由の一文。項目名を先頭に付ける。
  function reasonFor(label, parsed) {
    return parsed.state === 'empty' ? `${label}を入力してください。` : `${label}を直してください。`;
  }

  // 測定日の表示。値が画面を開いたときのままのあいだだけ、項目に「取り込んだ値」の印と測定日を表示する。
  function showImported(field, source, unchanged, initial) {
    field.classList.toggle('imported', unchanged && initial.state !== 'empty');
    if (source) source.hidden = !unchanged;
  }

  // 計算過程の値の要素（data-calc-value="名前"）に文字を設定する。式の並びは断片のテンプレートが持つ。
  function setValues(root, name, text) {
    for (const el of root.querySelectorAll(`[data-calc-value="${name}"]`)) el.textContent = text;
  }

  // 結果を示す copy_value（ui.copy_value）の要素を集める。
  function copyValueParts(root) {
    const output = root.querySelector('[data-copy-text]');
    return {
      output,
      unit: output.querySelector('.unit'),
      number: output.querySelector('[data-copy-value-number]'),
      button: root.querySelector('[data-copy-trigger]'),
      status: root.querySelector('[data-copy-status]'),
    };
  }

  // 結果の数値を設定する。単位は output の data-unit を使い、結果が無いときは単位も空にする。
  function showCopyValue(parts, number) {
    parts.number.textContent = number;
    parts.unit.textContent = number === '' ? '' : parts.output.dataset.unit;
    parts.button.disabled = number === '';
    if (parts.status) parts.status.textContent = '';
  }

  // ポップアップを作る。open(ptid) は、その利用者の計算の断片を読み込んで開く。
  // 読み込み中の別の指定は無視する（応答の順が入れ替わって、別の利用者の計算が表示されるのを防ぐ）。
  // initialize は断片の読み込みのたびに呼ばれ、断片ごとに計算を付ける。focusAfterLoad は読み込んだ断片の中の欄へ移る。
  function createOpener({ dialog, urlPrefix, initialize, focusAfterLoad }) {
    const popup = window.DialogContent.attach(dialog);
    let loading = false;
    return async function open(ptid) {
      if (loading) return;
      loading = true;
      try {
        const form = await popup.load(`${urlPrefix}${Number(ptid)}`, { initialize, focus: false });
        focusAfterLoad?.(form);
      } finally {
        loading = false;
      }
    };
  }

  window.CalcPopup = {
    parse, sameValue, isInitial, roundScaled, format,
    setFieldMessage, reasonFor, showImported, setValues,
    copyValueParts, showCopyValue, createOpener,
  };
})();
