// ホームで最後に表示したグループ（タブ）の番号を、ブラウザーの Cookie（esona_home_group）に覚える。
// 読むのはサーバー（app/home_groups.py）。書くのはここだけ。属性は floor-memory.js と同じ。
(() => {
  const MAX_AGE_SECONDS = 400 * 24 * 60 * 60;

  // 「戻る」で表示したときも、表示しているページを覚え直す。
  window.addEventListener("pageshow", () => {
    const page = document.querySelector("[data-home-group]");
    if (!page) return;
    document.cookie = "esona_home_group=" + encodeURIComponent(page.dataset.homeGroup)
      + "; Path=/; Max-Age=" + MAX_AGE_SECONDS + "; SameSite=Lax";
  });
})();
