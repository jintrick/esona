// 療養録（完全版）のポップアップ（docs/adr/0031）。window.Ryoyoroku.open(ptid) で、その利用者の断片を読み込んで開く。
// 読み込み中の別の指定は無視する（応答の順が入れ替わって別の利用者の療養録が表示されるのを防ぐ）。
// 断片の「印刷」は、ページを移動せず、印刷する中身を RecordActions.print で読み込み直して印刷する。
(() => {
  'use strict';
  const dialog = document.getElementById('ryoyoroku-dialog');
  const content = document.getElementById('ryoyoroku-content');
  if (!dialog || !content || !window.DialogContent) return;

  const popup = window.DialogContent.attach(dialog);
  let loading = false;
  const PRINT_TOAST_ID = 'ryoyoroku-print';

  async function open(ptid) {
    if (loading) return;
    loading = true;
    window.Toast.dismiss(PRINT_TOAST_ID);
    try {
      await popup.load(`${content.dataset.ryoyorokuUrlPrefix}${Number(ptid)}`, { focus: false });
      dialog.querySelector('form[method="dialog"] button')?.focus();
    } finally {
      loading = false;
    }
  }

  async function print(button) {
    window.Toast.dismiss(PRINT_TOAST_ID);
    // ポップアップを閉じた後や、別の利用者を開いた後は印刷しない。
    const isCurrent = () => dialog.open && button.isConnected;
    button.disabled = true;
    try {
      await window.RecordActions.print(button.dataset.ryoyorokuPrint, { host: dialog, isCurrent });
    } catch {
      // RecordActions の文は帳票の予定を前提にしているので、表示しない。
      if (isCurrent()) {
        window.Toast.show({
          kind: 'warning', id: PRINT_TOAST_ID,
          text: '療養録を印刷できませんでした。接続を確認して、もう一度「印刷」を押してください。',
        });
      }
    } finally {
      button.disabled = false;
    }
  }

  content.addEventListener('click', (event) => {
    const button = event.target.closest('[data-ryoyoroku-print]');
    if (button && !button.disabled) print(button);
  });

  for (const button of document.querySelectorAll('[data-ryoyoroku-open]')) {
    button.addEventListener('click', () => open(Number(button.dataset.ryoyorokuOpen)));
  }

  window.Ryoyoroku = { open };
})();
