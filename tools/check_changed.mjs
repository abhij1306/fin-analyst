import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const BASE = "origin/main";
const RUN_LIMIT_MS = 110_000;
const WORKERS = "4";
const NEVER_RUN = [/^tests\/unit\/test_mock_documents\.py$/];
export const REGISTRY_TESTS = [
  "tests/unit/test_errors.py",
  "tests/unit/test_services_parity.py::test_every_page_action_has_a_parity_case",
];
export const REGISTRY_LEFT_FOR_CI = [
  "tests/unit/test_status_waiting.py::test_every_kind_that_waits_for_the_user_is_counted_and_decided_rows_are_not (about 40 s here)",
  "tests/unit/test_mock_documents.py::test_extras_and_answer_key_are_current (generates the mock set)",
];
const ERROR_TABLE = "docs/errors.md";
const ERROR_TEST = "tests/unit/test_errors.py";

export function pythonFiles(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = dir + "/" + name;
    if (statSync(path).isDirectory()) return name === "__pycache__" || name === "fixtures" ? [] : pythonFiles(path);
    return name.endsWith(".py") ? [path] : [];
  });
}

function byCodePoint(a, b) {
  if (a === b) return 0;
  return a < b ? -1 : 1;
}

function sh(cmd, args, opts = {}) {
  const run = spawnSync(cmd, args, { encoding: "utf8", stdio: opts.quiet ? "pipe" : "inherit", ...opts });
  if (run.error && run.error.code !== "ETIMEDOUT") throw run.error;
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
  const match = /^src\/(fin\/.+)\.py$/.exec(path) || /^(mock\/.+)\.py$/.exec(path);
  if (!match) return null;
  return match[1].replace(/\/__init__$/, "").replaceAll("/", ".");
}

function helperModule(path) {
  const match = /^(tests\/(?:.+\/)?(?!test_)[^/]+)\.py$/.exec(path);
  return match ? match[1].replaceAll("/", ".") : null;
}

