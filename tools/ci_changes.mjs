import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const DOCS = [/^docs\//, /^[^/]+\.md$/, /^\.claude\/commands\/[^/]+\.md$/, /^\.github\/[^/]+\.md$/];
const SETUP = new Set(["pyproject.toml", "uv.lock", ".github/workflows/ci.yml"]);
const INSTALL = new Set(["install.sh", ...SETUP]);
const PDF = [
  /^src\/fin\/extract\//,
  /^src\/fin\/(parser|config|ingest[a-z_]*)\.py$/,
  /^src\/fin\/services\/addon\.py$/,
  /^tests\/(conftest|synthetic_pdf)\.py$/,
  /^tests\/integration\/test_ingest_pdf_addon\.py$/,
  /^tests\/unit\/test_llamaparse_run\.py$/,
];

export function classify(changed) {
  const files = changed.map((f) => f.trim().replaceAll("\\", "/")).filter(Boolean);
  if (!files.length) return { code: true, docs: false, install: true, pdf: true };
  const docsOnly = files.every((f) => DOCS.some((rule) => rule.test(f)));
  return {
    code: !docsOnly,
    docs: docsOnly,
    install: files.some((f) => INSTALL.has(f)),
    pdf: files.some((f) => SETUP.has(f) || PDF.some((rule) => rule.test(f))),
  };
}

function main(argv) {
  const all = argv.includes("--all");
  const outcome = all
    ? { code: true, docs: false, install: true, pdf: true }
    : classify(readFileSync(0, "utf8").split("\n"));
  for (const [key, value] of Object.entries(outcome)) console.log(key + "=" + value);
  return 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) process.exit(main(process.argv.slice(2)));
