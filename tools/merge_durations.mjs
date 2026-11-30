import { readFileSync, writeFileSync } from "node:fs";

function byCodePoint(a, b) {
  if (a === b) return 0;
  return a < b ? -1 : 1;
}

function read(path) {
  return JSON.parse(readFileSync(path, "utf8"));
}

function main(argv) {
  const base = argv.indexOf("--base");
  const start = base >= 0 ? read(argv[base + 1]) : {};
  const rest = argv.filter((_, i) => base < 0 || (i !== base && i !== base + 1));
  const [out, ...groups] = rest;
  if (!out || !groups.length) {
    console.error("usage: node tools/merge_durations.mjs <out.json> <group.json>... [--base <old.json>]");
    return 2;
  }
  const merged = { ...start };
  for (const group of groups) Object.assign(merged, read(group));
  const sorted = Object.fromEntries(Object.keys(merged).sort(byCodePoint).map((k) => [k, merged[k]]));
  writeFileSync(out, JSON.stringify(sorted, null, 4) + "\n");
  const total = Object.values(sorted).reduce((a, b) => a + b, 0);
  console.log(`${Object.keys(sorted).length} tests from ${groups.length} groups, ${Math.round(total)} s in all`);
  return 0;
}

process.exit(main(process.argv.slice(2)));
