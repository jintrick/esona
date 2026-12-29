// クレアチニンクリアランスの計算の固定の URL のページ（docs/adr/0031）。利用者選択の行を押すと、その利用者の計算をポップアップで開く。
// 利用者選択の動きは resident-choice.js、ポップアップは creatinine-clearance.js。ページは移らない。
(() => {
  'use strict';
  const picker = document.querySelector('[data-resident-choice]');
  if (!picker || !window.ResidentChoice || !window.CreatinineClearance) return;
  window.ResidentChoice.initialize(picker);
  picker.addEventListener('resident-selected', (event) => {
    window.CreatinineClearance.open(event.detail);
  });
})();
