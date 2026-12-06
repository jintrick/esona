const PAPER_COPY_PATTERN = /[（(]コピー[）)]/g;

/**
 * Find sentences containing "コピー" that do not specify clipboard or paper copy.
 */
export function findAmbiguousCopyWording(text) {
  if (!text || !String(text).includes("コピー")) return [];
  const findings = [];
  for (const rawSegment of String(text).split(/[。\r\n]+/)) {
    const segment = rawSegment.trim();
    if (!segment || !segment.includes("コピー")) continue;
    if (segment.includes("クリップボード")) continue;
    if (segment.replace(PAPER_COPY_PATTERN, "").includes("コピー")) {
      findings.push(segment);
    }
  }
  return findings;
}
