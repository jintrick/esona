import { HtmlValidate } from "html-validate";
import { JSDOM } from "jsdom";
import resonaPlugin from "./htmlvalidate-plugin.mjs";

function createHtmlValidate(sharedComponents) {
  return new HtmlValidate({
    root: true,
    plugins: [resonaPlugin],
    elements: [
      "html5",
      {
        b: { deprecated: "Use strong for semantic importance" },
        center: { deprecated: "Use a CSS class for alignment" },
        font: { deprecated: "Use a CSS class for typography" },
        i: { deprecated: "Use em for semantic emphasis" },
        u: { deprecated: "Use a semantic element or CSS class" },
      },
    ],
    rules: {
      "no-inline-style": ["error", { allowedProperties: [], allowVariables: false }],
      "no-style-tag": "error",
      "deprecated": "error",
      "class-pattern": ["error", { pattern: "/^[a-zA-Z][a-zA-Z0-9_-]*$/" }],
      "resona/rendered-ui": sharedComponents ? ["error", { sharedComponents }] : "error",
    },
  });
}

const htmlvalidate = createHtmlValidate();

export async function validatePages(pages) {
  const findings = [];
  for (const page of pages) {
    const validator = Array.isArray(page.sharedComponents)
      ? createHtmlValidate(page.sharedComponents)
      : htmlvalidate;
    let report;
    try {
      report = await validator.validateString(page.html, `${page.name}.html`);
    } catch (error) {
      findings.push({
        page: page.name,
        line: 1,
        column: 1,
        ruleId: "htmlvalidate-exception",
        message: error instanceof Error
          ? `${error.name}: ${error.stack?.split("\n").slice(1, 5).map((line) => line.trim()).join(" | ") ?? ""}`
          : "UnknownError",
      });
      continue;
    }
    for (const result of report.results) {
      for (const message of result.messages) {
        findings.push({
          page: page.name,
          line: message.line,
          column: message.column,
          ruleId: message.ruleId,
          message: message.message,
        });
      }
    }
  }
  return findings;
}

export function getValidatablePageCount(pages) {
  return pages.filter((page) => typeof page.html === "string" && page.html.trim() !== "").length;
}

function collectRenderedComponents(html) {
  const dom = new JSDOM(html);
  const rendered = new Set();
  for (const element of dom.window.document.querySelectorAll("[data-ui]")) {
    if (element.closest("pre, code")) continue;
    const name = element.getAttribute("data-ui")?.trim();
    if (name) rendered.add(name);
  }
  dom.window.close();
  return rendered;
}

export async function validateStyleguidePages(pages, sharedComponents = []) {
  const findings = await validatePages(pages);
  const rendered = new Set();
  for (const page of pages) {
    if (typeof page.html !== "string") continue;
    for (const name of collectRenderedComponents(page.html)) {
      rendered.add(name);
    }
  }
  for (const name of sharedComponents) {
    if (!rendered.has(name)) {
      findings.push({
        page: "styleguide",
        line: 1,
        column: 1,
        ruleId: "resona/rendered-ui",
        message: `Shared component "${name}" from _ui.html is not rendered on /styleguide`,
      });
    }
  }
  return findings;
}
