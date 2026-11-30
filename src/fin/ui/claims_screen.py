"""The References screen's "Management figures" and "Sources that disagree" cards (SPEC-22 item 2,
owner decision 11): read with `fin.claims.store.compare` and `fin.source_conflicts.list_conflicts`,
each figure as fin returns it, formatted in its unit. Changes go through the assistant."""

from pathlib import Path
from typing import Any

from fin.claims import store
from fin.diligence.engagement import rupees
from fin.source_conflicts import list_conflicts


def management(root: Path, company: str) -> dict[str, Any]:
    result = store.compare(root, company)
    for row in result["claims"]:
        unit = row["unit"]
        for name in ("claim_value", "books_value", "difference", "used_value"):
            row[f"{name}_text"] = store.figure(row[name], unit)
        row["difference_share_text"] = store.figure(row["difference_share"], "share")
    conflicts = list_conflicts(root, company)
    for case in conflicts["cases"]:
        for doc in case["documents"]:
            doc["value_text"] = rupees(doc["value"])
    return {
        "claims": result["claims"],
        "claims_open": result["open"],
        "claim_rules": store.format_rules(result["rules"]),
        "conflicts": conflicts["cases"],
        "conflict_rule": store.format_rules([conflicts["rule"]])[0],
    }
