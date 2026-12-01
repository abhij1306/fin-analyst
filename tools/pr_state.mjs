import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import { onPath } from "./check_comments.mjs";

const LIMIT_MS = 60_000;

export function describe(pr, runs) {
  if (pr.state !== "OPEN") return ["#" + pr.number + " is " + pr.state.toLowerCase()];
  if (pr.mergeable === "CONFLICTING") {
    return [
      "#" + pr.number + " CONFLICTING: GitHub runs no CI on it. Rebase onto origin/main, run node tools/check_changed.mjs, push with --force-with-lease",
    ];
  }
  if (!runs.length) {
    const unknown = pr.mergeable === "UNKNOWN" ? ": GitHub has not yet worked out whether it merges; ask again in a minute" : "";
    return ["#" + pr.number + ": no CI run for " + pr.headRefOid.slice(0, 7) + " yet" + unknown];
  }
  return runs.map(
    (r) => r.workflowName + " run " + r.databaseId + ": " + r.status + (r.conclusion ? " " + r.conclusion : "") + " " + r.url,
  );
}

function gh(args) {
  const run = spawnSync(onPath("gh"), args, { encoding: "utf8", timeout: LIMIT_MS });
  if (run.error || run.status !== 0) {
    throw new Error("gh " + args.join(" ") + " failed: " + (run.error?.message || run.stderr.trim()));
  }
  return JSON.parse(run.stdout);
}

function main(argv) {
  const [number] = argv;
  if (!/^\d+$/.test(number || "")) {
    console.log("usage: node tools/pr_state.mjs <pr number>");
    return 2;
  }
  const pr = gh(["pr", "view", number, "--json", "number,state,mergeable,headRefOid"]);
  const fields = "databaseId,workflowName,status,conclusion,url";
  const runs = pr.state === "OPEN" ? gh(["run", "list", "--commit", pr.headRefOid, "--json", fields]) : [];
  for (const line of describe(pr, runs)) console.log(line);
  return pr.mergeable === "CONFLICTING" ? 1 : 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) process.exit(main(process.argv.slice(2)));
