// ui.form_rows と同じ組み立ての、テスト用の可変行。
const row = (name, index, values = {}) => `
  <li data-row>
    <div class="form-field" id="item-${name}-${index}-item">
      <div class="form-field__controls"><input name="${name}-${index}-item" value="${values.item ?? ""}"></div>
    </div>
    <button type="button" data-row-remove>削除</button>
  </li>`;

export const formRows = (name, rows) => `
  <div data-form-rows="${name}">
    <ol>${rows.map((values, index) => row(name, index, values)).join("")}</ol>
    <template data-row-template>${row(name, "__index__")}</template>
    <button type="button" data-row-add>追加</button>
  </div>`;
