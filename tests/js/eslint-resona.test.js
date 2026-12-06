import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

describe("ESLint copy wording rule", () => {
  it("reports ambiguous copy wording in JS literals and templates while allowing clipboard wording and comments", async () => {
    const eslint = new ESLint();
    const invalidResults = await eslint.lintText(
      [
        'const ok = "コピーしました";',
        'const templ = `${label}をコピー`;',
        'const second = "クリップボードにコピーできませんでした。選択してコピーしてください。";',
      ].join("\n"),
      { filePath: "app/static/js/sample.js" },
    );
    const invalidMessages = invalidResults[0].messages;
    expect(invalidMessages).toHaveLength(3);
    expect(invalidMessages.every((msg) => msg.ruleId === "resona/no-ambiguous-copy-wording")).toBe(true);

    const validResults = await eslint.lintText(
      [
        "// コピーする（コメントは検査対象外）",
        'const ok = "クリップボードにコピーしました";',
        'const retry = "クリップボードにコピーできませんでした。連絡文を選択してクリップボードにコピーしてください。";',
        'const paper = "お薬手帳（コピー）";',
        'const formCopy = "前回の文章を写す";',
      ].join("\n"),
      { filePath: "app/static/js/sample.js" },
    );
    expect(validResults[0].messages).toEqual([]);
  });
});
