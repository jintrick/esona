// タブ（ui.tabs）が幅に収まらず横スクロールになるとき、開いたページのタブを見える位置に出す。全ページ共通で、base.html が読み込む。
(() => {
  'use strict';
  for (const tab of document.querySelectorAll('.tabs [aria-current=page]')) {
    tab.scrollIntoView({ block: 'nearest', inline: 'nearest', container: 'nearest' });
  }
})();
