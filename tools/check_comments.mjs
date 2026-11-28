import { spawnSync } from "node:child_process";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, extname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOTS = ["src", "tools", "tests", "templates", "dashboards/sources", ".claude/hooks", "install.sh"];
const SKIPPED = /(^|\/)(node_modules|vendor|\.venv|\.evidence|build)\/|^tests\/fixtures\/sample-financials\/generator\//;
const CHECKED = new Set([".py", ".sql", ".html", ".qmd", ".js", ".mjs", ".cjs", ".css", ".sh", ".toml"]);
const PY_DIRECTIVE = new RegExp(
  "^(?:#\\s*(?:" +
    [
      "noqa(?::\\s*[A-Z]+[0-9]+(?:[,\\s]+[A-Z]+[0-9]+)*)?",
      "type:\\s*ignore(?:\\[[^\\]]*\\])?",
      "pyright:\\s*ignore(?:\\[[^\\]]*\\])?",
      "pyright:\\s*\\w+(?:=\\w+)?(?:,\\s*\\w+=\\w+)*",
      "fmt:\\s*(?:skip|off|on)",
      "isort:\\s*(?:off|on|skip_file|skip)",
      "pragma:\\s*no cover",
      "NOSONAR(?:\\([^)]*\\))?",
      "nosec(?:\\s+B[0-9]+(?:,\\s*B[0-9]+)*)?",
      "ruff:\\s*noqa(?::\\s*[A-Z]+[0-9]+(?:[,\\s]+[A-Z]+[0-9]+)*)?",
    ].join("|") +
    ")\\s*)+$",
);
const SH_DIRECTIVE = /^#\s*shellcheck\s+(disable|source|shell)=\S+\s*$/;
const LICENCE = /SPDX-License-Identifier:|Copyright \(c\)/i;
const EXT = /^(#|--|\/\/|\/\*|\{#-?|<!--)\s*ext:/;

function normal(path) {
  return path.replaceAll("\\", "/").replace(/^\.\//, "");
}

function inScope(path) {
  const p = normal(path);
  if (!CHECKED.has(extname(p)) || SKIPPED.test(p)) return false;
  return ROOTS.some((root) => p === root || p.startsWith(root + "/"));
}

function walk(folder) {
  const found = statSync(folder, { throwIfNoEntry: false });
  if (!found) return [];
  if (!found.isDirectory()) return [folder];
  const entries = readdirSync(folder, { withFileTypes: true });
  return entries.flatMap((e) => (e.isDirectory() ? walk(join(folder, e.name)) : [join(folder, e.name)]));
}

function lineOf(text, index) {
  let line = 1;
  for (let i = 0; i < index; i++) if (text[i] === "\n") line++;
  return line;
}

function ownLine(text, index) {
  const start = text.lastIndexOf("\n", index - 1) + 1;
  return text.slice(start, index).trim() === "";
}

function quoted(text, i, quote) {
  let j = i + 1;
  while (j < text.length && text[j] !== quote) j += text[j] === "\\" ? 2 : 1;
  return j + 1;
}

function sqlQuoted(text, i, quote) {
  let j = i + 1;
  while (j < text.length) {
    if (text[j] === quote && text[j + 1] === quote) j += 2;
    else if (text[j] === quote) return j + 1;
    else j++;
  }
  return j;
}

function span(text, start, end, out) {
  out.push({ line: lineOf(text, start), own: ownLine(text, start), text: text.slice(start, end) });
  return end;
}

function sqlComments(text) {
  const out = [];
  for (let i = 0; i < text.length; ) {
    if (text[i] === "'" || text[i] === '"') i = sqlQuoted(text, i, text[i]);
    else if (text.startsWith("--", i)) i = span(text, i, endOfLine(text, i), out);
    else if (text.startsWith("/*", i)) i = span(text, i, endOf(text, i, "*/"), out);
    else i++;
  }
  return out;
}

function endOfLine(text, i) {
  const end = text.indexOf("\n", i);
  return end < 0 ? text.length : end;
}

function endOf(text, i, close) {
  const end = text.indexOf(close, i + 2);
  return end < 0 ? text.length : end + close.length;
}

function regexEnd(text, i) {
  let j = i + 1;
  let inClass = false;
  while (j < text.length && text[j] !== "\n") {
    if (text[j] === "\\") j += 2;
    else if (text[j] === "[") (inClass = true), j++;
    else if (text[j] === "]") (inClass = false), j++;
    else if (text[j] === "/" && !inClass) return j + 1;
    else j++;
  }
  return j;
}

function startsRegex(text, i) {
  const before = text.slice(0, i).trimEnd();
  return before === "" || /[(,=:[!&|?{};+\-*%<>~^]$/.test(before) || /\b(return|typeof|case|in|of)$/.test(before);
}

function jsComments(text, css) {
  const out = [];
  for (let i = 0; i < text.length; ) {
    const c = text[i];
    if (c === "'" || c === '"' || (c === "\x60" && !css)) i = quoted(text, i, c);
    else if (text.startsWith("/*", i)) i = span(text, i, endOf(text, i, "*/"), out);
    else if (!css && text.startsWith("//", i)) i = span(text, i, endOfLine(text, i), out);
    else if (!css && c === "/" && startsRegex(text, i)) i = regexEnd(text, i);
    else i++;
  }
  return out;
}

function markupComments(text) {
  const out = [];
  for (const match of text.matchAll(/\{#[\s\S]*?#\}|<!--[\s\S]*?-->/g)) {
    span(text, match.index, match.index + match[0].length, out);
  }
  return out;
}

function hashComments(text, toml) {
  const out = [];
  let offset = 0;
  let inMultiline = null;
  for (const line of text.split("\n")) {
    for (let i = 0; i < line.length; ) {
      const triple = line.slice(i, i + 3);
      if (inMultiline) {
        if (triple === inMultiline) (inMultiline = null), (i += 3);
        else i++;
      } else if (toml && (triple === '"""' || triple === "'''")) (inMultiline = triple), (i += 3);
      else if (line[i] === '"' || line[i] === "'") i = line[i] === "'" ? line.indexOf("'", i + 1) + 1 || line.length : quoted(line, i, '"');
      else if (line[i] === "#" && (toml || i === 0 || /\s/.test(line[i - 1]))) {
        span(text, offset + i, offset + line.length, out);
        break;
      } else i++;
    }
    offset += line.length + 1;
  }
  return out;
}

function pythonComments(files) {
  if (!files.length) return [];
  const helper = join(dirname(fileURLToPath(import.meta.url)), "python_comments.py");
  const run = spawnSync("uv", ["run", "--no-project", "--quiet", "python", helper], {
    input: files.join("\n"),
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
  if (run.status !== 0) throw new Error("python_comments.py failed: " + (run.stderr || run.error));
  return run.stdout.split("\n").filter(Boolean).map((line) => JSON.parse(line));
}

function commentsOf(file) {
  const text = readFileSync(file, "utf8");
  const ext = extname(file);
  if (ext === ".sql") return sqlComments(text);
  if (ext === ".html" || ext === ".qmd") return markupComments(text);
  if (ext === ".css") return jsComments(text, true);
  if (ext === ".sh" || ext === ".toml") return hashComments(text, ext === ".toml");
  return jsComments(text, false);
}

function allowed(comment, ext) {
  const text = comment.text.trim();
  if (comment.line === 1 && text.startsWith("#!")) return true;
  if (ext === ".py" && comment.line <= 2 && /^#.*coding[:=]/.test(text)) return true;
  if (ext === ".py" && PY_DIRECTIVE.test(text)) return true;
  if (ext === ".sh" && SH_DIRECTIVE.test(text)) return true;
  return LICENCE.test(text);
}

function check(files) {
  const bad = [];
  let marked = 0;
  const python = new Map();
  for (const c of pythonComments(files.filter((f) => extname(f) === ".py"))) {
    python.set(c.file, [...(python.get(c.file) ?? []), c]);
  }
  for (const file of files) {
    const ext = extname(file);
    const comments = ext === ".py" ? (python.get(file) ?? []) : commentsOf(file);
    let block = -1;
    for (const comment of comments) {
      const text = comment.text.trim();
      if (EXT.test(text)) {
        marked++;
        block = comment.own ? comment.line : -1;
      } else if (comment.own && block > 0 && comment.line === block + 1) {
        block = comment.line;
      } else if (!allowed(comment, ext)) {
        bad.push(normal(file) + ":" + comment.line + ": " + text.split("\n")[0]);
      }
    }
  }
  return { bad, marked };
}

function main(argv) {
  const named = argv.filter((a) => !a.startsWith("--"));
  const files = (named.length ? named : ROOTS.flatMap(walk)).filter(inScope);
  const { bad, marked } = check(files);
  if (bad.length) {
    console.error("Comments are not allowed (docs/engineering.md, rule on comments). Delete these:");
    for (const line of bad) console.error("  " + line);
    return 1;
  }
  console.log("comments ok: " + files.length + " files; " + marked + " ext: comments");
  return 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) process.exit(main(process.argv.slice(2)));
