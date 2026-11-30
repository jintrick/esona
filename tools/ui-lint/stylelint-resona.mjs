import postcss from "postcss";
import valueParser from "postcss-value-parser";
import stylelint from "stylelint";
import { readFileSync } from "node:fs";

const ruleName = "resona/design-tokens";
const messages = {
  rejected: (property, value) => `Use a design token for ${property}: ${value}`,
  unknown: (name) => `Unknown design token ${name}`,
  messageColor: (selector, property, token) => `Use ${token} for ${selector} ${property}`,
  printMessage: (selector) => `Hide ${selector} when printing`,
};

const spacingProperties = /^(?:margin|margin-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?|padding|padding-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?|gap|row-gap|column-gap)$/;
const colorProperties = /^(?:color|background-color|border-color|border-(?:top|right|bottom|left)-color|outline-color|text-decoration-color|fill|stroke)$/;
const externalUrl = /^(?:[a-z][a-z\d+.-]*:\/\/|\/\/)/i;

function declarationRange(decl, target) {
  const source = decl.toString();
  const valueIndex = source.indexOf(decl.value);
  const targetIndex = decl.value.indexOf(target);
  const index = Math.max(0, valueIndex) + Math.max(0, targetIndex);
  return { index, endIndex: index + Math.max(1, target.length) };
}

function atRuleRange(atRule, target) {
  const index = Math.max(0, atRule.toString().indexOf(target));
  return { index, endIndex: index + Math.max(1, target.length) };
}

function usesToken(decl, expected) {
  let found = false;
  valueParser(decl.value).walk((node) => {
    if (node.type !== "function" || node.value.toLowerCase() !== "var") return;
    if (node.nodes.find((child) => child.type === "word")?.value === expected) found = true;
  });
  return found;
}

function reportInvariant(result, node, message) {
  stylelint.utils.report({
    result,
    ruleName,
    message,
    node,
    index: 0,
    endIndex: 1,
  });
}

