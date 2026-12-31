// 利用者選択のコンポーネント（app/resident_picker.py）の動き。base.html が全ページで読み込む。
// ページに最初からある一覧は読み込み時に初期化する。後から差し込んだ断片は ResidentChoice.initialize(root) で初期化する。
// 行が data-row-link（href で渡された URL）を持つときは data-table.js がその URL を開く。持たなければ resident-selected で ptid を返す。
(() => {
  if (window.ResidentChoice) return;
  const initialized = new WeakSet();
  const refreshers = new WeakMap();

  function setUp(root) {
    if (initialized.has(root)) return;
    initialized.add(root);
    window.DataTable.initialize(root);
    const table = root.querySelector("table");
    const body = table.tBodies[0];
    const count = root.querySelector("[data-choice-count]");
    const note = root.querySelector("[data-choice-note]");
    const radios = Array.from(root.querySelectorAll("[role=radiogroup] input[type=radio]"));
    const previous = root.querySelector("[data-page-prev]");
    const next = root.querySelector("[data-page-next]");
    const status = root.querySelector("[data-page-status]");
    const pageSize = Number(root.dataset.pageSize);
    const people = new Map(Array.from(body.rows).map((row) => [
      row, window.Incremental.person(row.dataset.id, row.dataset.kana),
    ]));
    let query = window.Incremental.query("");
    let page = 0;

    const optionsOf = (row) => (row.dataset.options ?? "").split(" ").filter(Boolean);
    // 追加の選択肢（ExtraOption）が選ばれていれば、その値。フロアと「すべて」なら null。
    const optionOf = (radio) => (radio?.hasAttribute("data-floor-memory-skip") ? radio.value : null);

    // 追加の選択肢で並べている人は、文字を薄くせず、居室の欄に退所日を表示しない。
    function markRows() {
      const option = query.empty ? optionOf(radios.find((radio) => radio.checked)) : null;
      for (const row of body.rows) {
        const inOption = option !== null && optionsOf(row).includes(option);
        row.classList.toggle("is-muted", row.dataset.faded === "1" && !inOption);
        const away = row.querySelector("[data-away]");
        if (away) away.hidden = inOption;
      }
    }

    function matching() {
      const chosen = radios.find((radio) => radio.checked);
      const ward = chosen?.value ?? "";
      const option = optionOf(chosen);
      // body.rows は、見出しで並べ替えた後の今の順
      return Array.from(body.rows).filter((row) => (query.empty
        ? option !== null ? optionsOf(row).includes(option) : row.dataset.listed === "1" && (ward === "" || row.dataset.ward === ward)
        : query.matches(people.get(row))));
    }

    function draw() {
      const hits = matching();
      const pages = pageSize ? Math.max(1, Math.ceil(hits.length / pageSize)) : 1;
      page = Math.min(page, pages - 1);
      const shown = new Set(pageSize ? hits.slice(page * pageSize, (page + 1) * pageSize) : hits);
      for (const row of body.rows) row.hidden = !shown.has(row);
      markRows();
      count.textContent = String(hits.length);
      root.classList.toggle("picker--searching", !query.empty);
      note.hidden = query.empty;
      note.textContent = query.empty ? "" : hits.length === 0 ? "一致する方がいません。" : root.dataset.searchNote;
      if (!pageSize) return;
      status.textContent = `${page + 1} / ${pages} ページ`;
      previous.disabled = page === 0;
      next.disabled = page === pages - 1;
    }

    function restart() {
      page = 0;
      draw();
    }

    const field = window.Incremental.attach(root.querySelector("[data-choice-query]"), (value) => {
      query = value;
      restart();
    });
    for (const radio of radios) radio.addEventListener("change", restart);
    // data-table.js が見出しのボタンで並べ替えた後に、ここへ伝わる
    table.tHead.addEventListener("click", (event) => {
      if (event.target.closest(".data-table__sort")) restart();
    });
    previous?.addEventListener("click", () => {
      page -= 1;
      draw();
    });
    next?.addEventListener("click", () => {
      page += 1;
      draw();
    });
    body.addEventListener("click", (event) => {
      const row = event.target.closest("tr");
      if (!row || row.hidden || !body.contains(row) || row.dataset.rowLink) return;
      root.dispatchEvent(new CustomEvent("resident-selected", {
        bubbles: true,
        detail: Number(row.dataset.ptid),
      }));
    });
    refreshers.set(root, () => {
      const kept = page;
      field.refresh();
      page = kept;
      draw();
    });
  }

  function initialize(host = document) {
    const roots = [
      ...(host.matches?.("[data-resident-choice]") ? [host] : []),
      ...host.querySelectorAll("[data-resident-choice]"),
    ];
    for (const root of roots) setUp(root);
  }

  // 「戻る」で戻ったときは、今チェックされている選択肢と打った文字で絞り直す。
  window.addEventListener("pageshow", () => {
    for (const root of document.querySelectorAll("[data-resident-choice]")) refreshers.get(root)?.();
  });

  window.ResidentChoice = { initialize };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initialize());
  else initialize();
})();
