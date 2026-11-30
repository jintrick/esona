import { describe, expect, it } from "vitest";
import { validatePages } from "../../tools/ui-lint/htmlvalidate.mjs";

function pageWith(head, body) {
  return [
    "<!doctype html><html lang='ja'><head>",
    '<link rel="stylesheet" href="/static/css/tokens.css?v=1">',
    '<link rel="stylesheet" href="/static/css/base.css?v=1">',
    '<link rel="stylesheet" href="/static/css/components.css?v=1">',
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
      "js/resident-picker.js",
      "js/form-messages.js",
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

  it("rejects printed field-pairs and lists written without shared components", async () => {
    const sharedScripts = [
      "js/switcher.js",
      "js/kana.js",
      "js/incremental.js",
      "js/resident-picker.js",
      "js/form-messages.js",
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
            '<dl class="resident-identity"></dl>',
            '<dl class="resident-keyperson"></dl>',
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
            '<dl class="resident-identity" data-ui="resident_identity"><div class="field-pair" data-ui="field_pair"><dt class="field-label">氏名</dt><dd class="field-value field-value--single-line">見本</dd></div></dl>',
            '<dl class="resident-keyperson" data-ui="resident_keyperson"><div class="field-pair" data-ui="field_pair"><dt class="field-label">キーパーソン</dt><dd class="field-value">家族</dd></div></dl>',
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
    expect(rawFindings).toHaveLength(6);
    expect(rawFindings.every((finding) => finding.ruleId === "resona/rendered-ui")).toBe(true);
    expect(rawFindings.some((finding) => finding.message.includes("field_pair shared component"))).toBe(true);
    expect(rawFindings.some((finding) => finding.message.includes("field_pair_dl"))).toBe(true);
    expect(rawFindings.some((finding) => finding.message.includes("inside a field pair list"))).toBe(true);
    expect(sharedFindings).toEqual([]);
  });
});
