import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import postcss from "postcss";
import { Rule } from "html-validate";
import { findAmbiguousCopyWording } from "./copy-wording.mjs";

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
  "kind-month",
  "kind-multi",
  "kind-number",
  "kind-secondary",
  "kind-suggest",
  "kind-text",
  "kind-textarea",
  "kind-time",
]);
const namedPrintRoles = new Set(["section", "group", "row", "cell"]);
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

export function collectRenderedComponents(document) {
  const rendered = new Set();
  for (const element of document.querySelectorAll("[data-ui]")) {
    if (isCodeSample(element)) continue;
    const name = attributeValue(element, "data-ui").trim();
    if (name) rendered.add(name);
  }
  return rendered;
}

export function findMissingSharedComponents(sharedComponents, renderedComponents) {
  return sharedComponents.filter((name) => !renderedComponents.has(name));
}

const excludedTextContainers = "pre, code, script, style, textarea";
const inlinePhrasingTags = new Set([
  "span", "strong", "em", "b", "i", "u", "small", "mark", "abbr",
  "sub", "sup", "ruby", "rb", "rt", "rp", "br", "wbr", "time", "data",
  "s", "del", "ins", "kbd", "samp", "var", "q", "cite", "dfn",
]);

function isExcludedTextContainer(node) {
  return Boolean(node.closest(excludedTextContainers));
}

function isBoundaryElement(element) {
  const tag = nodeTagName(element);
  if (!tag || ["html", "head", "meta", "link", "title", "pre", "code", "script", "style", "textarea"].includes(tag)) {
    return false;
  }
  if (tag === "button" || tag === "a" || tag === "summary" || attributeValue(element, "role") === "button") {
    return true;
  }
  return !inlinePhrasingTags.has(tag);
}