export function readersOf(files, texts) {
  const data = files.filter((f) => !f.endsWith(".py"));
  const names = (from) => from.map((f) => f.split("/").pop());
  const naming = (list) => Object.keys(texts).filter((p) => list.some((name) => texts[p].includes(name)));
  const modules = naming(names(data.filter((f) => f.startsWith("src/")))).filter((p) => p.startsWith("src/"));
  const paths = naming(names(data)).filter((p) => p.startsWith("tests/"));
  const helpers = paths.map(helperModule).filter(Boolean);
  const tests = Object.keys(texts).filter(
    (t) => /^tests\/unit\/test_[^/]+\.py$/.test(t) && (paths.includes(t) || helpers.some((h) => importsModule(texts[t], h))),
  );
  return { modules: modules.map(moduleOf).toSorted(byCodePoint), tests: tests.toSorted(byCodePoint) };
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

export function importingTests(modules) {
  const unit = readdirSync("tests/unit").filter((f) => /^test_.+\.py$/.test(f)).map((f) => "tests/unit/" + f);
  const found = {};
  for (const test of unit) {
    const text = readFileSync(test, "utf8");
    const imported = modules.filter((m) => importsModule(text, m));
    if (imported.length) found[test] = imported;
  }
  return found;
}

export function byNarrowestImport(importing) {
  const fanIn = {};
  for (const modules of Object.values(importing)) for (const m of modules) fanIn[m] = (fanIn[m] || 0) + 1;
  const rank = (test) => Math.min(...importing[test].map((m) => fanIn[m]));
  return Object.keys(importing).sort((a, b) => rank(a) - rank(b) || byCodePoint(a, b));
}

export function orderTests(files, importing, readers = []) {
  const touchesCode = files.some((f) => f.startsWith("src/") || f.startsWith("mock/"));
  const registry = touchesCode ? REGISTRY_TESTS : [];
  const own = files.filter((f) => /^tests\/unit\/test_[^/]+\.py$/.test(f)).sort(byCodePoint);
  const rest = byNarrowestImport(importing);
  return [...new Set([...registry, ...own, ...readers, ...rest])].filter((t) => !NEVER_RUN.some((rule) => rule.test(t)));
}

function sourceTexts() {
  const files = [...pythonFiles("src/fin"), ...pythonFiles("tests")];
  return Object.fromEntries(files.map((f) => [f, readFileSync(f, "utf8")]));
}

export function testsFor(files) {
  const readers = readersOf(files, sourceTexts());
  const modules = [...files.map(moduleOf).filter(Boolean), ...readers.modules];
  return orderTests(files, importingTests(modules), readers.tests);
}

export function behindNote(behind) {
  if (!behind) return null;
  return "!! " + BASE + " has " + behind + " commits this branch does not: rebase onto it, run this check again, then push";
}

function afterPush() {
  const [behind] = lines("git", ["rev-list", "--count", "HEAD.." + BASE]);
  const note = behindNote(Number(behind));
  if (note) console.log("\n" + note);
  console.log("\nAfter a push: node tools/pr_state.mjs <pr> names the CI run, or says CONFLICTING (GitHub runs no CI then)");
}

export function notReached(planned, output) {
  const seen = new Set([...output.matchAll(/(tests\/[\w/.-]+?\.py)::/g)].map((m) => m[1]));
  return planned.filter((t) => !seen.has(t.split("::")[0]));
}

export function classCodes(text) {
  const codes = [];
  let inClass = false;
  for (const line of text.split(/\r?\n/)) {
    if (/^\S/.test(line)) inClass = line.startsWith("class ");
    const match = /^ {4}code = "(E\d{3})"$/.exec(line);
    if (inClass && match) codes.push(match[1]);
  }
  return codes;
}

export function missingErrorCodes(sources, table, test) {
  const listed = new Set([...table.matchAll(/^\| (E\d{3}) \|/gm)].map((m) => m[1]));
  const missing = [];
  for (const [path, text] of Object.entries(sources)) {
    for (const code of classCodes(text)) {
      const where = [];
      if (!listed.has(code)) where.push(ERROR_TABLE);
      if (!test.includes('"' + code + '":')) where.push(ERROR_TEST);
      if (where.length) missing.push({ code, path, where });
    }
  }
  return missing;
}

function errorCodeHints(source) {
  const texts = Object.fromEntries(source.map((f) => [f, readFileSync(f, "utf8")]));
  const missing = missingErrorCodes(texts, readFileSync(ERROR_TABLE, "utf8"), readFileSync(ERROR_TEST, "utf8"));
  for (const m of missing) console.log("!! " + m.code + " (" + m.path + ") is not in " + m.where.join(" or "));
  if (!missing.length) console.log("every error code defined there is in " + ERROR_TABLE + " and " + ERROR_TEST);
  return missing.length === 0;
}

function worthShowing(line) {
  if (/ (PASSED|SKIPPED|XFAIL|XPASS) /.test(line + " ")) return false;
  return !/^tests\/\S+::/.test(line) || /FAILED|ERROR/.test(line);
}

function runTests(tests) {
  console.log("running with -n " + WORKERS + ", stopped at " + RUN_LIMIT_MS / 1000 + " s");
  const args = ["run", "--frozen", "pytest", "-x", "-v", "-n", WORKERS, "-p", "no:cacheprovider", ...tests];
  const pytest = sh("uv", args, { quiet: true, timeout: RUN_LIMIT_MS, maxBuffer: 64 * 1024 * 1024 });
  const output = (pytest.stdout || "") + (pytest.stderr || "");
  console.log(output.split("\n").filter(worthShowing).join("\n"));
  if (pytest.signal || pytest.error) console.log("!! the tests passed " + RUN_LIMIT_MS / 1000 + " s and were stopped");
  const left = notReached(tests, output);
  if (left.length) console.log("\n== not run here, CI tests them first:");
  for (const t of left) console.log("  " + t);
  return pytest.status === 0;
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
    step("mock set stamp", "uv", files.some((f) => f.startsWith("mock/")) ? ["run", "--frozen", "python", "-m", "mock.generator.stamp"] : []),
  ];
  console.log("\n== error codes in the changed source files");
  results.push(errorCodeHints(source));
  const tests = testsFor([...files, ...deletedSources()]);
  console.log("\n== registry tests, this branch's tests, the tests that read a changed file, then the tests that import the changed modules (narrowest import first)" + (tests.length ? ":" : ": none"));
  for (const t of tests) console.log("  " + t);
  if (tests.some((t) => REGISTRY_TESTS.includes(t))) {
    console.log("registry tests left for CI:");
    for (const t of REGISTRY_LEFT_FOR_CI) console.log("  " + t);
  }
  if (argv.includes("--run-tests") && tests.length) {
    results.push(runTests(tests));
  } else if (tests.length) {
    console.log("(run them with --run-tests; CI runs the whole suite)");
  }
  afterPush();
  return results.every(Boolean) ? 0 : 1;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) process.exit(main(process.argv.slice(2)));
