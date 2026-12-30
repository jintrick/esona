import { describe, expect, it } from "vitest";
import { validatePages, validateStyleguidePages } from "../../tools/ui-lint/htmlvalidate.mjs";

function pageWith(head, body) {
  return [
    "<!doctype html><html lang='ja'><head>",
    '<link rel="stylesheet" href="/static/css/tokens.css?v=1">',
    '<link rel="stylesheet" href="/static/css/base.css?v=1">',
    '<link rel="stylesheet" href="/static/css/components.css?v=1">',
    '<link rel="stylesheet" href="/static/css/icons.css?v=1">',
    head,
    '</head><body><script src="/static/js/data-table.js?v=1"></script>',
    body,
    "</body></html>",
  ].join("");
}

describe("rendered UI lint rules", () => {
  it("rejects inline styles, external resources, and undefined classes", async () => {
    const findings = await validatePages([{
      name: "invalid-fixture",
      html: pageWith(
        '<script src="https://example.invalid/app.js"></script>',
        '<div class="class-that-is-not-defined" style="color: red"></div>',
      ),
    }]);

    const rules = new Set(findings.map((finding) => finding.ruleId));
    expect(rules).toContain("no-inline-style");
    expect(rules).toContain("resona/rendered-ui");
    expect(findings.some((finding) => finding.message.includes("Unknown CSS class"))).toBe(true);
    expect(findings.some((finding) => finding.message.includes("local static URL"))).toBe(true);
  });

  it("reports shared components missing from rendered styleguide HTML outside code samples", async () => {
    const sharedScripts = [
      "js/switcher.js",
      "js/kana.js",
      "js/incremental.js",
      "js/form-messages.js",
      "js/toast.js",
    ].map((path) => `<script src="/static/${path}?v=1"></script>`).join("");
    const findings = await validatePages([{
      name: "styleguide",
      html: pageWith(
        "",
        `${sharedScripts}<span class="badge" data-ui="badge">済</span><pre><code><span data-ui="missing_part">例</span></code></pre>`,
      ),
      sharedComponents: ["badge", "missing_part"],
    }]);

    expect(findings).toHaveLength(1);
    expect(findings[0].ruleId).toBe("resona/rendered-ui");
    expect(findings[0].message).toContain('"missing_part"');
  });

  it("aggregates rendered components across split styleguide pages outside code samples", async () => {
    const sharedScripts = [
      "js/switcher.js",
      "js/kana.js",
      "js/incremental.js",
      "js/form-messages.js",
      "js/toast.js",
    ].map((path) => `<script src="/static/${path}?v=1"></script>`).join("");
    const findings = await validateStyleguidePages([
      {
        name: "styleguide-badge",
        html: pageWith("", `${sharedScripts}<span class="badge" data-ui="badge">済</span>`),
      },
      {
        name: "styleguide-notice",
        html: pageWith(
          "",
          `${sharedScripts}<div class="notice notice--info" data-ui="notice">案内</div><pre><code><span data-ui="missing_part">例</span></code></pre>`,
        ),
      },
    ], ["badge", "notice", "missing_part"]);

    expect(findings).toHaveLength(1);
    expect(findings[0].ruleId).toBe("resona/rendered-ui");
    expect(findings[0].message).toContain('"missing_part"');
  });

  it("rejects printed field-pairs and lists written without shared components", async () => {
    const sharedScripts = [
      "js/switcher.js",
      "js/kana.js",
      "js/incremental.js",
      "js/form-messages.js",
      "js/toast.js",
    ].map((path) => `<script src="/static/${path}?v=1"></script>`).join("");
    const findings = await validatePages([
      {
        name: "raw-field-pair",
        html: pageWith(
          "",
          [
            sharedScripts,
            '<dl><div class="field-pair"><dt class="field-label">氏名</dt><dd class="field-value">見本</dd></div></dl>',
            '<dl class="field-pair-list"><div class="field-pair" data-ui="field_pair"><dt class="field-label">住所</dt><dd class="field-value">東京都</dd></div></dl>',
            '<div class="field-pair" data-ui="field_pair"><dt class="field-label">単体</dt><dd class="field-value">値</dd></div>',
          ].join(""),
        ),
      },
      {
        name: "shared-field-pair",
        html: pageWith(
          "",
          [
            sharedScripts,
            '<dl class="field-pair-list" data-ui="field_pair_dl">',
            '<div class="field-pair field-pair--wide" data-ui="field_pair"><dt class="field-label">住所</dt><dd class="field-value">東京都</dd></div>',
            '<div class="field-pair field-pair--multiline" data-ui="field_pair"><dt class="field-label">備考</dt><dd class="field-value">詳細</dd></div>',
            '<div class="field-pair field-pair--value-only" data-ui="field_pair"><dd class="field-value">2026/11/5</dd></div>',
            "</dl>",
          ].join(""),
        ),
      },
    ]);

    const rawFindings = findings.filter((finding) => finding.page === "raw-field-pair");
    const sharedFindings = findings.filter((finding) => finding.page === "shared-field-pair");
    expect(rawFindings).toHaveLength(4);
    expect(rawFindings.every((finding) => finding.ruleId === "resona/rendered-ui")).toBe(true);
    expect(rawFindings.some((finding) => finding.message.includes("field_pair shared component"))).toBe(true);
    expect(rawFindings.some((finding) => finding.message.includes("field_pair_dl"))).toBe(true);
    expect(rawFindings.some((finding) => finding.message.includes("inside a field pair list"))).toBe(true);
    expect(sharedFindings).toEqual([]);
  });

  it("rejects clipboard copy buttons outside copy_panel and ambiguous copy wording while allowing valid uses", async () => {
    const sharedScripts = [
      "js/switcher.js",
      "js/kana.js",
      "js/incremental.js",
      "js/form-messages.js",
      "js/toast.js",
    ].map((path) => `<script src="/static/${path}?v=1"></script>`).join("");
    const findings = await validatePages([
      {
        name: "invalid-copy-ui",
        html: pageWith(
          "",
          [
            sharedScripts,
            '<section class="panel copy-panel" data-copy-panel><button type="button" class="btn" data-copy-trigger>連絡文をクリップボードにコピー</button></section>',
            '<button type="button" class="btn" data-copy-trigger>連絡文をクリップボードにコピー</button>',
            '<button type="button" class="btn">連絡文をクリップボードにコピー</button>',
            '<section class="panel copy-panel" data-ui="copy_panel" data-copy-panel><button type="button" class="btn" data-copy-trigger>コピーする</button></section>',
            '<p>保存すると連絡文をコピーできます。</p>',
            '<button type="button" class="btn" aria-label="結果をコピー">実行</button>',
          ].join(""),
        ),
      },
      {
        name: "invalid-copy-value-label",
        html: pageWith(
          "",
          [
            sharedScripts,
            '<div class="copy-value" data-ui="copy_value" data-copy-panel><label class="copy-value__field"><span class="copy-value__label">計算結果</span><output class="copy-value__value" data-copy-text>41.67mL/min</output></label><button type="button" class="btn btn--secondary" data-copy-trigger>コピーする</button></div>',
          ].join(""),
        ),
      },
      {
        name: "valid-copy-ui",
        html: pageWith(
          "",
          [
            sharedScripts,
            '<section class="panel copy-panel" data-ui="copy_panel" data-copy-panel>',
            '<button type="button" class="btn" data-copy-trigger>連絡文をクリップボードにコピー</button>',
            '<p class="copy-panel__unsaved" hidden>未保存の変更があります。保存すると最新の内容をクリップボードにコピーできます。</p>',
            '<textarea class="input" data-copy-text>お薬のコピー</textarea>',
            "</section>",
            '<p>※必要に応じて、「お薬手帳（コピー）」を添付</p>',
            '<button type="button" class="btn">前回の文章を写す</button>',
            '<pre><code><button type="button" data-copy-trigger>コピーする</button></code></pre>',
          ].join(""),
        ),
      },
      {
        name: "valid-copy-value-ui",
        html: pageWith(
          "",
          [
            sharedScripts,
            '<div class="copy-value" data-ui="copy_value" data-copy-panel><label class="copy-value__field"><span class="copy-value__label">計算結果</span><output class="copy-value__value" data-copy-text>41.67mL/min</output></label><button type="button" class="btn btn--secondary" data-copy-trigger disabled>クリップボードにコピー</button></div>',
          ].join(""),
        ),
      },
      {
        name: "valid-copy-button-ui",
        html: pageWith("", [
          sharedScripts,
          '<span class="copy-button" data-ui="copy_button" data-copy-panel><span data-copy-text>47.6</span><button type="button" data-copy-trigger data-copy-label="数値をクリップボードにコピー"><span class="copy-trigger__label">数値をクリップボードにコピー</span><span class="copy-trigger__measure" aria-hidden="true">✓ クリップボードにコピーしました</span></button></span>',
        ].join("")),
      },
      {
        name: "invalid-copy-button-label",
        html: pageWith("", [
          sharedScripts,
          '<span data-ui="copy_button" data-copy-panel><button type="button" data-copy-trigger data-copy-label="値をコピーする"><span class="copy-trigger__label">値をコピーする</span><span class="copy-trigger__measure" aria-hidden="true">✓ クリップボードにコピーしました</span></button></span>',
        ].join("")),
      },
    ]);

    const invalidFindings = findings.filter((finding) => finding.page === "invalid-copy-ui");
    const validFindings = findings.filter((finding) => finding.page === "valid-copy-ui");
    expect(invalidFindings.some((finding) => finding.message.includes("shared copy component"))).toBe(true);
    expect(invalidFindings.some((finding) => finding.message.includes('end with "クリップボードにコピー"'))).toBe(true);
    expect(invalidFindings.some((finding) => finding.message.includes("Ambiguous"))).toBe(true);
    expect(invalidFindings.length).toBeGreaterThanOrEqual(7);
    expect(validFindings).toEqual([]);
    const validCopyValue = findings.filter((finding) => finding.page === "valid-copy-value-ui");
    expect(validCopyValue).toEqual([]);
    expect(findings.filter((finding) => finding.page === "valid-copy-button-ui")).toEqual([]);
    expect(findings.filter((finding) => finding.page === "invalid-copy-button-label").some((finding) => finding.message.includes('end with "クリップボードにコピー"'))).toBe(true);
    // copy_value の中のボタンが「コピーする」なら、ボタンの文言の規約違反として報告される（見逃したら失敗する）
    const copyValueLabel = findings.filter((finding) => finding.page === "invalid-copy-value-label");
    expect(copyValueLabel.some((finding) => finding.message.includes('end with "クリップボードにコピー"'))).toBe(true);
  });

  it("reports print structure elements that lack or repeat data-print-id", async () => {
    const lines = [
      '<section data-print-role="section">区分</section>',
      '<div data-print-role="group" data-print-id="">まとまり</div>',
      '<div data-print-role="cell" data-print-id="a">欄</div>',
      '<div data-print-role="cell" data-print-id="a">欄</div>',
      '<div data-print-role="value">値</div>',
    ];
    const html = pageWith("", `\n${lines.join("\n")}\n`);
    const firstLine = html.split("\n").findIndex((line) => line === lines[0]) + 1;
    const findings = await validatePages([{ name: "print-names", html }]);

    // 土台の HTML に対する指摘は除き、上の5行の要素を指す指摘だけを見る。
    const inLines = findings
      .map((finding) => ({ offset: finding.line - firstLine, message: finding.message }))
      .filter(({ offset }) => offset >= 0 && offset < lines.length);
    expect(inLines.map(({ offset }) => offset).sort()).toEqual([0, 1, 3]);
    expect(inLines.find(({ offset }) => offset === 3).message).toContain('"a"');
  });

  it("reports print table rows and cells that lack a role or a name", async () => {
    const lines = [
      '<table class="kv-table"><tbody><tr><td>印刷の範囲の外</td></tr></tbody></table>',
      '<article data-print-document><table class="print-frame"><tbody><tr><td>',
      '<table class="data-table"><thead>',
      "<tr>",
      "<th>両方が無い見出し</th>",
      '<th data-print-role="cell">名前が無い見出し</th>',
      '<th data-print-id="no-role">役割が無い見出し</th>',
      '<th data-print-role="cell" data-print-id="head">見出し</th>',
      "</tr></thead><tbody>",
      '<tr data-print-role="row" data-print-id="row">',
      "<td>両方が無い欄</td>",
      '<td data-print-role="cell" data-print-id="cell">欄</td>',
      "</tr></tbody></table>",
      "</td></tr></tbody></table></article>",
    ];
    const html = pageWith("", `\n${lines.join("\n")}\n`);
    const firstLine = html.split("\n").indexOf(lines[0]) + 1;
    const findings = await validatePages([{ name: "print-table-names", html }]);

    const offsets = findings
      .filter((finding) => finding.ruleId === "resona/rendered-ui")
      .map((finding) => finding.line - firstLine)
      .filter((offset) => offset >= 0 && offset < lines.length)
      .sort((a, b) => a - b);
    expect(offsets).toEqual([3, 4, 5, 6, 10]);
  });

  it("requires roles matching common report sections and parts", async () => {
    const report = (sectionRole, groupRole, cellRole) => [
      `<section data-ui="report_section" data-print-id="s" data-print-state="filled" data-print-role="${sectionRole}">`,
      '<h2>区分</h2><dl>',
      `<div data-ui="report_part" data-print-id="g" data-print-state="filled" data-print-role="${groupRole}">`,
      '<dt>まとまり</dt><dd><dl>',
      `<div data-ui="report_part" data-print-id="c" data-print-state="filled" data-print-role="${cellRole}">`,
      '<dt>項目</dt><dd><span data-print-role="value">値</span></dd></div>',
      '</dl></dd></div></dl></section>',
    ].join("");
    const findings = await validatePages([
      { name: "wrong-roles", html: pageWith("", report("cell", "cell", "group")) },
      { name: "correct-roles", html: pageWith("", report("section", "group", "cell")) },
    ]);
    const reportFindings = findings.filter((finding) => finding.message.startsWith("Report "));
    expect(reportFindings.filter((finding) => finding.page === "wrong-roles")).toHaveLength(3);
    expect(reportFindings.filter((finding) => finding.page === "correct-roles")).toHaveLength(0);
  });

  it("requires unique IDs and row roles on report records", async () => {
    const report = [
      '<section data-ui="report_section" data-print-id="s" data-print-state="filled" data-print-role="section">',
      '<h2>記録</h2><ol>',
      '<li data-print-role="row"><dl></dl></li>',
      '<li data-print-role="cell" data-print-id="duplicate"><dl></dl></li>',
      '<li data-print-role="row" data-print-id="duplicate"><dl></dl></li>',
      '</ol></section>',
    ].join("");
    const findings = await validatePages([{ name: "records", html: pageWith("", report) }]);
    expect(findings.filter((finding) => finding.message.includes("Report records"))).toHaveLength(2);
    expect(findings.some((finding) => finding.message.includes('Duplicate data-print-id "duplicate"'))).toBe(true);
  });

  it("reports malformed named lists and duplicate item IDs", async () => {
    const html = pageWith("", [
      '<section data-ui="report_section" data-print-id="section" data-print-role="section" data-print-state="filled">',
      '<h2>項目</h2><ul data-ui="report_named_list" data-print-part="kind">',
      '<li data-print-id="duplicate" data-print-role="group" data-print-part="kind"><dl></dl></li>',
      '<li data-print-id="duplicate" data-print-role="group" data-print-part="kind"><h3>名前</h3><dl></dl></li>',
      '</ul></section>',
    ].join(""));
    const findings = await validatePages([{ name: "named-list", html }]);
    expect(findings.some((finding) => finding.message.includes("Report named list entries"))).toBe(true);
    expect(findings.some((finding) => finding.message.includes('Duplicate data-print-id "duplicate"'))).toBe(true);
  });

  it("reports a character-counted textarea without maxlength", async () => {
    const lines = [
      '<textarea data-count></textarea>',
      '<textarea data-count maxlength="20"></textarea>',
      '<textarea></textarea>',
    ];
    const html = pageWith("", `\n${lines.join("\n")}\n`);
    const firstLine = html.split("\n").findIndex((line) => line === lines[0]) + 1;
    const findings = await validatePages([{ name: "character-count", html }]);

    const offsets = findings
      .map((finding) => finding.line - firstLine)
      .filter((offset) => offset >= 0 && offset < lines.length);
    expect(offsets).toEqual([0]);
  });

  it("reports input form elements that lack or repeat data-print-id or lack data-print-form", async () => {
    const lines = [
      '<div class="summary-editor">',
      '  <section class="form-section">区分</section>',
      '  <div class="field-group" data-print-id="">まとまり</div>',
      '  <div class="form-field" data-print-id="dup_key">項目1</div>',
      '  <div class="form-field" data-print-id="dup_key">項目2</div>',
      '  <div class="form-field">項目3</div>',
      "</div>",
      '<div data-print-form="admission">',
      '  <div class="summary-editor">',
      '    <section class="form-section" data-print-id="fields">',
      '      <div class="field-group" data-print-id="group-schedule">',
      '        <div class="form-field" data-print-id="admission_time">入所時刻</div>',
      "      </div>",
      "    </section>",
      "  </div>",
      "</div>",
      '<pre><code><div class="form-field">例</div></code></pre>',
    ];
    const html = pageWith("", `\n${lines.join("\n")}\n`);
    const firstLine = html.split("\n").findIndex((line) => line === lines[0]) + 1;
    const findings = await validatePages([{ name: "input-names", html }]);

    const inLines = findings
      .map((finding) => ({ offset: finding.line - firstLine, message: finding.message }))
      .filter(({ offset }) => offset >= 0 && offset < lines.length);
    expect(inLines.map(({ offset }) => offset).sort((a, b) => a - b)).toEqual([0, 1, 2, 4, 5]);
    expect(inLines.find(({ offset }) => offset === 4).message).toContain('"dup_key"');
  });
});
