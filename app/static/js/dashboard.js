// ui.button の JSON 化された data-picker-url で、利用者を選ぶポップアップを開く。
// 利用者選択のコンポーネント（resident-choice.js）で選ばれた人は、断片の data-records-slug の帳票の一覧へ移る。
// 閉じてもダッシュボードは何も変わらない。
(() => {
  const dialog = document.querySelector("[data-picker-dialog]");
  const content = dialog?.querySelector("[data-picker-dialog-content]");
  if (!dialog || !content) return;
  // 読み込みに失敗して showError だけで開いたときも、閉じる操作を requestClose に通す。
  const popup = window.DialogContent.attach(dialog);

  // 選ばれた人（内部キー ptid）を、押した帳票のその利用者の一覧へ移す。帳票は取得した断片が持つ。
  content.addEventListener("resident-selected", (event) => {
    const slug = event.target.closest("[data-records-slug]")?.dataset.recordsSlug;
    if (!slug) return;
    window.location.assign(`/residents/${event.detail}/${slug}`);
  });

  document.addEventListener("click", async (event) => {
    const button = event.target.closest?.("[data-picker-url]");
    if (!button) return;
    try {
      const pickerUrlJson = button.dataset.pickerUrl;
      if (!pickerUrlJson) throw new Error("利用者の一覧を読み込めませんでした。");
      const pickerUrl = JSON.parse(pickerUrlJson);
      if (typeof pickerUrl !== "string" || !pickerUrl) {
        throw new Error("利用者の一覧を読み込めませんでした。");
      }
      await popup.load(pickerUrl, { initialize: (root) => window.ResidentChoice.initialize(root) });
    } catch (error) {
      popup.showError(error.message || "利用者の一覧を読み込めませんでした。");
    }
  });
})();
