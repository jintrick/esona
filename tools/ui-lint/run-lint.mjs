import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { ESLint } from "eslint";
import { validateStyleguidePages } from "./htmlvalidate.mjs";
import { lintCss } from "./lint-css.mjs";

function findPythonExecutable() {
  if (process.env.PYTHON) return process.env.PYTHON;
  let current = resolve(".");
  for (let depth = 0; depth < 5; depth += 1) {
    for (const candidate of [
      join(current, ".venv", "Scripts", "python.exe"),
      join(current, ".venv", "bin", "python"),
    ]) {
      if (existsSync(candidate)) return candidate;
    }
    const parent = dirname(current);
    if (parent === current) break;
    current = parent;
  }
  return process.platform === "win32" ? "python" : "python3";
}

function lintPython() {
  const filePath = resolve("app");
  const python = findPythonExecutable();
  const result = spawnSync(python, ["-m", "ruff", "check", "app", "--output-format", "json"], {
    encoding: "utf8",
  });
  if (result.error || result.status === null) {
    const detail = result.error?.message || result.stderr?.trim() || "Ruff could not start";
    return {
      errored: true,
      report: [{
        filePath,
        messages: [{
          ruleId: "ruff/startup",
          message: detail,
          severity: 2,
          line: 1,
          column: 1,
        }],
      }],
    };
  }
  try {
    const findings = JSON.parse(result.stdout);
    return {
      errored: result.status !== 0,
      report: findings.map((finding) => ({
        filePath: finding.filename,
        messages: [{
          ruleId: finding.code,
          message: finding.message,
          severity: 2,
          line: finding.location.row,
          column: finding.location.column,
        }],
      })),
    };
  } catch {
    return {
      errored: true,
      report: [{
        filePath,
        messages: [{
          ruleId: "ruff/output",
          message: "Invalid JSON output from Ruff",
          severity: 2,
          line: 1,
          column: 1,
        }],
      }],
    };
  }
}

async function lintStyleguide() {
  const filePath = resolve("app/templates/styleguide.html");
  const python = findPythonExecutable();
  // 見本ページは実際の利用者一覧を描くので、出力は既定の上限（1MB）を超えることがある。
  const rendered = spawnSync(python, [resolve("tools/ui-lint/render-styleguide.py")], {
    encoding: "utf8",
    maxBuffer: 256 * 1024 * 1024,
  });
  if (rendered.status !== 0) {
    const detail = rendered.stderr?.trim() || rendered.stdout?.trim() || `exit ${rendered.status}`;
    return [{
      filePath,
      messages: [{
        ruleId: "resona/styleguide-render",
        message: `Could not render /styleguide: ${detail}`,
        severity: 2,
        line: 1,
        column: 1,
      }],
    }];
  }
  let payload;
  try {
    payload = JSON.parse(rendered.stdout);
  } catch {
    return [{
      filePath,
      messages: [{
        ruleId: "resona/styleguide-render",
        message: "Invalid output from render-styleguide.py",
        severity: 2,
        line: 1,
        column: 1,
      }],
    }];
  }
  if (!Array.isArray(payload?.pages) || payload.pages.length === 0 || !Array.isArray(payload.components) || payload.components.length === 0) {
    return [{
      filePath,
      messages: [{
        ruleId: "resona/styleguide-render",
        message: payload?.error || "Rendered /styleguide payload is incomplete",
        severity: 2,
        line: 1,
        column: 1,
      }],
    }];
  }
  const findings = await validateStyleguidePages(payload.pages, payload.components);
  const byFile = new Map();
  for (const finding of findings) {
    const targetPath = finding.page === "styleguide"
      ? filePath
      : resolve(`app/templates/styleguide/${finding.page.replace(/^styleguide-/, "")}.html`);
    if (!byFile.has(targetPath)) byFile.set(targetPath, []);
    byFile.get(targetPath).push({
      ruleId: finding.ruleId,
      message: finding.message,
      severity: 2,
      line: finding.line,
      column: finding.column,
    });
  }
  return [...byFile.entries()].map(([targetPath, messages]) => ({ filePath: targetPath, messages }));
}

const eslint = new ESLint();
const javascriptResults = await eslint.lintFiles([
  "app/static/js/**/*.js",
  "tests/js/**/*.js",
  "vitest.config.js",
]);
const javascriptFormatter = await eslint.loadFormatter("json");
const javascriptReport = JSON.parse(await javascriptFormatter.format(javascriptResults));

const cssResult = await lintCss();
const cssReport = JSON.parse(cssResult.report).map((file) => ({
  filePath: file.source,
  messages: file.warnings.map((warning) => ({
    ruleId: warning.rule,
    message: warning.text,
    severity: warning.severity === "error" ? 2 : 1,
    line: warning.line,
    column: warning.column,
  })),
}));

const styleguideReport = await lintStyleguide();
const styleguideErrored = styleguideReport.some((file) => file.messages.length > 0);
const pythonResult = lintPython();

const report = [...javascriptReport, ...cssReport, ...styleguideReport, ...pythonResult.report];
process.stdout.write(`${JSON.stringify(report)}\n`);
if (
  javascriptResults.some((file) => file.errorCount > 0 || file.fatalErrorCount > 0)
  || cssResult.errored
  || styleguideErrored
  || pythonResult.errored
) {
  process.exitCode = 1;
}
