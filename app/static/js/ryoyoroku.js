// 療養録（完全版）のポップアップ（docs/adr/0031）。window.Ryoyoroku.open(ptid) で、その利用者の断片を読み込んで開く。
// 読み込み中の別の指定は無視する（応答の順が入れ替わって別の利用者の療養録が表示されるのを防ぐ）。
(() => {
  'use strict';
  const dialog = document.getElementById('ryoyoroku-dialog');
  const content = document.getElementById('ryoyoroku-content');
  if (!dialog || !content || !window.DialogContent) return;

  const popup = window.DialogContent.attach(dialog);
  let loading = false;

  async function open(ptid) {
    if (loading) return;
    loading = true;
    try {
      await popup.load(`${content.dataset.ryoyorokuUrlPrefix}${Number(ptid)}`, { focus: false });
      dialog.querySelector('form[method="dialog"] button')?.focus();
    } finally {
      loading = false;
    }
  }

  for (const button of document.querySelectorAll('[data-ryoyoroku-open]')) {
    button.addEventListener('click', () => open(Number(button.dataset.ryoyorokuOpen)));
  }

  window.Ryoyoroku = { open };
})();
