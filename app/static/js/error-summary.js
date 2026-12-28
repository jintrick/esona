// 画面上部の誤りの一覧（ui.error_summary）を、可変行の削除・復元・並べ替えに合わせる（window.ErrorSummary）。
//
// 行の番号は付け直されるので、各リンクの行き先は、開いた時点の要素そのものを覚えておく。
// 画面に無い行の誤りは一覧から外し（行が戻れば元の順序で戻す）、残った行のリンクは今の id に直す。
(() => {
  const initialized = new WeakSet();

  function setUp(container) {
    const summary = container.querySelector('[data-ui="error_summary"]');
    if (!summary || initialized.has(summary)) return;
    initialized.add(summary);
    const list = summary.querySelector("ul");
    const items = Array.from(summary.querySelectorAll("li")).map((item) => {
      const link = item.querySelector('a[href^="#"]');
      const id = link?.getAttribute("href").slice(1);
      return { item, link, target: id ? container.querySelector(`[id="${id}"]`) : null };
    });

    function refresh() {
      for (const { item, link, target } of items) {
        if (target && !container.contains(target)) {
          item.remove();
          continue;
        }
        if (target) link.setAttribute("href", `#${target.id}`);
        list.append(item);
      }
      const count = list.querySelectorAll("li").length;
      const output = summary.querySelector("[data-error-count]");
      if (output) output.textContent = String(count);
      summary.hidden = count === 0;
      const notice = container.querySelector("[data-error-notice]");
      if (notice) notice.hidden = count === 0;
    }

    for (const type of ["row-removed", "row-restored", "row-moved"]) container.addEventListener(type, refresh);
  }

  function initialize(host = document) {
    for (const container of host.querySelectorAll("[data-print-form], [data-error-scope]")) setUp(container);
  }

  window.ErrorSummary = { initialize };
})();
