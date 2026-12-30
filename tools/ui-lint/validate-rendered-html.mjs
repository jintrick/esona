import { validatePages, getValidatablePageCount } from "./htmlvalidate.mjs";

let input = "";
process.stdin.setEncoding("utf8");
for await (const chunk of process.stdin) input += chunk;

try {
  const pages = JSON.parse(input);
  const count = getValidatablePageCount(pages);
  if (count !== pages.length || count === 0) {
    process.stdout.write(JSON.stringify({ error: "Rendered HTML input is empty or incomplete" }));
    process.exitCode = 1;
  } else {
    const findings = await validatePages(pages);
    process.stdout.write(JSON.stringify({ checked: count, findingCount: findings.length, findings: findings.slice(0, 40) }));
    if (findings.length) process.exitCode = 1;
  }
} catch {
  process.stdout.write(JSON.stringify({ error: "Could not validate rendered HTML" }));
  process.exitCode = 1;
}
