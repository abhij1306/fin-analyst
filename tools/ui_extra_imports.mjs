import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ENTRY = "fin.cli.ui";
const UI_TEST = /^tests\/unit\/test_ui_[^/]+\.py$/;

export function uiPackages(pyproject) {
  const block = /^ui = \[([^\]]*)\]/m.exec(pyproject);
  if (!block) throw new Error("pyproject.toml has no ui extra");
  return [...block[1].matchAll(/"([A-Za-z0-9_.-]+)/g)].map((m) =>
    m[1].toLowerCase().replaceAll("-", "_").replace(/^python_/, ""),
  );
}

export function moduleName(path) {
  const match = /^(?:src\/)?((?:fin|tests|mock)\/.+)\.py$/.exec(path);
  if (!match) return null;
  return match[1].replace(/\/__init__$/, "").replaceAll("/", ".");
}

function statements(text) {
  const found = [];
  const lines = text.split(/\r?\n/);
  const blocks = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim() || line.trim().startsWith("#")) continue;
    const indent = line.length - line.trimStart().length;
    while (blocks.length && blocks.at(-1).indent >= indent) blocks.pop();
    if (/:\s*$/.test(line)) blocks.push({ indent, typing: /^\s*if (typing\.)?TYPE_CHECKING:/.test(line) });
    const head = /^(from ([\w.]+) import |import )(.*)$/.exec(line.trim());
    if (!head || blocks.some((b) => b.typing && b.indent < indent)) continue;
    let rest = head[3];
    while (rest.includes("(") && !rest.includes(")") && i + 1 < lines.length) rest += " " + lines[++i];
    const names = rest.split("#")[0].replace(/[()]/g, " ").split(",").map((n) => n.trim().split(" ")[0]).filter(Boolean);
    found.push({ line: i + 1, lazy: indent > 0, from: head[2] || null, names });
  }
  return found;
}

function withParents(module) {
  const parts = module.split(".");
  return parts.map((_, i) => parts.slice(0, i + 1).join("."));
}

export function absolute(from, module, path) {
  const dots = /^\.*/.exec(from)[0].length;
  if (!dots) return from;
  const own = module.split(".");
  const base = own.slice(0, own.length - (path.endsWith("__init__.py") ? 0 : 1) - (dots - 1));
  return [...base, from.slice(dots)].filter(Boolean).join(".");
}

export function targets(statement, known) {
  if (!statement.from) return statement.names.flatMap(withParents);
  const named = statement.names.map((n) => statement.from + "." + n).filter((m) => known.has(m));
  return [...withParents(statement.from), ...named];
}

export function graph(sources) {
  const known = new Set(Object.keys(sources).map(moduleName).filter(Boolean));
  const nodes = {};
  for (const [path, text] of Object.entries(sources)) {
    const module = moduleName(path);
    if (module) nodes[module] = {
        path,
        imports: statements(text).map((s) => {
          const from = s.from && absolute(s.from, module, path);
          return { ...s, from, targets: targets({ ...s, from }, known) };
        }),
      };
  }
  return nodes;
}

export function uiChains(nodes, packages) {
  const extra = new Set(packages);
  const chain = {};
  const visit = (module, seen) => {
    if (module in chain) return chain[module];
    if (extra.has(module.split(".")[0])) return [module];
    const node = nodes[module];
    if (!node || seen.has(module)) return null;
    seen.add(module);
    let found = null;
    for (const s of node.imports.filter((s) => !s.lazy)) {
      for (const t of s.targets) {
        const below = visit(t, seen);
        if (below) {
          found = [module, ...below];
          break;
        }
      }
      if (found) break;
    }
    chain[module] = found;
    return found;
  };
  for (const module of Object.keys(nodes)) visit(module, new Set());
  return (module) => (extra.has(module.split(".")[0]) ? [module] : visit(module, new Set()));
}

function allowed(module, path) {
  if (module === "fin.ui" || module.startsWith("fin.ui.")) return true;
  if (UI_TEST.test(path)) return true;
  return !path.startsWith("src/") && !/^tests\/.*test_[^/]+\.py$/.test(path);
}

export function violations(sources, packages) {
  const nodes = graph(sources);
  const chainOf = uiChains(nodes, packages);
  const found = [];
  for (const [module, node] of Object.entries(nodes)) {
    if (allowed(module, node.path)) continue;
    for (const s of node.imports) {
      if (s.lazy && module === ENTRY) continue;
      const hit = s.targets.map(chainOf).find(Boolean);
      if (hit) found.push({ path: node.path, line: s.line, chain: hit });
    }
  }
  return found;
}

export function pythonFiles(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = dir + "/" + name;
    if (statSync(path).isDirectory()) return name === "__pycache__" || name === "fixtures" ? [] : pythonFiles(path);
    return name.endsWith(".py") ? [path] : [];
  });
}

export function check(root = ".") {
  const files = ["src/fin", "tests", "mock"].flatMap((d) => pythonFiles(join(root, d).replaceAll("\\", "/")));
  const rel = (p) => p.replaceAll("\\", "/").replace(/^\.\//, "").replace(root.replaceAll("\\", "/") + "/", "");
  const sources = Object.fromEntries(files.map((f) => [rel(f), readFileSync(f, "utf8")]));
  return violations(sources, uiPackages(readFileSync(join(root, "pyproject.toml"), "utf8")));
}

function main() {
  const found = check();
  for (const v of found) {
    console.log("!! " + v.path + ":" + v.line + " needs the ui extra: " + v.chain.join(" -> "));
  }
  if (found.length) {
    console.log("CI's test groups run without the ui extra: import fin.ui and its packages only from src/fin/ui and tests/unit/test_ui_*.py");
  } else {
    console.log("nothing outside src/fin/ui and tests/unit/test_ui_*.py imports the ui extra");
  }
  return found.length ? 1 : 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) process.exit(main());
