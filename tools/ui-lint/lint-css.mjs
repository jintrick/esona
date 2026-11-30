import { fileURLToPath } from "node:url";
import { resolve } from "node:path";
import stylelint from "stylelint";

const configFile = resolve("tools/ui-lint/stylelint.config.mjs");

export function lintCssText(code, codeFilename) {
  return stylelint.lint({ code, codeFilename, configFile, formatter: "json" });
}

export function lintCss() {
  return stylelint.lint({
    files: ["app/static/css/**/*.css"],
    configFile,
    formatter: "json",
  });
}

const invokedPath = process.argv[1] ? resolve(process.argv[1]) : "";
if (invokedPath === fileURLToPath(import.meta.url)) {
  const result = await lintCss();
  process.stdout.write(result.report + "\n");
  if (result.errored) process.exitCode = 1;
}
