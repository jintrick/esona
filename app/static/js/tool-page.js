// ツールの固定の URL のページ（docs/adr/0031）。利用者選択の行を押すと、ページの data-tool-popup に書かれた計算のポップアップを開く。
// 利用者選択の動きは resident-choice.js、ポップアップは各計算の js（creatinine-clearance.js・bmi.js）。ページの URL は変わらない。
(() => {
  'use strict';
  const page = document.querySelector('[data-tool-page]');
  const picker = page?.querySelector('[data-resident-choice]');
  const popup = window.CalcPopup && window.ResidentChoice && window[page?.dataset.toolPopup];
  if (!picker || !popup) return;
  window.ResidentChoice.initialize(picker);
  picker.addEventListener('resident-selected', (event) => {
    popup.open(event.detail);
  });
})();