const rule = (primary, options = {}) => (root, result) => {
  const valid = stylelint.utils.validateOptions(result, ruleName, { actual: primary });
  if (!valid) return;

  const tokens = new Set();
  const tokenRoot = postcss.parse(readFileSync(options.tokenFile, "utf8"));
  tokenRoot.walkDecls(/^--/, (decl) => tokens.add(decl.prop));
  const tokenPattern = /^var\(\s*(--[a-z][a-z0-9-]*)\s*\)$/i;

  root.walkDecls((decl) => {
    const file = decl.source?.input?.file ?? "";
    const isTokenFile = file.endsWith("tokens.css");
    if (decl.prop.startsWith("--")) {
      if (!isTokenFile) {
        stylelint.utils.report({
          result,
          ruleName,
          message: messages.rejected("custom property definition", decl.prop),
          node: decl,
          index: 0,
          endIndex: decl.prop.length,
        });
      }
      return;
    }
    const parsed = valueParser(decl.value);

    parsed.walk((node) => {
      if (node.type !== "function") return;
      const functionName = node.value.toLowerCase();

      if (functionName === "var") {
        const name = node.nodes.find((child) => child.type === "word")?.value;
        if (name && !tokens.has(name)) {
          stylelint.utils.report({
            result,
            ruleName,
            message: messages.unknown(name),
            node: decl,
            ...declarationRange(decl, name),
          });
        }
      }

      if (functionName === "url") {
        const url = node.nodes.map((child) => child.value).join("").trim().replace(/^['"]|['"]$/g, "");
        if (externalUrl.test(url)) {
          stylelint.utils.report({
            result,
            ruleName,
            message: messages.rejected("external resource URL", url),
            node: decl,
            ...declarationRange(decl, url),
          });
        }
      }
    });

    if (isTokenFile) return;

    if (colorProperties.test(decl.prop)) {
      const hasDesignToken = parsed.nodes.some((node) =>
        node.type === "function"
        && node.value.toLowerCase() === "var"
        && /^--(?:color|source|print)-/.test(
          node.nodes.find((child) => child.type === "word")?.value ?? "",
        ),
      );
      if (!hasDesignToken && !/^(?:inherit|initial|unset|currentcolor)$/i.test(decl.value.trim())) {
        stylelint.utils.report({
          result,
          ruleName,
          message: messages.rejected(decl.prop, decl.value),
          node: decl,
          ...declarationRange(decl, decl.value),
        });
      }
    }

    if (decl.prop === "font-size" && !tokenPattern.test(decl.value.trim())) {
      stylelint.utils.report({
        result,
        ruleName,
        message: messages.rejected(decl.prop, decl.value),
        node: decl,
        ...declarationRange(decl, decl.value),
      });
    }

    if (spacingProperties.test(decl.prop)) {
      parsed.walk((node) => {
        if (node.type === "word" && /^-?\d*\.?\d+(?:px|em|rem|vh|vw|mm|cm|in|pt|pc|%)$/i.test(node.value)) {
          stylelint.utils.report({
            result,
            ruleName,
            message: messages.rejected(decl.prop, node.value),
            node: decl,
            ...declarationRange(decl, node.value),
          });
        }
      });
    }
  });

  root.walkAtRules("import", (atRule) => {
    const importValue = atRule.params.trim().replace(/^url\(|\)$/gi, "").replace(/^['"]|['"]$/g, "");
    if (externalUrl.test(importValue)) {
      stylelint.utils.report({
        result,
        ruleName,
        message: messages.rejected("@import", importValue),
        node: atRule,
        ...atRuleRange(atRule, importValue),
      });
    }
  });

  const file = root.source?.input?.file?.replaceAll("\\", "/") ?? "";
  if (file.endsWith("/components.css")) {
    const componentRules = new Map();
    root.walkRules((ruleNode) => {
      for (const selector of ruleNode.selectors ?? []) {
        const declarations = componentRules.get(selector.trim()) ?? new Map();
        ruleNode.each((node) => {
          if (node.type === "decl") declarations.set(node.prop, node);
        });
        componentRules.set(selector.trim(), declarations);
      }
    });

    const colorRequirements = [
      [".msg--error", "color", ["color"], "--color-danger"],
      [".msg--error", "background", ["background", "background-color"], "--color-danger-bg"],
      [".msg--error", "border", ["border-left-color", "border-color"], "--color-danger"],
      [".msg--warning", "color", ["color"], "--color-caution-ink"],
      [".msg--warning", "background", ["background", "background-color"], "--color-caution-bg"],
      [".msg--warning", "border", ["border-left-color", "border-color"], "--color-caution"],
      [".form-field.has-warning", "background", ["background", "background-color"], "--color-caution-bg"],
      [".form-field.has-warning", "border", ["border-color"], "--color-caution-line"],
    ];

    for (const [selector, property, properties, token] of colorRequirements) {
      const declarations = componentRules.get(selector);
      const declaration = properties.map((name) => declarations?.get(name)).find(Boolean);
      if (!declaration || !usesToken(declaration, token)) {
        reportInvariant(result, declaration ?? root, messages.messageColor(selector, property, token));
      }
    }

    const printSelectors = new Set();
    root.walkAtRules("media", (media) => {
      if (!/\bprint\b/i.test(media.params)) return;
      media.walkRules((ruleNode) => {
        const hidesContent = ruleNode.nodes?.some(
          (node) => node.type === "decl" && node.prop === "display" && node.value.trim() === "none",
        );
        if (hidesContent) {
          for (const selector of ruleNode.selectors ?? []) printSelectors.add(selector.trim());
        }
      });
    });
    for (const selector of [".msg", ".field-group__messages", ".error-summary"]) {
      if (!printSelectors.has(selector)) {
        reportInvariant(result, root, messages.printMessage(selector));
      }
    }
  }
};

rule.ruleName = ruleName;
rule.messages = messages;
rule.meta = { url: "https://stylelint.io/developer-guide/plugins/" };

export default stylelint.createPlugin(ruleName, rule);
