// 利用者選択のコンポーネント（app/resident_picker.py）。全ページ共通で、base.html が dialog-content.js の後に読み込む。
// ボタンを押すと共通の枠に一覧を読み込み、検索・フロア・ページの切り替え・選択を扱う。
// 対象・順序・列・ページの人数はサーバーが決めて HTML に持たせ、ここは選び方の名前を知らない。
// 全員の行を受け取ってから絞り込むので、ページに区切っても全員から探せる。
(() => {
  function setUp(root) {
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

    function matching() {
      const ward = radios.find((radio) => radio.checked)?.value ?? "";
      // body.rows は、見出しで並べ替えた後の今の順
      return Array.from(body.rows).filter((row) => (query.empty
        ? row.dataset.listed === "1" && (ward === "" || row.dataset.ward === ward)
        : query.matches(people.get(row))));
    }

    function draw() {
      const hits = matching();
      const pages = pageSize ? Math.max(1, Math.ceil(hits.length / pageSize)) : 1;
      page = Math.min(page, pages - 1);
      const shown = new Set(pageSize ? hits.slice(page * pageSize, (page + 1) * pageSize) : hits);
      for (const row of body.rows) row.hidden = !shown.has(row);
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

    window.Incremental.attach(root.querySelector("[data-choice-query]"), (value) => {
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
    // 行き先は氏名のリンクだけ。行の余白を押したときも、そのリンクを押したことにする。
    body.addEventListener("click", (event) => {
      const link = event.target.closest("a");
      if (!link) {
        event.target.closest("tr")?.querySelector("a")?.click();
      } else if (root.hasAttribute("data-continues")) {
        event.preventDefault();
        window.DialogContent.load(link, link.href);
      }
    });
  }

  window.DialogContent.register("[data-resident-choice]", (content) => {
    for (const root of content.querySelectorAll("[data-resident-choice]")) setUp(root);
  });

  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-resident-picker-url]");
    if (button) window.DialogContent.load(button, JSON.parse(button.dataset.residentPickerUrl));
  });
})();
