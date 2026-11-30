import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import postcss from "postcss";
import { Rule } from "html-validate";

const rootDirectory = process.cwd();
const cssDirectory = join(rootDirectory, "app", "static", "css");
const scriptClasses = new Set([
  "carried",
  "current",
  "has-error",
  "has-warning",
  "is-muted",
  "no-print",
  "num",
]);
const schemaKindClasses = new Set([
  "kind-calculated",
  "kind-check",
  "kind-choice",
  "kind-date",
  "kind-multi",
  "kind-number",
  "kind-secondary",
  "kind-text",
  "kind-textarea",
  "kind-time",
]);
let cachedClasses;

function listCssFiles(directory) {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name);
    return entry.isDirectory() ? listCssFiles(path) : entry.name.endsWith(".css") ? [path] : [];
  });
}

function knownClasses() {
  if (cachedClasses) return cachedClasses;
  const classes = new Set(scriptClasses);
  for (const file of listCssFiles(cssDirectory)) {
    const stylesheet = postcss.parse(readFileSync(file, "utf8"), { from: file });
    stylesheet.walkRules((rule) => {
      for (const match of rule.selector.matchAll(/\.([a-zA-Z_][\w-]*)/g)) {
        classes.add(match[1]);
      }
    });
  }
  cachedClasses = classes;
  return cachedClasses;
}

function hasClass(element, name) {
  return attributeValue(element, "class").split(/\s+/).includes(name);
}

function attributeValue(element, name) {
  const attribute = element.getAttribute(name);
  if (!attribute) return "";
  return typeof attribute === "string" ? attribute : attribute.value ?? "";
}

function report(thisRule, element, message) {
  thisRule.report({ node: element, message });
}

function nodeTagName(node) {
  return (node.tagName ?? "").toLowerCase();
}

function isCodeSample(node) {
  return Boolean(node.closest("pre, code"));
}

export class ResonaUiRule extends Rule {
  documentation() {
    return {
      description: "Checks resona component conventions on rendered HTML.",
      url: "https://github.com/jintrick/resona",
    };
  }

