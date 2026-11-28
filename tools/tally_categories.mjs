import { readFileSync } from "node:fs";

const LINE = /^Categories:(.*)$/im;

function categories(body) {
  const found = LINE.exec(body ?? "");
  if (!found) return null;
  return found[1]
    .replace(/<!--.*?-->/g, "")
    .split(/[,;]/)
    .map((word) => word.trim().toLowerCase())
    .filter((word) => word && word !== "none");
}

const prs = JSON.parse(readFileSync(0, "utf8"));
if (!Array.isArray(prs)) {
  throw new TypeError("expected gh pr list --json number,body on standard input");
}
const counts = new Map();
const untagged = [];
for (const pr of prs) {
  const found = categories(pr.body);
  if (found === null) {
    untagged.push(pr.number);
    continue;
  }
  for (const word of found) counts.set(word, (counts.get(word) ?? 0) + 1);
}
for (const [word, n] of [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))) {
  console.log(`${String(n).padStart(4)}  ${word}`);
}
if (untagged.length) console.log(`no Categories line: #${untagged.join(", #")}`);
