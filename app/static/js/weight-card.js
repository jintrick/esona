// 体重推移表（/weights/）の行を押すと、その利用者の体重の推移のカードをポップアップで開く（/weights/{ptid}）。
// 利用者のページなどでは、data-weight-open="利用者の ptid" のボタンで同じカードを開く。
// 行の余白でも、氏名のボタンでも開く。ページは移らないので、フロア・検索・並べ替えは開く前のまま。
// 期間は、開いている間と次に開いたカードに引き継ぐ（最初は1か月）。画面を開き直すと1か月に戻る。
// 読み込み中に別の行を押しても開き直さない（応答の順が入れ替わって別の利用者のカードが出るのを防ぐ）。
(() => {
  'use strict';
  const table = document.getElementById('weight-list');
  const dialog = document.getElementById('weight-dialog');
  const content = document.getElementById('weight-card-content');
  if (!dialog || !content || !window.DialogContent) return;

  const popup = window.DialogContent.attach(dialog);
  let range = '1m';
  let loading = false;

  // 選んだ期間の表示へ合わせる。期間の切り替えは、カードの中だけで効く。
  function applyRange(root) {
    for (const section of root.querySelectorAll('[data-weight-period]')) {
      section.hidden = section.dataset.weightPeriod !== range;
    }
    const checked = root.querySelector('input[name="weight-range"][value="' + range + '"]');
    if (checked) checked.checked = true;
  }

  function initialize(root) {
    applyRange(root);
    if (window.DataTable) window.DataTable.initialize(root);
  }

  content.addEventListener('change', (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement) || input.name !== 'weight-range' || !input.checked) return;
    range = input.value;
    applyRange(content);
  });

  // 「印刷」は、選んでいる期間で、その利用者のみを対象とする印刷用のページを開く。
  content.addEventListener('click', (event) => {
    const button = event.target.closest('[data-weight-print]');
    if (!button) return;
    window.location.href = '/weights/print?kind=individual&ptids=' + encodeURIComponent(button.dataset.weightPrint)
      + '&period=' + encodeURIComponent(range);
  });

  // 行を押すと開く先は、行の data-row-link（data-table.js が rowlink:open を出す）。ページは移さないので、既定の動きを止める。
  table?.addEventListener('rowlink:open', (event) => {
    event.preventDefault();
    open(event.detail.url);
  });

  for (const button of document.querySelectorAll('[data-weight-open]')) {
    button.addEventListener('click', () => open('/weights/' + Number(button.dataset.weightOpen)));
  }

  async function open(url) {
    if (loading) return;
    loading = true;
    try {
      await popup.load(url, { focus: false, initialize });
      // 閉じるボタンへフォーカスを置く（枠の中の入力へ移さない）
      dialog.querySelector('form[method="dialog"] button')?.focus();
    } finally {
      loading = false;
    }
  }
})();