  setup() {
    this.on("dom:ready", ({ document }) => {
      const classes = knownClasses();
      const stylesheetLinks = document.querySelectorAll('link[rel="stylesheet"][href]');
      const remoteHints = [...document.querySelectorAll("link[href]")].filter((link) =>
        attributeValue(link, "rel").split(/\s+/).some((rel) => ["preconnect", "dns-prefetch"].includes(rel)),
      );
      const scriptLinks = document.querySelectorAll("script[src]");
      const preloadedFonts = document.querySelectorAll('link[rel="preload"][as="font"][href]');

      for (const element of document.querySelectorAll("[class]")) {
        if (isCodeSample(element)) continue;
        for (const name of attributeValue(element, "class").split(/\s+/).filter(Boolean)) {
          if (!classes.has(name) && !schemaKindClasses.has(name)) {
            report(this, element, `Unknown CSS class "${name}"`);
          }
        }
      }

      for (const table of document.querySelectorAll("table")) {
        if (isCodeSample(table)) continue;
        const allowed = ["data-table", "kv-table", "print-frame", "print-sheet"].some((name) => hasClass(table, name));
        if (!allowed) report(this, table, "Table must use data-table, kv-table, print-frame, or print-sheet");
        if (hasClass(table, "data-table") && !table.querySelector("thead")) {
          const id = attributeValue(table, "id");
          report(this, table, `Sortable data-table${id ? `#${id}` : ""} requires a table header`);
        }
      }

      for (const input of document.querySelectorAll('input[type="search"]')) {
        if (!input.hasAttribute("data-incremental-rows")) {
          report(this, input, "Search input must use the incremental search component");
        }
      }

      const fieldPairListComponents = new Set([
        "field_pair_dl",
        "resident_identity",
        "resident_keyperson",
      ]);
      for (const dl of document.querySelectorAll("dl")) {
        if (isCodeSample(dl)) continue;
        const isFieldPairContainer =
          Boolean(dl.querySelector(".field-pair"))
          || ["field-pair-list", "resident-identity", "resident-keyperson"].some((name) => hasClass(dl, name));
        if (isFieldPairContainer && !fieldPairListComponents.has(attributeValue(dl, "data-ui"))) {
          report(
            this,
            dl,
            "Printed field pair list must use a shared component (field_pair_dl, resident_identity, or resident_keyperson)",
          );
        }
      }

      for (const pair of document.querySelectorAll(".field-pair")) {
        if (isCodeSample(pair)) continue;
        if (attributeValue(pair, "data-ui") !== "field_pair") {
          report(this, pair, "Printed field pair must use the field_pair shared component");
        }
        if (!pair.closest("dl")) {
          report(this, pair, "Printed field pair must be placed inside a field pair list");
        }
        const isValueOnly = hasClass(pair, "field-pair--value-only");
        const hasLabel = [...pair.querySelectorAll(".field-label")].some((node) => nodeTagName(node) === "dt");
        const hasValue = [...pair.querySelectorAll(".field-value")].some((node) => nodeTagName(node) === "dd");
        if (!hasValue || (!isValueOnly && !hasLabel)) {
          report(this, pair, "Printed field pair must include a label and value");
        }
      }

      const requiredStylesheets = ["css/tokens.css", "css/base.css", "css/components.css"];
      const linkedStylesheets = new Set();
      for (const link of stylesheetLinks) {
        const path = this.localStaticPath(link, "href");
        if (!path) continue;
        linkedStylesheets.add(path);
        if (!requiredStylesheets.includes(path) && !path.startsWith("css/pages/")) {
          report(this, link, "Page stylesheet must be under css/pages/");
        }
      }
      for (const link of remoteHints) this.localStaticPath(link, "href");
      for (const path of requiredStylesheets) {
        if (!linkedStylesheets.has(path)) {
          report(this, document.documentElement, `Required shared stylesheet is missing: ${path}`);
        }
      }

      const scriptPaths = new Set();
      for (const script of scriptLinks) {
        const path = this.localStaticPath(script, "src");
        if (path) scriptPaths.add(path);
      }
      for (const path of [
        "js/data-table.js",
        "js/switcher.js",
        "js/kana.js",
        "js/incremental.js",
        "js/resident-picker.js",
        "js/form-messages.js",
      ]) {
        if (!scriptPaths.has(path)) {
          report(this, document.documentElement, `Required shared script is missing: ${path}`);
        }
      }

      for (const font of preloadedFonts) {
        this.localStaticPath(font, "href");
      }

      if (Array.isArray(this.options?.sharedComponents)) {
        const renderedComponents = new Set(
          [...document.querySelectorAll("[data-ui]")]
            .filter((element) => !isCodeSample(element))
            .map((element) => attributeValue(element, "data-ui"))
            .filter(Boolean),
        );
        for (const name of this.options.sharedComponents) {
          if (!renderedComponents.has(name)) {
            report(
              this,
              document.documentElement,
              `Shared component "${name}" from _ui.html is not rendered on /styleguide`,
            );
          }
        }
      }
    });
  }

  localStaticPath(element, attribute) {
    const url = attributeValue(element, attribute);
    if (!url) return null;
    if (/^(?:[a-z][a-z\d+.-]*:|\/\/)/i.test(url) || !url.startsWith("/static/")) {
      report(this, element, "CSS, fonts, and scripts must load from a local static URL");
      return null;
    }
    const [pathname, query] = url.slice(1).split("?", 2);
    const asset = pathname.slice("static/".length);
    if (asset.split("/").includes("..")) {
      report(this, element, "Static asset path must stay within the static directory");
      return null;
    }
    const file = join(rootDirectory, "app", "static", asset);
    if (!query || !/(?:^|&)v=\d+(?:&|$)/.test(query)) {
      report(this, element, "Static asset URL must include its version query");
    }
    try {
      readFileSync(file);
    } catch {
      report(this, element, `Static asset does not exist: ${asset}`);
    }
    return asset;
  }
}

export default {
  name: "resona",
  rules: {
    "resona/rendered-ui": ResonaUiRule,
  },
};
