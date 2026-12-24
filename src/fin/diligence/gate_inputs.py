"""The tables and columns each gate's approval depends on (SPEC-00): a change to any of them
changes the gate's input hash, so an approved gate reopens (`fin.diligence.gates`). The test
(tests/unit/test_gate_inputs.py) changes each column listed here and expects the hash to change; a
gate input added in code is added here with its test.

Inputs computed from many tables are checked through their own hash instead: G2's reconciliations
and G1's trial balance reconciliation (`fin.reconcile.store` input_hash), and G3's recast runs
(`fin.reconcile.recast`). G1's mapping items come from review/<company>/pending.json, not a table.

A playbook rule a gate's checks or figures read is an input of that gate (SPEC-23 row 4, reading
R7): its row of `rule_values` (`GATE_RULES`), so a changed value reopens the gate; no checklist
changes. G1 covers the figures (EBITDA's and working capital's accounts) and the payroll unit check;
G2 the reconciliations' rate bands; G3 the recast's revenue timing.
"""

from typing import Any

GATE_INPUTS: dict[str, dict[str, tuple[str, ...]]] = {
    "G1": {
        "documents": ("sha256", "status"),
        "facts": ("account", "value"),
        "stated_figures": ("value", "reason"),
        "fact_corrections": ("value", "reason"),
        "source_files": ("kind", "period", "sha256", "status"),
        "unavailable_files": ("kind", "period", "words"),
        "ledger_accounts": ("ledger", "account", "status"),
        "payroll_units": ("unit", "months"),
        "bank_statements": ("ties", "closing_balance", "line_count"),
        "findings": ("check_name", "status"),
        "rule_values": ("value",),
        "review_accounts": ("account", "parent", "sign"),
    },
    "G2": {
        "accountant_queries": ("question", "status"),
        "rule_values": ("value",),
    },
    "G3": {
        "rule_values": ("value",),
    },
}

GATE_RULES: dict[str, tuple[str, ...]] = {
    "G1": ("ebitda_excludes", "nwc_accounts", "payroll_monthly_below"),
    "G2": ("fx_rate_band", "price_band"),
    "G3": ("revenue_timing",),
}


def rule_rows(con: Any, gate: str) -> list[list[Any]]:
    """The gate's rule values (`GATE_RULES`) as they are in the company database."""
    names = list(GATE_RULES[gate])
    return [
        list(row)
        for row in con.execute(
            "SELECT rule, value FROM rule_values WHERE list_contains(?, rule) ORDER BY rule",
            [names],
        ).fetchall()
    ]
