// 検温表・血圧測定表の印刷設定画面。
// 形式に応じた選択肢（曜日・SpO2）の表示切り替え、フロア×形式ごとの選択の保存・復元、曜日未選択時の送信抑止を行う。
(function () {
  'use strict';

  const STORAGE_KEY = 'esona_floor_vitals_prefs';

  function readPrefs() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch {
      return {};
    }
  }

  function writePrefs(prefs) {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
    } catch {
      // localStorage が使えない環境では保存しない
    }
  }

  function prefKey(ward, format) {
    return `${ward}::${format}`;
  }

  function selectedRadio(form, name) {
    const input = form.querySelector(`input[type="radio"][name="${name}"]:checked`);
    return input ? input.value : '';
  }

  function initialize(root = document) {
    const form = root.querySelector('[data-floor-vitals-form]');
    if (!form || form.dataset.floorVitalsInitialized) return;
    form.dataset.floorVitalsInitialized = '1';

    const rules = JSON.parse(form.dataset.formatRules || '{}');
    const weekdaysGroup = form.querySelector('[data-floor-vitals-weekdays]');
    const spo2Group = form.querySelector('[data-floor-vitals-spo2]');
    const errorBox = form.querySelector('[data-floor-vitals-error]');
    const weekdayInputs = [...form.querySelectorAll('input[type="checkbox"][name="weekdays"]')];
    const spo2Input = form.querySelector('input[type="checkbox"][name="spo2"]');

    function currentRule() {
      return rules[selectedRadio(form, 'format')] || { hasWeekdays: false, hasSpo2: false };
    }

    function applyVisibility() {
      const rule = currentRule();
      if (weekdaysGroup) weekdaysGroup.hidden = !rule.hasWeekdays;
      if (spo2Group) spo2Group.hidden = !rule.hasSpo2;
      if (!rule.hasWeekdays && errorBox) errorBox.hidden = true;
    }

    function loadForSelection() {
      const key = prefKey(selectedRadio(form, 'ward'), selectedRadio(form, 'format'));
      const saved = readPrefs()[key] || {};
      const savedWeekdays = Array.isArray(saved.weekdays) ? saved.weekdays : [];
      for (const input of weekdayInputs) {
        input.checked = savedWeekdays.includes(input.value);
      }
      if (spo2Input) {
        spo2Input.checked = Boolean(saved.spo2);
      }
      if (errorBox) errorBox.hidden = true;
    }

    function saveForSelection() {
      const key = prefKey(selectedRadio(form, 'ward'), selectedRadio(form, 'format'));
      const prefs = readPrefs();
      prefs[key] = {
        weekdays: weekdayInputs.filter((input) => input.checked).map((input) => input.value),
        spo2: Boolean(spo2Input && spo2Input.checked),
      };
      writePrefs(prefs);
    }

    form.addEventListener('change', (event) => {
      const target = event.target;
      if (!(target instanceof HTMLInputElement)) return;
      if (target.name === 'ward' || target.name === 'format') {
        applyVisibility();
        loadForSelection();
      } else if (target.name === 'weekdays' || target.name === 'spo2') {
        saveForSelection();
        if (target.name === 'weekdays' && weekdayInputs.some((input) => input.checked) && errorBox) {
          errorBox.hidden = true;
        }
      }
    });

    form.addEventListener('submit', (event) => {
      const rule = currentRule();
      if (rule.hasWeekdays && !weekdayInputs.some((input) => input.checked)) {
        event.preventDefault();
        if (errorBox) errorBox.hidden = false;
      }
    });

    applyVisibility();
    loadForSelection();
  }

  window.FloorVitals = { initialize };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => initialize());
  else initialize();
})();
