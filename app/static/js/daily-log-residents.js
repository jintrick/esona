// 施設業務日誌の可変行の「利用者を選ぶ」。利用者選択をポップアップで開き、選んだ人の居室と氏名を、押した行に入れる。
(() => {
  const form = document.querySelector(".summary-editor form");
  const buttonTemplate = document.querySelector("[data-resident-button]");
  const dialog = document.querySelector("[data-resident-dialog]");
  if (!form || !buttonTemplate || !dialog) return;
  const popup = window.DialogContent.attach(dialog);
  let target = null;   // 選んだ人を入れる行。行の番号は削除で付け直されるので、要素で覚える。
  let latest = 0;
  let loading = false;

  function addButton(row) {
    const input = row.querySelector('[name$="-resident"]');
    input?.closest(".form-field__controls")?.append(document.importNode(buttonTemplate.content, true));
  }

  function fill(row, key, value) {
    const input = row.querySelector(`[name$="-${key}"]`);
    if (!input) return;
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }

  async function fetchResident(ptid) {
    try {
      const response = await fetch(`/daily_log/residents/${ptid}`, { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return await response.json();
    } catch {
      window.Toast.show({ kind: "warning", text: "利用者の情報を取得できませんでした。もう一度選んでください。", id: "daily-log-resident" });
      return null;
    }
  }

  form.querySelectorAll("[data-form-rows] [data-row]").forEach(addButton);
  form.addEventListener("row-added", (event) => addButton(event.detail));
  form.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-pick-resident]");
    // 読み込み中に受け付けると、遅れた応答で一覧が開き直し、後に押した行に入る。
    if (!button || loading) return;
    target = button.closest("[data-row]");
    latest += 1;
    loading = true;
    try {
      await popup.load(dialog.dataset.pickerUrl, {
        title: "利用者を選ぶ", initialize: (root) => window.ResidentChoice.initialize(root),
      });
    } finally {
      loading = false;
    }
  });

  popup.content.addEventListener("resident-selected", async ({ detail: ptid }) => {
    const row = target;
    const request = ++latest;
    const resident = await fetchResident(ptid);
    // 待つ間に、閉じた・別の行で開き直した・別の人を選んだ・行を削除した場合は、何もしない。
    if (!resident || request !== latest || !dialog.open || !row.isConnected) return;
    fill(row, "room", resident.room);
    fill(row, "resident", resident.name);
    popup.close();
  });
})();
