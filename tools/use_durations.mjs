import { copyFileSync, existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

export function usable(text) {
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    return false;
  }
  if (data === null || typeof data !== "object" || Array.isArray(data)) return false;
  const values = Object.values(data);
  return values.length > 0 && values.every((v) => typeof v === "number" && Number.isFinite(v) && v >= 0);
}

function main([source, target]) {
  if (!source || !target) {
    console.error("usage: node tools/use_durations.mjs <cached.json> <target>");
    return 2;
  }
  if (!existsSync(source)) {
    console.log("no cached timings: using the committed .test_durations");
    return 0;
  }
  if (!usable(readFileSync(source, "utf8"))) {
    console.log("the cached timings are not a timings file: using the committed .test_durations");
    return 0;
  }
  copyFileSync(source, target);
  console.log("using the cached timings");
  return 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) process.exit(main(process.argv.slice(2)));
