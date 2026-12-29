// 処方薬の表のポップアップ（docs/adr/0031）。window.Prescriptions.open(ptid) で、その利用者の表の断片を読み込んで開く。
// 期間の移動は、同じポップアップに断片を読み込み直す。ページの URL の as_of は、断片の URL へ渡す。
// 読み込み中の別の操作は無視する（応答の順が入れ替わって別の利用者の表が出るのを防ぐ）。
(() => {
  'use strict';
  const dialog = document.getElementById('prescriptions-dialog');
  const content = document.getElementById('prescriptions-content');
  if (!dialog || !content || !window.DialogContent) return;

  const popup = window.DialogContent.attach(dialog);
  let current = null;
  let loading = false;

  async function load(ptid, page) {
    if (loading) return;
    loading = true;
    current = ptid;
    try {
      const params = new URLSearchParams({ page: String(page) });
      const asOf = new URLSearchParams(window.location.search).get('as_of');
      if (asOf !== null) params.set('as_of', asOf);
      await popup.load(`${content.dataset.prescriptionsUrlPrefix}${Number(ptid)}?${params}`, { focus: false });
      dialog.querySelector('form[method="dialog"] button')?.focus();
    } finally {
      loading = false;
    }
  }

  content.addEventListener('click', (event) => {
    const button = event.target.closest('[data-prescriptions-page]');
    if (button && !button.disabled) load(current, Number(button.dataset.prescriptionsPage));
  });

  for (const button of document.querySelectorAll('[data-prescriptions-open]')) {
    button.addEventListener('click', () => load(Number(button.dataset.prescriptionsOpen), 0));
  }

  window.Prescriptions = { open: (ptid) => load(ptid, 0) };
})();