function collectBoundaryText(element) {
  let text = "";
  for (const child of element.childNodes ?? []) {
    if (child.nodeType === 3) {
      text += child.text ?? child.textContent ?? "";
    } else if (child.nodeType === 1) {
      const childTag = nodeTagName(child);
      if (["pre", "code", "script", "style", "textarea"].includes(childTag)) continue;
      if (isBoundaryElement(child)) continue;
      text += collectBoundaryText(child);
    }
  }
  return text;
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
      ]);
      for (const dl of document.querySelectorAll("dl")) {
        if (isCodeSample(dl)) continue;
        const isFieldPairContainer =
          Boolean(dl.querySelector(".field-pair"))
          || ["field-pair-list"].some((name) => hasClass(dl, name));
        if (isFieldPairContainer && !fieldPairListComponents.has(attributeValue(dl, "data-ui"))) {
          report(
            this,
            dl,
            "Printed field pair list must use a shared component (field_pair_dl)",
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

      const requiredStylesheets = ["css/tokens.css", "css/base.css", "css/components.css", "css/icons.css"];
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
        "js/form-messages.js",
        "js/toast.js",
      ]) {
        if (!scriptPaths.has(path)) {
          report(this, document.documentElement, `Required shared script is missing: ${path}`);
        }
      }

      for (const font of preloadedFonts) {
        this.localStaticPath(font, "href");
      }

      // 印刷の区分・サブセクション・行・欄は、CSS が並びの位置に頼らず指定できる名前を持つ。
      for (const element of document.querySelectorAll("[data-print-role]")) {
        if (isCodeSample(element)) continue;
        const role = attributeValue(element, "data-print-role");
        if (namedPrintRoles.has(role) && !attributeValue(element, "data-print-id")) {
          report(this, element, `Print ${role} element must have data-print-id`);
        }
      }

      // 印刷の表の行と欄は、役割と名前の両方を持つ。余白と紙面の枠を作る print-frame 自身の行と欄は除く。
      for (const element of document.querySelectorAll(
        "[data-print-document] tr, [data-print-document] th, [data-print-document] td",
      )) {
        if (isCodeSample(element)) continue;
        const table = element.closest("table");
        if (table && hasClass(table, "print-frame")) continue;
        const role = attributeValue(element, "data-print-role").trim();
        // 名前の無い section・group・row・cell は、上の規則が報告する。
        if (namedPrintRoles.has(role) && !attributeValue(element, "data-print-id")) continue;
        if (!role || !attributeValue(element, "data-print-id").trim()) {
          report(this, element, `Print table ${nodeTagName(element)} must have data-print-role and data-print-id`);
        }
      }

      // 共通印刷は、名前と中身を持つ部品だけで階層を表す。
      for (const section of document.querySelectorAll('[data-ui="report_section"]')) {
        if (isCodeSample(section)) continue;
        const children = (section.childNodes ?? []).filter((node) => node.nodeType === 1);
        if (nodeTagName(section) !== "section" || children.length < 2 || nodeTagName(children[0]) !== "h2"
            || children.slice(1).some((child) => !["dl", "ol", "div", "ul"].includes(nodeTagName(child)))
            || !(children[0].textContent ?? "").trim() || !attributeValue(section, "data-print-id")
            || !attributeValue(section, "data-print-state") || attributeValue(section, "data-print-role") !== "section") {
          report(this, section, "Report section must have a name, an ID and one content element");
        }
        if (children.length === 2 && nodeTagName(children[1]) === "div"
            && (!attributeValue(children[1], "data-print-id") || !attributeValue(children[1], "data-print-state") || attributeValue(children[1], "data-print-role") !== "cell")) {
          report(this, children[1], "Report value must have an ID and a state");
        }
        for (const list of section.querySelectorAll("dl")) {
          for (const entry of (list.childNodes ?? []).filter((node) => node.nodeType === 1)) {
            if (nodeTagName(entry) !== "div" || attributeValue(entry, "data-ui") !== "report_part") {
              report(this, entry, "Report dl must contain named parts");
            }
          }
        }
        for (const list of section.querySelectorAll("ol")) {
          for (const entry of (list.childNodes ?? []).filter((node) => node.nodeType === 1)) {
            const contents = (entry.childNodes ?? []).filter((node) => node.nodeType === 1);
            if (nodeTagName(entry) !== "li" || contents.length !== 1 || nodeTagName(contents[0]) !== "dl"
                || attributeValue(entry, "data-print-role") !== "row" || !attributeValue(entry, "data-print-id")) {
              report(this, entry, "Report records must contain a dl in each li");
            }
          }
        }
        for (const list of section.querySelectorAll('[data-ui="report_named_list"]')) {
          const listPart = attributeValue(list, "data-print-part");
          if (nodeTagName(list) !== "ul" || !listPart) report(this, list, "Report named list needs a role");
          for (const entry of (list.childNodes ?? []).filter((node) => node.nodeType === 1)) {
            const contents = (entry.childNodes ?? []).filter((node) => node.nodeType === 1);
            if (nodeTagName(entry) !== "li" || contents.length !== 2 || nodeTagName(contents[0]) !== "h3"
                || nodeTagName(contents[1]) !== "dl" || !(contents[0].textContent ?? "").trim()
                || attributeValue(entry, "data-print-role") !== "group" || !attributeValue(entry, "data-print-id")
                || attributeValue(entry, "data-print-part") !== listPart) {
              report(this, entry, "Report named list entries require a name, dl, ID and matching role");
            }
          }
        }
        for (const part of section.querySelectorAll('[data-ui="report_part"]')) {
          const entries = (part.childNodes ?? []).filter((node) => node.nodeType === 1);
          if (nodeTagName(part.parent) !== "dl" || entries.length !== 2
              || nodeTagName(entries[0]) !== "dt" || nodeTagName(entries[1]) !== "dd"
              || !(entries[0].textContent ?? "").trim() || !attributeValue(part, "data-print-id")
              || !attributeValue(part, "data-print-state")
              || attributeValue(part, "data-print-role") !== (entries[1]?.querySelector("dl, ol") ? "group" : "cell")) {
            report(this, part, "Report part must have an ID and a named dt and dd inside a dl");
          }
        }
        for (const part of [section, ...section.querySelectorAll("[data-print-state]")]) {
          if (!["empty", "none", "unchecked", "filled"].includes(attributeValue(part, "data-print-state"))) {
            report(this, part, "Report state must distinguish empty, none, unchecked and filled values");
          }
        }
      }

      // 入力画面の区分・まとまり・項目も、CSS が並びの位置に頼らず指定できる名前と帳票スコープを持つ。
      for (const [selector, role] of [
        [".form-section", "section"],
        [".field-group", "group"],
        [".form-field", "field"],
      ]) {
        for (const element of document.querySelectorAll(selector)) {
          if (isCodeSample(element)) continue;
          if (!attributeValue(element, "data-print-id").trim()) {
            report(this, element, `Input ${role} element must have data-print-id`);
          }
        }
      }
      for (const editor of document.querySelectorAll(".summary-editor")) {
        if (isCodeSample(editor)) continue;
        const scoped = editor.closest("[data-print-form]");
        if (!scoped || !attributeValue(scoped, "data-print-form").trim()) {
          report(this, editor, "Input form must be inside an element with data-print-form");
        }
      }

      // 同じ内容を複数部印刷する帳票では、各部（data-print-role="copy"）の中で名前が重ならなければよい。
      const printIdsByScope = new Map();
      for (const element of document.querySelectorAll("[data-print-id]")) {
        if (isCodeSample(element)) continue;
        const id = attributeValue(element, "data-print-id");
        if (!id) continue;
        const scope = element.parent?.closest('[data-print-role="copy"]') ?? null;
        if (!printIdsByScope.has(scope)) printIdsByScope.set(scope, new Set());
        const printIds = printIdsByScope.get(scope);
        if (printIds.has(id)) report(this, element, `Duplicate data-print-id "${id}"`);
        printIds.add(id);
      }

      // 文字数の表示は「入力した数 / 上限」なので、上限の無い欄に付けると上限が -1 になる。
      for (const textarea of document.querySelectorAll("textarea[data-count]")) {
        if (isCodeSample(textarea)) continue;
        if (!textarea.hasAttribute("maxlength")) {
          report(this, textarea, "Textarea with data-count must have maxlength");
        }
      }

      // クリップボードにコピーする操作は共通部品で作る。
      const copyComponentSelector = '[data-ui="copy_panel"], [data-ui="copy_value"], [data-ui="copy_button"]';
      const copyComponents = new Set(["copy_panel", "copy_value", "copy_button"]);

      for (const panel of document.querySelectorAll("[data-copy-panel]")) {
        if (isCodeSample(panel)) continue;
        if (!copyComponents.has(attributeValue(panel, "data-ui"))) {
          report(this, panel, "Clipboard copy panel must use a shared copy component (copy_panel, copy_value, or copy_button)");
        }
      }

      for (const trigger of document.querySelectorAll("[data-copy-trigger]")) {
        if (isCodeSample(trigger)) continue;
        if (!trigger.closest(copyComponentSelector)) {
          report(this, trigger, "Clipboard copy button must use a shared copy component (copy_panel, copy_value, or copy_button)");
        }
      }

      for (const panel of document.querySelectorAll(copyComponentSelector)) {
        if (isCodeSample(panel)) continue;
        const trigger = panel.querySelector("[data-copy-trigger]");
        const label = trigger ? (attributeValue(trigger, "data-copy-label") || trigger.querySelector(".copy-trigger__label")?.textContent || trigger.textContent || "").trim() : "";
        if (!trigger || !label.endsWith("クリップボードにコピー")) {
          report(this, trigger ?? panel, 'copy component button must end with "クリップボードにコピー"');
        }
      }

      for (const button of document.querySelectorAll(
        'button, input[type="button"], input[type="submit"], input[type="reset"], [role="button"], .btn',
      )) {
        if (isCodeSample(button) || button.closest(copyComponentSelector)) continue;
        const label = nodeTagName(button) === "input"
          ? attributeValue(button, "value")
          : `${button.textContent ?? ""} ${attributeValue(button, "aria-label")}`;
        if (label.includes("クリップボード")) {
          report(this, button, "Clipboard copy button must use the copy_panel shared component");
        }
      }

      for (const element of document.querySelectorAll("*")) {
        if (isExcludedTextContainer(element) || element.closest("[data-print-document]")) continue;
        if (isBoundaryElement(element)) {
          for (const segment of findAmbiguousCopyWording(collectBoundaryText(element))) {
            report(
              this,
              element,
              `Ambiguous "コピー" wording "${segment}" must specify clipboard ("クリップボードにコピー") or form copy ("写す")`,
            );
          }
        }
        const attrsToCheck = ["title", "aria-label", "placeholder"];
        if (
          nodeTagName(element) === "input"
          && ["button", "submit", "reset"].includes((attributeValue(element, "type") || "text").toLowerCase())
        ) {
          attrsToCheck.push("value");
        }
        for (const attr of attrsToCheck) {
          for (const segment of findAmbiguousCopyWording(attributeValue(element, attr))) {
            report(
              this,
              element,
              `Ambiguous "コピー" wording "${segment}" in ${attr} must specify clipboard ("クリップボードにコピー") or form copy ("写す")`,
            );
          }
        }
      }

      if (Array.isArray(this.options?.sharedComponents)) {
        const renderedComponents = collectRenderedComponents(document);
        for (const name of findMissingSharedComponents(this.options.sharedComponents, renderedComponents)) {
          report(
            this,
            document.documentElement,
            `Shared component "${name}" from _ui.html is not rendered on /styleguide`,
          );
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
