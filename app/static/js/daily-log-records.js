// 施設業務日誌の一覧の「新規作成」。フロアは一覧の切り替えで選んでいるものを使い、日付を選ぶポップアップを開く。
// 次へ進む前に GET /daily_log/open で日誌の有無を確かめ、あれば移らずに修正への案内を出す（docs/ui-guidelines.md 6.2）。
(() => {
  const TOAST_ID = "daily-log-create";
  const button = document.querySelector("[data-daily-log-create]");
  const dialog = document.querySelector("[data-daily-log-dialog]");
  if (!button || !dialog) return;

  const floorLabel = dialog.querySelector("[data-daily-log-floor]");
  const openForm = dialog.querySelector("[data-daily-log-open]");
  const dateInput = openForm.querySelector('input[name="date"]');
  const existsBox = dialog.querySelector("[data-daily-log-exists]");
  const editLink = dialog.querySelector("[data-daily-log-edit]");
  const configured = JSON.parse(button.dataset.floors || "[]");
  const switcher = document.querySelector('[data-switch-rows="#daily-log-rows"]');

  let currentFloor = "";
  let pending = null; // 進行中の問い合わせの AbortController

  // 閉じる操作は FormWizard.requestClose を通す（docs/ui-guidelines.md 6.4）。
  window.FormWizard?.guardDialog(dialog);

  function warn(text) {
    window.Toast.show({ kind: "warning", text, id: TOAST_ID });
  }

  function cancelPending() {
    if (pending) {
      pending.abort();
      pending = null;
    }
  }

  function hideExists() {
    existsBox.hidden = true;
  }

  function selectedFloor() {
    return switcher?.querySelector('input[type="radio"]:checked')?.value ?? "";
  }

  button.addEventListener("click", () => {
    const floor = selectedFloor();
    if (configured.length === 0) {
      warn("フロアが設定されていないため、日誌を作れません。管理者に設定を頼んでください。");
      return;
    }
    if (floor === "") {
      warn("日誌を作るフロアを、フロアの切り替えで選んでください。");
      return;
    }
    if (!configured.includes(floor)) {
      warn(`「${floor}」はフロアの設定に無いため、日誌を作れません。管理者に設定を頼んでください。`);
      return;
    }
    window.Toast.dismiss(TOAST_ID);
    cancelPending();
    currentFloor = floor;
    floorLabel.textContent = floor;
    dateInput.value = dateInput.defaultValue;
    hideExists();
    if (!dialog.open) dialog.showModal();
    dateInput.focus();
  });

  // 日付を変えたら、前の確認の結果は使わない。
  dateInput.addEventListener("input", () => {
    cancelPending();
    hideExists();
  });

  // 閉じたら、進行中の確認を止める。閉じた後に画面が移ったり、警告が出たりしないようにする。
  dialog.addEventListener("close", () => {
    cancelPending();
    hideExists();
  });

  openForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!openForm.reportValidity()) return;
    cancelPending();
    hideExists();
    const controller = new AbortController();
    pending = controller;
    const params = new URLSearchParams({ floor: currentFloor, date: dateInput.value });
    fetch(`/daily_log/open?${params}`, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    })
      .then((response) => {
        if (!response.ok) throw new Error(`状態 ${response.status}`);
        return response.json();
      })
      .then((result) => {
        if (controller.signal.aborted) return;
        pending = null;
        if (typeof result.url !== "string") throw new Error("行き先が返りませんでした。");
        if (result.exists) {
          editLink.href = result.url;
          existsBox.hidden = false;
        } else {
          window.location.assign(result.url);
        }
      })
      .catch((error) => {
        // 中止（閉じた・日付を変えた・次を押した）は、警告を出さずに終える。
        if (controller.signal.aborted || error.name === "AbortError") return;
        pending = null;
        warn("日誌を確認できませんでした。接続を確認して、もう一度押してください。");
      });
  });

  // 入力画面から「戻る」で、ポップアップが開いたまま復元されたときは閉じる。
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && dialog.open) window.FormWizard?.requestClose(dialog);
  });
})();
