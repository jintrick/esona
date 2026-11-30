import { describe, expect, it } from "vitest";
import { lintCssText } from "../../tools/ui-lint/lint-css.mjs";

describe("CSS design token lint rules", () => {
  it("reports direct color, font size, spacing, unknown tokens, and external resources", async () => {
    const result = await lintCssText([
        "@import url('https://example.invalid/remote.css');",
        "@import url('//example.invalid/relative.css');",
        ".remote { background-image: url('https://example.invalid/image.png'); mask-image: url('//example.invalid/mask.svg'); }",
        ".sample { color: red; font-size: 12px; margin: 2px; padding: 1mm; color: var(--color-missing); }",
      ].join("\n"), "app/static/css/pages/print.css");
    const reports = JSON.parse(result.report);
    const rules = new Set(reports.flatMap((report) => report.warnings.map((warning) => warning.rule)));

    expect(rules).toContain("color-named");
    expect(rules).toContain("function-url-scheme-disallowed-list");
    expect(rules).toContain("function-url-no-scheme-relative");
    expect(rules).toContain("no-unknown-custom-properties");
    expect(rules).toContain("resona/design-tokens");
    expect(reports.some((report) => report.warnings.some((warning) => warning.text.includes("Unknown design token")))).toBe(true);
    expect(reports.some((report) => report.warnings.some((warning) => warning.text.includes("Use a design token for margin: 2px")))).toBe(true);
    expect(reports.some((report) => report.warnings.some((warning) => warning.text.includes("Use a design token for padding: 1mm")))).toBe(true);

    const componentResult = await lintCssText([
        ".msg--error { color: var(--color-caution-ink); }",
        ".msg--warning { color: var(--color-danger); }",
        ".form-field.has-warning { background: var(--color-danger-bg); }",
        "@media print { .msg, .field-group__messages { display: block; } }",
      ].join("\n"), "app/static/css/components.css");
    const componentReports = JSON.parse(componentResult.report);
    const messages = componentReports.flatMap((report) => report.warnings.map((warning) => warning.text));

    expect(messages.some((message) => message.includes("Use --color-danger for .msg--error color"))).toBe(true);
    expect(messages.some((message) => message.includes("Use --color-caution-ink for .msg--warning color"))).toBe(true);
    expect(messages.some((message) => message.includes("Use --color-caution-bg for .form-field.has-warning background"))).toBe(true);
    expect(messages.some((message) => message.includes("Hide .msg when printing"))).toBe(true);
    expect(messages.some((message) => message.includes("Hide .error-summary when printing"))).toBe(true);
  });
});
