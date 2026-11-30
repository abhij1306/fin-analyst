import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const BASE = "origin/main";
const RUN_LIMIT_MS = 110_000;
const MAX_TEST_FILES = 8;
const NEVER_RUN = [/^tests\/unit\/test_mock_documents\.py$/, /^tests\/unit\/test_ui_/];

function byCodePoint(a, b) {
  if (a === b) return 0;
  return a < b ? -1 : 1;
}

function sh(cmd, args, opts = {}) {
  const run = spawnSync(cmd, args, { encoding: "utf8", stdio: opts.quiet ? "pipe" : "inherit", ...opts });
  if (run.error) throw run.error;
  return run;
}

function lines(cmd, args) {
  return sh(cmd, args, { quiet: true }).stdout.split("\n").map((l) => l.trim()).filter(Boolean);
}

export function changedFiles() {
  const files = new Set([
    ...lines("git", ["diff", "--name-only", "--diff-filter=d", BASE + "...HEAD"]),
    ...lines("git", ["diff", "--name-only", "--diff-filter=d", "HEAD"]),
    ...lines("git", ["ls-files", "--others", "--exclude-standard"]),
  ]);
  return [...files].map((f) => f.replaceAll("\\", "/")).filter((f) => existsSync(f));
}

export function deletedSources() {
  const files = lines("git", ["diff", "--name-only", "--diff-filter=D", BASE + "...HEAD"]);
  return files.map((f) => f.replaceAll("\\", "/")).filter((f) => f.startsWith("src/") && !existsSync(f));
}

export function moduleOf(path) {
  const match = /^src\/(fin\/.+)\.py$/.exec(path);
  if (!match) return null;
  return match[1].replace(/\/__init__$/, "").replaceAll("/", ".");
}

export function importsModule(text, module) {
  const dot = module.lastIndexOf(".");
  const parent = module.slice(0, dot);
  const name = module.slice(dot + 1);
  const escaped = (s) => s.replaceAll(".", String.raw`\.`);
  const direct = new RegExp(String.raw`^\s*(from|import)\s+${escaped(module)}(\s|\.|,|$)`, "m");
  const named = new RegExp(String.raw`^\s*from\s+${escaped(parent)}\s+import\s+\(?[^)]*\b${name}\b`, "m");
  return direct.test(text) || named.test(text);
}

export function testsFor(files) {
  const modules = files.map(moduleOf).filter(Boolean);
  const own = files.filter((f) => /^tests\/unit\/test_[^/]+\.py$/.test(f));
  const unit = readdirSync("tests/unit").filter((f) => /^test_.+\.py$/.test(f)).map((f) => "tests/unit/" + f);
  const found = unit.filter((test) => {
    const text = readFileSync(test, "utf8");
    return modules.some((m) => importsModule(text, m));
  });
  return [...new Set([...own, ...found])].filter((t) => !NEVER_RUN.some((rule) => rule.test(t))).sort(byCodePoint);
}

function step(name, cmd, args) {
  if (!args.length) return true;
  console.log("\n== " + name);
  const ok = sh(cmd, args).status === 0;
  if (!ok) console.log("!! " + name + " failed");
  return ok;
}

function main(argv) {
  const files = changedFiles();
  const python = files.filter((f) => f.endsWith(".py"));
  const source = python.filter((f) => f.startsWith("src/"));
  console.log(files.length + " files changed against " + BASE);
  const results = [
    step("ruff check", "uv", python.length ? ["run", "--frozen", "ruff", "check", ...python] : []),
    step("ruff format --check", "uv", python.length ? ["run", "--frozen", "ruff", "format", "--check", ...python] : []),
    step("file size", "node", files.length ? [join("tools", "check_file_size.mjs"), ...files] : []),
    step("comments", "node", files.length ? [join("tools", "check_comments.mjs"), ...files] : []),
    step("pyright (changed source files)", "uv", source.length ? ["run", "--frozen", "pyright", ...source] : []),
  ];
  const tests = testsFor([...files, ...deletedSources()]);
  const run = tests.slice(0, MAX_TEST_FILES);
  console.log("\n== unit tests that import the changed modules" + (tests.length ? ":" : ": none"));
  for (const t of tests) console.log("  " + t);
  if (argv.includes("--run-tests") && run.length) {
    if (tests.length > run.length) console.log("running the first " + run.length + " of " + tests.length);
    const pytest = sh("uv", ["run", "--frozen", "pytest", "-x", "-q", ...run], { timeout: RUN_LIMIT_MS });
    if (pytest.signal) console.log("!! the tests passed " + RUN_LIMIT_MS / 1000 + " s and were stopped");
    results.push(pytest.status === 0);
  } else if (run.length) {
    console.log("(run them with --run-tests; CI runs the whole suite)");
  }
  return results.every(Boolean) ? 0 : 1;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) process.exit(main(process.argv.slice(2)));
