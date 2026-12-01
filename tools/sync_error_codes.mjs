import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const DOC = "docs/errors.md";
const TABLE = "src/fin/audit/codes.toml";
const SCREEN = "\n## On a screen\n";

function cells(line) {
  const bare = line.trim();
  const text = bare.slice(bare.startsWith("|") ? 1 : 0, bare.endsWith("|") ? -1 : undefined).trim();
  const first = text.indexOf(" | ");
  const last = text.lastIndexOf(" | ");
  return { code: text.slice(0, first).trim(), meaning: text.slice(first + 3, last).trim(), next: text.slice(last + 3).trim() };
}

function codesOf(cell) {
  const out = [];
  for (const part of cell.match(/E\d{3}(-E\d{3})?/g) ?? []) {
    if (!part.includes("-")) {
      out.push(part);
      continue;
    }
    const [low, high] = part.split("-").map((c) => Number(c.slice(1)));
    for (let n = low; n <= high; n++) out.push("E" + String(n).padStart(3, "0"));
  }
  return out;
}

const plain = (text) => text.replaceAll(String.raw`\|`, "|");
const rowsOf = (markdown) => markdown.split("\n").filter((l) => /^\| E\d{3}/.test(l));

function screenTexts(markdown) {
  const texts = new Map();
  for (const line of rowsOf(markdown)) {
    const bare = line.trim().slice(1, -1).trim();
    const at = bare.indexOf(" | ");
    for (const code of codesOf(bare.slice(0, at))) texts.set(code, plain(bare.slice(at + 3).trim()));
  }
  return texts;
}

export function table(markdown) {
  const [main, onScreen = ""] = markdown.split(SCREEN);
  const screens = screenTexts(onScreen);
  const blocks = [];
  for (const line of rowsOf(main)) {
    const row = cells(line);
    for (const code of codesOf(row.code)) {
      const label = row.code === code ? "" : `row = ${JSON.stringify(row.code)}\n`;
      const screen = screens.has(code) ? `screen = ${JSON.stringify(screens.get(code))}\n` : "";
      blocks.push(`[${code}]\n${label}meaning = ${JSON.stringify(plain(row.meaning))}\nnext = ${JSON.stringify(plain(row.next))}\n${screen}`);
    }
  }
  return blocks.join("\n");
}

function main() {
  writeFileSync(TABLE, table(readFileSync(DOC, "utf8")));
  console.log(`${TABLE} written from ${DOC}`);
  return 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) process.exit(main());
